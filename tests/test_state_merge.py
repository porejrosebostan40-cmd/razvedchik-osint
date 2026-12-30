from riskwatch.state_merge import merge_events, merge_decisions, merge_migration_log


def test_merge_events_preserves_remote_publication_metadata_when_local_is_null():
    remote = {
        "event-1": {
            "url": "https://example.org/a",
            "published_ts": 1765000000,
            "published": "2025-12-06T00:00:00+00:00",
            "discovered_ts": 1765000100,
            "published_source": "html_meta",
            "title": "remote title",
        }
    }
    local = {
        "event-1": {
            "url": "https://example.org/a",
            "published_ts": None,
            "published": None,
            "discovered_ts": None,
            "published_source": None,
            "title": "local title",
        }
    }

    merged = merge_events(remote, local)["event-1"]

    assert merged["title"] == "local title"
    assert merged["published_ts"] == remote["event-1"]["published_ts"]
    assert merged["published"] == remote["event-1"]["published"]
    assert merged["discovered_ts"] == remote["event-1"]["discovered_ts"]
    assert merged["published_source"] == "html_meta"


def test_merge_events_accepts_new_local_metadata_and_keeps_remote_only_fields():
    remote = {"event-1": {"published_ts": None, "extra_remote": "keep"}}
    local = {"event-1": {"published_ts": 1765000000}, "event-2": {"title": "new"}}

    merged = merge_events(remote, local)

    assert merged["event-1"]["published_ts"] == 1765000000
    assert merged["event-1"]["extra_remote"] == "keep"
    assert merged["event-2"] == {"title": "new"}


def test_merge_events_handles_missing_or_malformed_collections():
    assert merge_events(None, {"a": {"title": "local"}}) == {"a": {"title": "local"}}
    assert merge_events({"a": {"title": "remote"}}, None) == {"a": {"title": "remote"}}



def test_merge_decisions_deduplicates_repeated_history_and_keeps_new_main_record():
    shared = {"ts": 100.0, "analysis_provider": "fallback", "reason": "same decision"}
    branch_only = {"ts": 90.0, "analysis_provider": "fallback", "reason": "older branch decision"}
    main_only = {"ts": 110.0, "analysis_provider": "fallback", "reason": "new main decision"}

    merged = merge_decisions(
        [shared] * 40 + [main_only],
        [branch_only] + [shared] * 40,
        limit=80,
    )

    assert merged == [branch_only, shared, main_only]


def test_merge_decisions_prefers_local_record_for_same_timestamp():
    remote = {"ts": 100.0, "reason": "remote"}
    local = {"ts": 100.0, "reason": "local current run"}

    assert merge_decisions([remote], [local]) == [local]


def test_merge_decisions_uses_full_record_when_timestamp_is_missing():
    a = {"reason": "first"}
    b = {"reason": "second"}

    assert merge_decisions([a, a], [b]) == [a, b]



def test_merge_migration_log_deduplicates_repeated_audit_entries():
    migrated = {
        "migration": "riskwatch_integrity_p0",
        "old_regional_cursor": 750,
        "new_regional_cursor": 0,
    }
    later = {"migration": "second_migration", "old_regional_cursor": 0, "new_regional_cursor": 5}

    assert merge_migration_log([migrated], [migrated, later]) == [migrated, later]
