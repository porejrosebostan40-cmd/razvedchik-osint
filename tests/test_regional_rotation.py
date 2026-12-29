import tempfile
from pathlib import Path

from riskwatch.config import REGIONS
from riskwatch.runner import BATCH_SIZE, _queries_from_cursor
from riskwatch.store import Store


def _regional(items):
    return [value for label, value in items if label.startswith("region: ")]


def test_regional_rotation_covers_89_regions_in_18_runs():
    assert len(REGIONS) == 89
    assert BATCH_SIZE == 5
    cursor = 0
    batches = []
    wraps = []
    for _ in range(18):
        items, cursor, wrapped = _queries_from_cursor(cursor)
        batches.append(_regional(items))
        wraps.append(wrapped)
    flattened = [region for batch in batches for region in batch]
    assert len(flattened) == 89
    assert len(set(flattened)) == 89
    assert all(set(batches[i]).isdisjoint(batches[i + 1]) for i in range(17))
    assert [len(x) for x in batches] == [5] * 17 + [4]
    assert wraps == [False] * 17 + [True]
    assert cursor == 0


def test_store_persists_cursor_cycle_and_telemetry():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "state.json"
        store = Store(str(path))
        store.set_meta("regional_cursor", 85)
        store.set_meta("regional_cycle", 3)
        store.record_telemetry({
            "window_ts": 100, "regions_checked": ["Адыгея"],
            "regions_checked_count": 1, "queries_executed": 4,
            "queries_failed": 0, "dated_events_found": 1,
        })
        restored = Store(str(path))
        assert restored.get_meta("regional_cursor") == 85
        assert restored.get_meta("regional_cycle") == 3
        assert restored.telemetry()[0]["regions_checked"] == ["Адыгея"]
