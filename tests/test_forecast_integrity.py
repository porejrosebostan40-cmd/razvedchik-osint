from datetime import datetime, timezone
from pathlib import Path
import json
import subprocess
import sys
from types import SimpleNamespace

from riskwatch.ai import _validate
from riskwatch.config import REGIONS
from riskwatch.forecast import _resolved, _timestamp, forecast_record, calibration_summary, resolve_forecasts
from riskwatch.runner import _ai_valid, _scenario_expired, telegram
from riskwatch.store import Store


def _record():
    return {"forecast_id": "test", "scenario_id": "prisoner_mobilization",
            "created_ts": 100, "deadline_ts": 200, "raw_probability": 40,
            "issued_probability": 35, "resolved": False}


def test_discovery_timestamp_is_not_publication_timestamp():
    event = {"title": "Событие", "ts": 150, "discovered_ts": 150}
    assert _timestamp(event) == 0
    result = resolve_forecasts([_record()], [event], [], now=201)[0]
    assert result["outcome"] is None
    assert result["resolution_status"] == "unresolved_insufficient_coverage"
    assert result["brier"] is None


def test_negative_outcome_requires_full_unique_region_coverage_and_dated_event():
    snapshots = []
    for index in range(0, len(REGIONS), 5):
        batch = REGIONS[index:index + 5]
        snapshots.append({"window_ts": 110 + index, "regions_checked": batch,
                          "regions_checked_count": len(batch), "queries_generated": 4,
                          "queries_executed": 4, "queries_failed": 0, "dated_events_found": 1})
    event = {"title": "В исправительной колонии прошёл культурный конкурс",
             "url": "https://example.org/news", "published_ts": 150}
    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] == 0
    assert result["resolution_status"] == "resolved_observed_no_root_event"



def test_coverage_rejects_fake_region_names_even_when_count_is_89():
    from riskwatch.forecast import _coverage_is_sufficient
    fake_regions = [f"fake-{i}" for i in range(len(REGIONS))]
    snapshots = [{
        "window_ts": 150, "regions_checked": fake_regions,
        "queries_generated": 20, "queries_executed": 20,
        "queries_failed": 0, "dated_events_found": 1,
    }]
    assert _coverage_is_sufficient(snapshots, 100, 200) is False


def test_repeated_single_region_does_not_satisfy_coverage():
    snapshots = [{"window_ts": 120 + i, "regions_checked": ["Адыгея"],
                  "regions_checked_count": 1, "queries_generated": 5, "queries_executed": 5,
                  "queries_failed": 0, "dated_events_found": 1} for i in range(30)]
    event = {"title": "Колония провела спортивный праздник",
             "url": "https://example.org/a", "published_ts": 150}
    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] is None
    assert result["resolution_status"] == "unresolved_insufficient_coverage"


def test_failed_queries_prevent_negative_resolution():
    snapshots = [{"window_ts": 150, "regions_checked": list(REGIONS),
                  "regions_checked_count": len(REGIONS), "queries_generated": 20,
                  "queries_executed": 19, "queries_failed": 1, "dated_events_found": 1}]
    event = {"title": "Колония провела мероприятие",
             "url": "https://example.org/a", "published_ts": 150}
    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] is None


def test_network_request_failure_prevents_negative_resolution():
    from riskwatch.forecast import _coverage_is_sufficient

    snapshots = [{
        "window_ts": 150,
        "regions_checked": list(REGIONS),
        "regions_checked_count": len(REGIONS),
        "queries_generated": 20,
        "queries_executed": 20,
        "queries_failed": 0,
        "network_requests_failed": 1,
        "dated_events_found": 1,
    }]
    event = {
        "title": "В исправительной колонии прошёл культурный конкурс",
        "url": "https://example.org/news",
        "published_ts": 150,
    }

    assert len(set(snapshots[0]["regions_checked"])) == 89
    assert _coverage_is_sufficient(snapshots, 100, 200) is False

    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] is None
    assert result["resolution_status"] == "unresolved_insufficient_coverage"



