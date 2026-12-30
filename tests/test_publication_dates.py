from datetime import datetime, timezone
import base64
from urllib.parse import quote

import requests

from riskwatch.dates import extract_publication_date
from riskwatch.search import _clean


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def test_extract_article_published_time_meta(monkeypatch):
    html = '<meta property="article:published_time" content="2026-12-15T10:30:00+03:00">'
    class Response:
        encoding = "utf-8"
        def raise_for_status(self): pass
        def iter_content(self, size): yield html.encode()
    monkeypatch.setattr("riskwatch.dates.requests.get", lambda *a, **k: Response())
    result = extract_publication_date({"url": "https://example.org/story", "title": "Осужденные"}, now=NOW)
    assert result["published_ts"] == datetime(2026, 12, 15, 7, 30, tzinfo=timezone.utc).timestamp()
    assert result["published"].startswith("2026-12-15T07:30:00")
    assert result["published_source"] == "html_meta"


def test_extract_jsonld_date_published_and_ignore_modified(monkeypatch):
    html = '''<script type="application/ld+json">
    {"@type":"NewsArticle","datePublished":"2026-12-14T09:00:00Z","dateModified":"2026-12-20T09:00:00Z"}
    </script>'''
    class Response:
        encoding = "utf-8"
        def raise_for_status(self): pass
        def iter_content(self, size): yield html.encode()
    monkeypatch.setattr("riskwatch.dates.requests.get", lambda *a, **k: Response())
    result = extract_publication_date({"url": "https://example.org/story"}, now=NOW)
    assert result["published_ts"] == datetime(2026, 12, 14, 9, tzinfo=timezone.utc).timestamp()
    assert result["published_source"] == "json_ld"


def test_date_modified_alone_is_not_publication_date(monkeypatch):
    html = '<script type="application/ld+json">{"dateModified":"2026-12-20T09:00:00Z"}</script>'
    class Response:
        encoding = "utf-8"
        def raise_for_status(self): pass
        def iter_content(self, size): yield html.encode()
    monkeypatch.setattr("riskwatch.dates.requests.get", lambda *a, **k: Response())
    result = extract_publication_date({"url": "https://example.org/story", "discovered_ts": 123}, now=NOW)
    assert result == {"published_ts": None, "published": None, "published_source": None}


def test_extract_time_datetime(monkeypatch):
    html = '<time datetime="2026-12-13T08:15:00Z">13 декабря</time>'
    class Response:
        encoding = "utf-8"
        def raise_for_status(self): pass
        def iter_content(self, size): yield html.encode()
    monkeypatch.setattr("riskwatch.dates.requests.get", lambda *a, **k: Response())
    result = extract_publication_date({"url": "https://example.org/story"}, now=NOW)
    assert result["published_ts"] == datetime(2026, 12, 13, 8, 15, tzinfo=timezone.utc).timestamp()
    assert result["published_source"] == "time_tag"


def test_extract_russian_snippet_date_without_http():
    result = extract_publication_date(
        {"url": "https://example.org/story", "snippet": "Опубликовано 15 декабря 2026 года"},
        now=NOW, fetch_page=False,
    )
    assert result["published_ts"] == datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp()
    assert result["published_source"] == "snippet"


def test_extract_numeric_and_iso_snippet_dates():
    numeric = extract_publication_date({"snippet": "15.12.2026"}, now=NOW, fetch_page=False)
    iso = extract_publication_date({"snippet": "Дата: 2026-12-16"}, now=NOW, fetch_page=False)
    assert numeric["published_ts"] == datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp()
    assert numeric["published_source"] == "snippet"
    assert iso["published_ts"] == datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp()
    assert iso["published_source"] == "snippet"


def test_extract_url_date_without_http():
    result = extract_publication_date({"url": "https://example.org/news/2026/12/12/story"}, now=NOW, fetch_page=False)
    assert result["published_ts"] == datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp()
    assert result["published_source"] == "url"


def test_invalid_and_future_dates_are_rejected_without_discovery_fallback():
    invalid = extract_publication_date(
        {"snippet": "32.13.2026", "discovered_ts": 123}, now=NOW, fetch_page=False,
    )
    future = extract_publication_date(
        {"snippet": "31.12.2026", "discovered_ts": 123}, now=NOW, fetch_page=False,
    )
    assert invalid == {"published_ts": None, "published": None, "published_source": None}
    assert future == {"published_ts": None, "published": None, "published_source": None}


def test_existing_published_date_is_normalized():
    result = extract_publication_date({"published": "2026-12-10T12:00:00+03:00"}, now=NOW, fetch_page=False)
    assert result["published_ts"] == datetime(2026, 12, 10, 9, tzinfo=timezone.utc).timestamp()
    assert result["published_source"] == "existing"


def test_duckduckgo_redirect_is_unwrapped():
    target = "https://example.org/story?id=1"
    wrapped = "https://duckduckgo.com/l/?uddg=" + quote(target, safe="")
    assert _clean(wrapped) == target


def test_bing_ck_a_redirect_is_unwrapped():
    target = "https://example.org/??"
    token = "a1" + base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    wrapped = "https://www.bing.com/ck/a?u=" + quote(token, safe="")
    assert _clean(wrapped) == target


def test_search_counts_total_network_failure_as_failed_query(monkeypatch):
    from riskwatch.search import search
    calls = []
    def fail(*args, **kwargs):
        calls.append(1)
        raise requests.Timeout("offline")
    monkeypatch.setattr("riskwatch.search.requests.get", fail)
    result = search("ФСИН осужденные", limit=1)
    assert len(calls) == 2
    assert result.telemetry["request_successes"] == 0
    assert result.telemetry["request_failures"] == 2


def test_search_counts_successful_empty_responses_as_executed(monkeypatch):
    from riskwatch.search import search
    class Response:
        text = "<html><body>no results</body></html>"
        def raise_for_status(self): pass
    monkeypatch.setattr("riskwatch.search.requests.get", lambda *a, **k: Response())
    result = search("ФСИН осужденные", limit=1)
    assert result.telemetry["request_successes"] == 2
    assert result.telemetry["request_failures"] == 0


def test_region_is_not_marked_checked_when_all_search_engines_fail(monkeypatch):
    import riskwatch.runner as runner
    from riskwatch.search import SearchResult
    import riskwatch.ai as ai
    monkeypatch.setattr(ai, "plan_queries", lambda region: ["ФСИН регион"])
    monkeypatch.setattr(ai, "filter_events", lambda events: events)
    monkeypatch.setattr(
        runner, "search",
        lambda query: SearchResult([], {"request_successes": 0, "request_failures": 2}),
    )
    events, telemetry = runner._collect_region_batch(None, ["Тестовый регион"])
    assert events == []
    assert telemetry["queries_executed"] == 0
    assert telemetry["queries_failed"] == 1
    assert telemetry["network_requests_failed"] == 2
    assert telemetry["regions_checked"] == []
