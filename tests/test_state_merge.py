from riskwatch.state_merge import merge_events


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