def test_planned_but_unexecuted_queries_prevent_negative_resolution():
    snapshots = [{
        "window_ts": 150, "regions_checked": list(REGIONS),
        "regions_checked_count": len(REGIONS), "queries_generated": 25,
        "queries_executed": 24, "queries_failed": 0, "dated_events_found": 1,
    }]
    event = {"title": "Колония провела мероприятие",
             "url": "https://example.org/a", "published_ts": 150}
    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] is None



def test_unrelated_dated_event_cannot_support_negative_resolution():
    snapshots = [{
        "window_ts": 150, "regions_checked": list(REGIONS),
        "queries_generated": 20, "queries_executed": 20,
        "queries_failed": 0, "dated_events_found": 1,
    }]
    unrelated = {
        "title": "Онлайн-ставки и спортивные результаты",
        "url": "https://example.org/sports",
        "published_ts": 150,
    }
    result = resolve_forecasts([_record()], [unrelated], snapshots, now=201)[0]
    assert result["outcome"] is None
    assert result["resolution_status"] == "unresolved_insufficient_coverage"


def test_free_llm_provider_is_not_mislabeled_as_openai():
    validated = _validate({"verdict": "undetermined", "facts": [], "inferences": []},
                          [], provider="freellmapi", model="local-model")
    assert validated["analysis_provider"] == "freellmapi"
    assert validated["model_name"] == "local-model"
    assert validated["hallucination_guard"].startswith("passed_evidence_gate")



def test_rejected_free_llm_response_keeps_actual_provider():
    rejected = _validate({"verdict": "yes", "facts": [], "inferences": []},
                         [], provider="freellmapi", model="remote-model")
    assert rejected["analysis_provider"] == "freellmapi"
    assert rejected["model_name"] == "remote-model"
    assert rejected["hallucination_guard"] == "fallback_no_claim_without_evidence"


def test_calibration_excludes_legacy_and_non_openai_records():
    records = [
        {"resolved": True, "outcome": 1, "scenario_id": "prisoner_mobilization",
         "analysis_provider": "unknown_legacy", "analytical_status": "OK",
         "legacy_unverified": True},
        {"resolved": True, "outcome": 1, "scenario_id": "prisoner_mobilization",
         "analysis_provider": "freellmapi", "analytical_status": "OK"},
    ]
    assert _resolved(records) == []


def test_scenario_expires_after_end_of_valid_utc_day():
    assert _scenario_expired(datetime(2027, 6, 30, 23, 59, tzinfo=timezone.utc)) is False
    assert _scenario_expired(datetime(2027, 7, 1, 0, 0, tzinfo=timezone.utc)) is True



def test_expired_scenario_run_does_not_save_forecast(monkeypatch):
    import riskwatch.runner as runner
    class FakeStore:
        def __init__(self):
            self.saved_forecasts = []
        def save_forecast(self, forecast):
            self.saved_forecasts.append(forecast)
    store = FakeStore()
    monkeypatch.setattr(runner, "Store", lambda: store)
    monkeypatch.setattr(runner, "_scenario_expired", lambda: True)
    result = runner.run()
    assert result["analytical_status"] == "SCENARIO_EXPIRED"
    assert result["probability"] is None
    assert store.saved_forecasts == []


def test_telegram_requires_json_ok_true(monkeypatch):
    calls = []
    class Response:
        status_code = 200
        def json(self):
            return {"ok": False}
    monkeypatch.setattr("riskwatch.runner.requests.post",
                        lambda *args, **kwargs: calls.append(1) or Response())
    monkeypatch.setattr("riskwatch.runner.SETTINGS",
                        SimpleNamespace(telegram_token="token", telegram_chat_id="chat"))
    result = telegram("test")
    assert result["sent"] is False
    assert result["status_code"] == 200
    assert len(calls) == 1


