"""Conservative publication-date extraction for public search results."""
import json
import re
from datetime import date, datetime, time, timezone
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}
MONTH_PATTERN = "|".join(MONTHS)
DATE_PATTERNS = (
    re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4})(?!\d)"),
    re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)"),
    re.compile(rf"(?iu)(?<!\d)(\d{{1,2}})\s+({MONTH_PATTERN})\s+(\d{{4}})(?!\d)"),
)
URL_DATE = re.compile(r"/(20\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)")


def _validated(value, now=None):
    if value is None:
        return None
    now_ts = (now or datetime.now(timezone.utc)).timestamp() if isinstance(now, datetime) or now is None else float(now)
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(float(value), timezone.utc)
        else:
            raw = str(value).strip()
            if not raw:
                return None
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                dt = None
            if dt is None:
                match = DATE_PATTERNS[0].search(raw)
                if match:
                    day, month, year = map(int, match.groups())
                    dt = datetime(year, month, day, tzinfo=timezone.utc)
                else:
                    match = DATE_PATTERNS[1].search(raw)
                    if match:
                        year, month, day = map(int, match.groups())
                        dt = datetime(year, month, day, tzinfo=timezone.utc)
                    else:
                        match = DATE_PATTERNS[2].search(raw)
                        if not match:
                            return None
                        day, month_name, year = match.groups()
                        dt = datetime(int(year), MONTHS[month_name.lower()], int(day), tzinfo=timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        ts = dt.timestamp()
        if ts <= 0 or ts > now_ts + 3600:
            return None
        return ts
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _from_text(text, now=None):
    if not text:
        return None
    for pattern in DATE_PATTERNS:
        match = pattern.search(str(text))
        if match:
            return _validated(match.group(0), now)
    return None


def _from_url(url, now=None):
    match = URL_DATE.search(urlparse(str(url)).path)
    return _validated("-".join(match.groups()), now) if match else None


def _walk_jsonld(value):
    if isinstance(value, dict):
        if value.get("datePublished"):
            yield value["datePublished"]
        for child in value.values():
            yield from _walk_jsonld(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_jsonld(child)


def _from_html(html, now=None):
    """Return (timestamp, source) for the first validated HTML publication date."""
    soup = BeautifulSoup(html, "html.parser")
    selectors = (
        'meta[property="article:published_time"]',
        'meta[name="pubdate"]',
        'meta[name="publishdate"]',
        'meta[itemprop="datePublished"]',
    )
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            ts = _validated(node.get("content") or node.get("datetime"), now)
            if ts:
                return ts, "html_meta"
    for node in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(node.string or node.get_text())
        except (ValueError, TypeError):
            continue
        for value in _walk_jsonld(payload):
            ts = _validated(value, now)
            if ts:
                return ts, "json_ld"
    for node in soup.select("time[datetime]"):
        ts = _validated(node.get("datetime"), now)
        if ts:
            return ts, "time_tag"
    return None, None


def _date_result(ts, source):
    if not ts:
        return {"published_ts": None, "published": None, "published_source": None}
    return {
        "published_ts": ts,
        "published": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        "published_source": source,
    }


def extract_publication_date(event, now=None, fetch_page=True, timeout=6):
    """Return confirmed publication fields and provenance; never substitute discovery time."""
    event = event or {}
    for candidate in (event.get("published_ts"), event.get("published"), event.get("date")):
        ts = _validated(candidate, now)
        if ts:
            return _date_result(ts, event.get("published_source") or "existing")
    ts = _from_text(event.get("snippet", ""), now) or _from_text(event.get("title", ""), now)
    source = "snippet" if ts else None
    if not ts:
        ts = _from_url(event.get("url", ""), now)
        if ts:
            source = "url"
    if not ts and fetch_page:
        url = str(event.get("url", ""))
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            try:
                response = requests.get(url, headers={"User-Agent": "RiskWatch/1.0 (+public-source-monitoring)"},
                                         timeout=timeout, allow_redirects=True, stream=True)
                response.raise_for_status()
                chunks = []
                size = 0
                for chunk in response.iter_content(16384):
                    if not chunk:
                        continue
                    size += len(chunk)
                    chunks.append(chunk)
                    if size >= 512_000:
                        break
                encoding = response.encoding or "utf-8"
                html = b"".join(chunks).decode(encoding, errors="replace")
                ts, source = _from_html(html, now)
            except (requests.RequestException, UnicodeError, LookupError):
                ts, source = None, None
    return _date_result(ts, source)
