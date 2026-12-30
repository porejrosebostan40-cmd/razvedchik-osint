"""Opt-in migration of legacy RiskWatch state. Dry-run is the default."""
import argparse
import json
import os
import shutil
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from riskwatch.config import REGIONS


def migrate(data):
    if not isinstance(data, dict):
        raise ValueError("state root must be a JSON object")
    forecasts = data.setdefault("forecasts", [])
    if not isinstance(forecasts, list):
        raise ValueError("state.forecasts must be a list")
    marked = 0
    for record in forecasts:
        if not isinstance(record, dict):
            raise ValueError("each forecast must be an object")
        proven = (
            record.get("analysis_provider") == "openai"
            and record.get("analytical_status") == "OK"
            and str(record.get("hallucination_guard", "")).startswith("passed_evidence_gate")
            and not record.get("legacy_unverified")
        )
        if not proven:
            if not record.get("legacy_unverified") or record.get("analysis_provider") != "unknown_legacy":
                marked += 1
            record["legacy_unverified"] = True
            record["analysis_provider"] = "unknown_legacy"
    old_cursor = int(data.get("regional_cursor", 0) or 0)
    if old_cursor >= len(REGIONS):
        data["regional_cursor"] = 0
    data.setdefault("regional_cycle", 0)
    data.setdefault("telemetry", [])
    new_cursor = int(data.get("regional_cursor", 0) or 0)
    if old_cursor != new_cursor:
        data.setdefault("migration_log", []).append({
            "migration": "riskwatch_integrity_p0",
            "old_regional_cursor": old_cursor,
            "new_regional_cursor": new_cursor,
        })
    return {
        "forecasts_marked_unverified": marked,
        "old_regional_cursor": old_cursor,
        "new_regional_cursor": new_cursor,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default=os.getenv("RISKWATCH_STATE", "riskwatch_state.json"))
    parser.add_argument("--apply", action="store_true", help="write changes after creating a backup")
    args = parser.parse_args()
    path = Path(args.state)
    data = json.loads(path.read_text(encoding="utf-8"))
    summary = migrate(data)
    if not args.apply:
        print(json.dumps({"dry_run": True, **summary}, ensure_ascii=False, indent=2))
        return
    backup = path.with_suffix(path.suffix + ".bak")
    if backup.exists():
        raise SystemExit(f"Backup already exists; refusing to overwrite: {backup}")
    shutil.copy2(path, backup)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    print(json.dumps({"applied": True, "backup": str(backup), **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