def test_telegram_retries_server_errors_then_succeeds(monkeypatch):
    calls = []
    class Response:
        def __init__(self, status, payload):
            self.status_code, self.payload = status, payload
        def json(self):
            return self.payload
    responses = [Response(500, {}), Response(200, {"ok": True})]
    def fake_post(*args, **kwargs):
        calls.append(1)
        return responses.pop(0)
    monkeypatch.setattr("riskwatch.runner.requests.post", fake_post)
    monkeypatch.setattr("riskwatch.runner.SETTINGS",
                        SimpleNamespace(telegram_token="token", telegram_chat_id="chat"))
    result = telegram("test")
    assert result["sent"] is True
    assert len(calls) == 2



def test_telegram_retries_rate_limit_and_stops_after_three_network_failures(monkeypatch):
    from requests import Timeout
    calls = []
    class Response:
        def __init__(self, status, payload):
            self.status_code, self.payload = status, payload
        def json(self):
            return self.payload
    responses = [Response(429, {"ok": False}), Response(200, {"ok": True})]
    def rate_limited(*args, **kwargs):
        calls.append("rate")
        return responses.pop(0)
    monkeypatch.setattr("riskwatch.runner.requests.post", rate_limited)
    monkeypatch.setattr("riskwatch.runner.SETTINGS",
                        SimpleNamespace(telegram_token="token", telegram_chat_id="chat"))
    result = telegram("test")
    assert result["sent"] is True and calls == ["rate", "rate"]

    calls.clear()
    def timeout(*args, **kwargs):
        calls.append("timeout")
        raise Timeout("network timeout")
    monkeypatch.setattr("riskwatch.runner.requests.post", timeout)
    result = telegram("test")
    assert result["sent"] is False
    assert len(calls) == 3
    assert "Timeout" in result["error"]


def test_scenario_and_limits_defaults():
    from riskwatch.config import SETTINGS
    assert SETTINGS.scenario_id == "prisoner_mobilization"
    assert SETTINGS.scenario_valid_until == "2027-06-30"
    assert SETTINGS.regional_batch_size == 5
    assert SETTINGS.max_forecasts == 500



def test_ai_validity_gate_rejects_fallback_and_free_provider():
    base = {
        "analysis_provider": "openai",
        "analytical_status": "OK",
        "hallucination_guard": "passed_evidence_gate_v2",
        "probability": 42,
    }
    assert _ai_valid(base) is True
    assert _ai_valid({**base, "analysis_provider": "fallback"}) is False
    assert _ai_valid({**base, "analysis_provider": "freellmapi"}) is False
    assert _ai_valid({**base, "hallucination_guard": "fallback_no_claim_without_evidence"}) is False
    assert _ai_valid({**base, "probability": None}) is False


def test_migration_marks_unknown_legacy_and_resets_stuck_cursor():
    import importlib.util
    from pathlib import Path
    migration_path = Path(__file__).resolve().parents[1] / "scripts" / "migrate_state.py"
    spec = importlib.util.spec_from_file_location("riskwatch_state_migration", migration_path)
    migration_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration_module)
    migrate = migration_module.migrate
    state = {
        "forecasts": [
            {"forecast_id": "old-1", "raw_probability": 0, "created_ts": 123},
            {"forecast_id": "verified", "analysis_provider": "openai",
             "analytical_status": "OK", "hallucination_guard": "passed_evidence_gate_v2",
             "legacy_unverified": False},
        ],
        "regional_cursor": 750,
        "regional_cycle": 0,
    }
    result = migrate(state)
    assert result["old_regional_cursor"] == 750
    assert result["new_regional_cursor"] == 0
    assert state["forecasts"][0]["legacy_unverified"] is True
    assert state["forecasts"][0]["analysis_provider"] == "unknown_legacy"
    assert state["forecasts"][0]["raw_probability"] == 0
    assert state["forecasts"][1]["analysis_provider"] == "openai"
    assert state["migration_log"][0]["old_regional_cursor"] == 750



def test_published_root_event_resolves_positive_without_negative_coverage():
    event = {
        "title": "Заключенных направили на военную службу",
        "url": "https://fsin.gov.ru/news/1",
        "published_ts": 150,
    }
    result = resolve_forecasts([_record()], [event], [], now=201)[0]
    assert result["outcome"] == 1
    assert result["resolution_status"] == "resolved_root_event"


