"""Run one networked RiskWatch cycle against an isolated temporary state copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def _run(command, env, cwd, timeout):
    return subprocess.run(command, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default="riskwatch_state.json")
    parser.add_argument("--output", default="riskwatch_latest.json")
    parser.add_argument("--timeout", type=int, default=1500)
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    source = Path(args.state).resolve()
    output = Path(args.output).resolve()
    if not source.is_file():
        raise SystemExit(f"State file not found: {source}")

    source_bytes = source.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    report = {}
    stderr_path = output.with_name("riskwatch_smoke.stderr.log")

    with tempfile.TemporaryDirectory(prefix="riskwatch-smoke-") as temp_dir:
        temp = Path(temp_dir)
        state_copy = temp / "riskwatch_state_smoke.json"
        state_copy.write_bytes(source_bytes)

        env = os.environ.copy()
        env["PYTHONPATH"] = str(root / "src") + os.pathsep + env.get("PYTHONPATH", "")
        # Store() currently reads RISKWATCH_STATE; config also exposes RISKWATCH_DB.
        # Set both so the CLI and any config-based code use the same isolated copy.
        env["RISKWATCH_STATE"] = str(state_copy)
        env["RISKWATCH_DB"] = str(state_copy)
        env["OPENAI_API_KEY"] = ""
        env["FREELLMAPI_API_KEY"] = ""
        env["FREELLMAPI_BASE_URL"] = ""
        env["RESERVATION_OK"] = "false"
        env["TELEGRAM_BOT_TOKEN"] = ""
        env["TELEGRAM_CHAT_ID"] = ""
        env["MAX_RESULTS_PER_QUERY"] = env.get("MAX_RESULTS_PER_QUERY", "6")

        migration = _run(
            [sys.executable, str(root / "scripts" / "migrate_state.py"), "--state", str(state_copy), "--apply"],
            env, root, 120,
        )
        if migration.returncode:
            stderr_path.write_text(migration.stderr, encoding="utf-8")
            raise SystemExit("Temporary-state migration failed: " + migration.stderr[-2000:])

        migrated = json.loads(state_copy.read_text(encoding="utf-8"))
        cursor_before = int(migrated.get("regional_cursor", 0) or 0)
        forecasts_before = len(migrated.get("forecasts", []))
        events_before = migrated.get("events", {})
        event_ids_before = set(events_before)

        run = _run([sys.executable, "-m", "riskwatch.cli"], env, root, args.timeout)
        stderr_path.write_text(run.stderr, encoding="utf-8")
        try:
            decision = json.loads(run.stdout)
        except json.JSONDecodeError as exc:
            output.write_text(json.dumps({
                "smoke_test": {"passed": False, "error": "CLI did not emit valid JSON", "returncode": run.returncode},
                "stdout_tail": run.stdout[-4000:],
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            raise SystemExit(f"CLI output was not valid JSON: {exc}")

        final_state = json.loads(state_copy.read_text(encoding="utf-8"))
        cursor_after = int(final_state.get("regional_cursor", 0) or 0)
        forecasts_after = len(final_state.get("forecasts", []))
        new_events = [event for key, event in final_state.get("events", {}).items() if key not in event_ids_before]
        dated_new_events = [
            event for key, event in final_state.get("events", {}).items()
            if event.get("published_ts") and (
                key not in events_before or not events_before.get(key, {}).get("published_ts")
            )
        ]
        telemetry = final_state.get("telemetry", [])
        latest_telemetry = telemetry[-1] if telemetry else {}
        regions = latest_telemetry.get("regions_checked", [])
        unique_regions = list(dict.fromkeys(regions))
        report = {
            **decision,
            "smoke_test": {
                "passed": False,
                "network_search": True,
                "llm_keys_cleared": True,
                "reservation_ok": False,
                "telegram_disabled": True,
                "migration_stdout": migration.stdout.strip(),
                "source_state_sha256_before": source_hash,
                "source_state_sha256_after": hashlib.sha256(source.read_bytes()).hexdigest(),
                "temporary_state_only": True,
                "cursor_before": cursor_before,
                "cursor_after": cursor_after,
                "forecasts_before": forecasts_before,
                "forecasts_after": forecasts_after,
                "new_events": len(new_events),
                "new_events_or_enriched_with_published_ts": len(dated_new_events),
                "publication_source_counts": {
                    source: sum(1 for event in dated_new_events if event.get("published_source") == source)
                    for source in sorted({str(event.get("published_source") or "unknown") for event in dated_new_events})
                },
                "publication_date_samples": [
                    {k: event.get(k) for k in ("title", "url", "published", "published_ts", "published_source")}
                    for event in dated_new_events[:10]
                ],
                "latest_telemetry": latest_telemetry,
                "checks": {
                    "source_state_unchanged": hashlib.sha256(source.read_bytes()).hexdigest() == source_hash,
                    "cursor_advanced_to_five": cursor_after == 5,
                    "five_unique_regions_checked": len(unique_regions) == 5,
                    "queries_executed": int(latest_telemetry.get("queries_executed", 0) or 0) > 0,
                    "publication_dates_observed": len(dated_new_events) > 0,
                    "publication_source_recorded": bool(dated_new_events) and all(bool(event.get("published_source")) for event in dated_new_events),
                    "probability_null": decision.get("probability") is None,
                    "risk_null": decision.get("risk") is None,
                    "model_probability_null": decision.get("model_probability") is None,
                    "model_risk_null": decision.get("model_risk") is None,
                    "no_forecasts_added": forecasts_after == forecasts_before,
                    "llm_provider_not_called": decision.get("analysis_provider") in (None, "not_called"),
                    "reservation_false": env.get("RESERVATION_OK") == "false",
                },
                "cli_returncode": run.returncode,
                "stderr_artifact": stderr_path.name,
            },
        }
        checks = report["smoke_test"]["checks"]
        report["smoke_test"]["passed"] = run.returncode == 0 and all(checks.values())

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    smoke_summary = {
        "smoke_test": report["smoke_test"],
        "analysis": {
            key: report.get(key)
            for key in ("scenario_id", "analysis_provider", "analytical_status", "probability",
                        "model_probability", "risk", "model_risk", "confidence",
                        "hallucination_guard", "telegram_delivery")
        },
        "publication_source_counts": report["smoke_test"].get("publication_source_counts", {}),
    }
    output.with_name("smoke_report.json").write_text(
        json.dumps(smoke_summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report["smoke_test"], ensure_ascii=False, indent=2))
    if not report["smoke_test"]["passed"]:
        raise SystemExit("Smoke-test did not satisfy all acceptance checks; inspect the JSON and stderr artifacts.")


if __name__ == "__main__":
    main()