def test_publication_outside_forecast_window_does_not_resolve_positive():
    event = {
        "title": "Заключенных направили на военную службу",
        "url": "https://fsin.gov.ru/news/1",
        "published_ts": 99,
    }
    result = resolve_forecasts([_record()], [event], [], now=201)[0]
    assert result["outcome"] is None


def test_zero_executed_queries_do_not_satisfy_negative_coverage():
    snapshots = [{
        "window_ts": 150, "regions_checked": list(REGIONS),
        "regions_checked_count": len(REGIONS), "queries_generated": 20, "queries_executed": 0,
        "queries_failed": 0, "dated_events_found": 1,
    }]
    event = {
        "title": "Колония провела мероприятие",
        "url": "https://example.org/a",
        "published_ts": 150,
    }
    result = resolve_forecasts([_record()], [event], snapshots, now=201)[0]
    assert result["outcome"] is None


def test_migration_cli_dry_run_does_not_modify_state(tmp_path):
    state_path = tmp_path / "state.json"
    original = {
        "forecasts": [{"forecast_id": "old", "raw_probability": 0}],
        "regional_cursor": 750,
        "regional_cycle": 0,
    }
    raw = json.dumps(original, ensure_ascii=False).encode("utf-8")
    state_path.write_bytes(raw)
    script = Path(__file__).resolve().parents[1] / "scripts" / "migrate_state.py"
    subprocess.run([sys.executable, str(script), "--state", str(state_path)],
                   check=True, capture_output=True, text=True)
    assert state_path.read_bytes() == raw
    assert not state_path.with_suffix(".json.bak").exists()


def test_migration_cli_apply_creates_backup_and_preserves_history(tmp_path):
    state_path = tmp_path / "state.json"
    original = {
        "forecasts": [{"forecast_id": "old", "raw_probability": 0}],
        "regional_cursor": 750,
        "regional_cycle": 0,
    }
    raw = json.dumps(original, ensure_ascii=False).encode("utf-8")
    state_path.write_bytes(raw)
    script = Path(__file__).resolve().parents[1] / "scripts" / "migrate_state.py"
    subprocess.run([sys.executable, str(script), "--state", str(state_path), "--apply"],
                   check=True, capture_output=True, text=True)
    backup = state_path.with_suffix(".json.bak")
    assert backup.read_bytes() == raw
    migrated = json.loads(state_path.read_text(encoding="utf-8"))
    assert migrated["regional_cursor"] == 0
    assert migrated["forecasts"][0]["forecast_id"] == "old"
    assert migrated["forecasts"][0]["legacy_unverified"] is True
    assert migrated["migration_log"][0]["old_regional_cursor"] == 750



def test_store_enriches_existing_event_with_later_publication_date(tmp_path):
    store = Store(str(tmp_path / "events.json"))
    base = {"url": "https://example.org/story", "title": "Событие", "snippet": "кратко"}
    assert store.add_events([base]) == 1
    assert _timestamp(store.recent()[0]) == 0
    enriched = {**base, "published_ts": 150, "source": "publisher"}
    assert store.add_events([enriched]) == 0
    event = store.recent()[0]
    assert event["published_ts"] == 150
    assert event["discovered_ts"] > 0
    assert _timestamp(event) == 150




def test_store_forecast_cap_and_calibration_use_same_persisted_slice(tmp_path):
    store = Store(str(tmp_path / "state.json"))
    for index in range(501):
        store.save_forecast({
            "forecast_id": f"forecast-{index}",
            "created_ts": index,
            "resolved": True,
            "outcome": index % 2,
            "raw_probability": 40,
            "issued_probability": None,
            "brier": 0.25,
            "analysis_provider": "openai",
            "analytical_status": "OK",
            "hallucination_guard": "passed_evidence_gate_v2",
            "legacy_unverified": False,
            "scenario_id": "prisoner_mobilization",
        })
    persisted = Store(str(tmp_path / "state.json")).forecasts()
    in_memory = store.forecasts()
    assert len(persisted) == 500
    assert len(in_memory) == 500
    assert persisted[0]["forecast_id"] == "forecast-1"
    assert calibration_summary(persisted) == calibration_summary(in_memory)


def test_runner_has_single_forecast_resolver_source():
    import inspect
    import riskwatch.runner as runner
    source = inspect.getsource(runner)
    assert "def _resolve_forecasts" not in source
    assert "resolve_forecasts(" in source




def test_throttled_decision_does_not_reuse_stale_probability_or_provenance():
    from riskwatch.runner import _throttled_decision
    class PreviousStore:
        def last_decision(self):
            return {
                "analysis_provider": "openai",
                "analytical_status": "OK",
                "hallucination_guard": "passed_evidence_gate_v2",
                "probability": 67,
                "model_probability": 72,
                "risk": 67,
                "model_risk": 72,
                "confidence": 90,
                "scenario_answer": "YES",
            }
    decision = _throttled_decision(PreviousStore())
    assert decision["analysis_provider"] == "not_called"
    assert decision["analytical_status"] == "NOT_ATTEMPTED"
    assert decision["probability"] is None
    assert decision["model_probability"] is None
    assert decision["risk"] is None
    assert decision["model_risk"] is None
    assert decision["confidence"] == 0
    assert decision["scenario_answer"] == "UNKNOWN"
    assert _ai_valid(decision) is False


def test_reservation_unavailable_run_advances_five_regions_without_forecast(monkeypatch, capsys):
    import riskwatch.runner as runner
    from riskwatch.config import REGIONS
    event = {
        "url": "https://fsin.gov.ru/news/example",
        "title": "В исправительном учреждении опубликовано сообщение",
        "snippet": "Официальная информация учреждения",
        "published_ts": 1000,
        "ts": 1000,
        "region": REGIONS[0],
    }
    class FakeStore:
        def __init__(self):
            self.meta = {"regional_cursor": 0, "regional_cycle": 0}
            self.snapshots = []
            self.decisions = []
            self.saved_forecasts = []
        def get_meta(self, key, default=None):
            return self.meta.get(key, default)
        def set_meta(self, key, value):
            self.meta[key] = value
        def record_telemetry(self, snapshot):
            self.snapshots.append(snapshot)
        def telemetry(self):
            return self.snapshots
        def recent(self, limit=3000):
            return [event]
        def add_events(self, events):
            return 0
        def forecasts(self):
            return list(self.saved_forecasts)
        def replace_forecasts(self, records):
            self.saved_forecasts = list(records)
        def save_forecast(self, record):
            self.saved_forecasts.append(record)
        def save_decision(self, decision):
            self.decisions.append(decision)
    store = FakeStore()
    monkeypatch.setattr(runner, "Store", lambda: store)
    monkeypatch.setattr(runner, "_scenario_expired", lambda: False)
    monkeypatch.setattr(runner, "_collect_region_batch", lambda _store, regions: (
        [event],
        {
            "regions_checked": list(regions),
            "queries_generated": 5,
            "queries_executed": 5,
            "queries_failed": 0,
            "dated_events_found": 1,
        },
    ))
    monkeypatch.setattr(runner, "build_evidence_graph", lambda _events: {"nodes": [{"id": "e1"}]})
    monkeypatch.setattr(runner, "compact_chain", lambda _graph: {"metrics": {"chain_score": 0}})
    monkeypatch.setenv("RESERVATION_OK", "false")

    import riskwatch.cli as cli
    monkeypatch.setattr(cli, "run", runner.run)
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert store.meta["regional_cursor"] == 5
    assert store.meta["regional_cycle"] == 0
    assert store.snapshots[-1]["regions_checked"] == REGIONS[:5]
    assert len(set(store.snapshots[-1]["regions_checked"])) == 5
    assert result["probability"] is None
    assert result["risk"] is None
    assert result["model_probability"] is None
    assert result["model_risk"] is None
    assert result["confidence"] == 0
    assert result["analysis_provider"] == "not_called"
    assert store.saved_forecasts == []

def test_migration_real_repository_state_on_temp_copy(tmp_path):
    import hashlib
    import os
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    source = root / "riskwatch_state.json"
    assert source.exists(), "tracked RiskWatch state is required for this acceptance test"
    original_bytes = source.read_bytes()
    original_hash = hashlib.sha256(original_bytes).hexdigest()
    original = json.loads(original_bytes)
    assert len(original["events"]) == 500
    original_forecast_count = len(original["forecasts"])
    assert original_forecast_count >= 200
    assert all(record.get("raw_probability") == 0 for record in original["forecasts"])
    original_cursor = int(original.get("regional_cursor", 0) or 0)
    original_last_ai_ts = original.get("last_ai_ts")
    assert original_cursor >= 0
    assert int(original.get("regional_cycle", 0)) == 0

    target = tmp_path / "riskwatch_state_test.json"
    target.write_bytes(original_bytes)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    script = root / "scripts" / "migrate_state.py"
    dry_run = subprocess.run(
        [sys.executable, str(script), "--state", str(target)],
        check=True, capture_output=True, text=True, env=env,
    )
    assert json.loads(dry_run.stdout)["dry_run"] is True
    assert target.read_bytes() == original_bytes
    assert not target.with_suffix(target.suffix + ".bak").exists()

    subprocess.run(
        [sys.executable, str(script), "--state", str(target), "--apply"],
        check=True, capture_output=True, text=True, env=env,
    )

    backup = target.with_suffix(target.suffix + ".bak")
    assert backup.exists()
    backup_bytes = backup.read_bytes()
    assert len(backup_bytes) == len(original_bytes)
    assert hashlib.sha256(backup_bytes).hexdigest() == original_hash
    migrated = json.loads(target.read_text(encoding="utf-8"))
    expected_cursor = 0 if original_cursor >= len(REGIONS) else original_cursor
    assert migrated["regional_cursor"] == expected_cursor
    assert migrated["regional_cycle"] == 0
    assert len(migrated["forecasts"]) == original_forecast_count
    assert migrated.get("last_ai_ts") == original_last_ai_ts
    assert all(record.get("legacy_unverified") is True for record in migrated["forecasts"])
    assert all(record.get("analysis_provider") == "unknown_legacy" for record in migrated["forecasts"])
    assert [record.get("raw_probability") for record in migrated["forecasts"]] == [
        record.get("raw_probability") for record in original["forecasts"]
    ]
    assert len(migrated["events"]) == 500
    assert {key: event.get("ts") for key, event in migrated["events"].items()} == {
        key: event.get("ts") for key, event in original["events"].items()
    }
    summary = calibration_summary(migrated["forecasts"])
    assert summary["resolved"] == 0
    assert summary["calibration_status"] == "insufficient_history"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    assert len(source.read_bytes()) == len(original_bytes)

def test_uncalibrated_model_probability_is_not_recorded_as_issued_probability():
    forecast = {"scenario_id": "prisoner_mobilization", "next_event_horizon": "7-30d",
                "next_stage": "administrative_preparation", "structure_score": 20,
                "evidence_score": 10, "_events": []}
    record = forecast_record(forecast, 45, now=100, calibrated_probability=None)
    assert record["raw_probability"] == 45
    assert record["issued_probability"] is None
    resolved = resolve_forecasts([record], [{
        "title": "Заключенных направили на военную службу",
        "url": "https://fsin.gov.ru/news/1",
        "published_ts": 150,
    }], [], now=record["deadline_ts"] + 1)[0]
    assert resolved["outcome"] == 1
    assert resolved["issued_brier"] is None
    summary = calibration_summary([{
        **resolved,
        "analysis_provider": "openai",
        "analytical_status": "OK",
    }])
    assert summary["issued_brier"] is None
    assert summary["issued_resolved"] == 0
