import os
import hashlib
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from .config import SETTINGS, REGIONS, SOURCE_TEMPLATES, REGIONAL_TEMPLATES, CORE_TERMS
from .search import search
from .store import Store
from .ai import analyze
from .forecast import build_forecast, forecast_record, calibration_summary, calibrate_probability, render_context, _stage, _timestamp, _has_target, _root_outcome, resolve_forecasts
from .evidence import build_evidence_graph, compact_chain
from .semantics import safe_root_event

BATCH_SIZE = SETTINGS.regional_batch_size
MAX_WORKERS = 8
SCENARIO_ID = SETTINGS.scenario_id
SCENARIO_QUESTION = SETTINGS.scenario_question


def _region(label):
    for r in REGIONS:
        if r in label:
            return r
    return ''


def _regional_matrix():
    return [(f"region: {region}", region) for region in REGIONS]


def _queries(now):
    """Legacy time-slot query builder retained only for compatibility tests; production uses _queries_from_cursor."""
    terms = ' OR '.join(f'"{x}"' for x in CORE_TERMS)
    core = [(n, t.format(terms=terms)) for n, t in SOURCE_TEMPLATES]
    regional = _regional_matrix()
    if not regional:
        return core
    slot = int(now.timestamp()) // 1200
    start = (slot * BATCH_SIZE) % len(regional)
    return core + [regional[(start + i) % len(regional)] for i in range(min(BATCH_SIZE, len(regional)))]


def _queries_from_cursor(cursor=0):
    terms = ' OR '.join(f'"{x}"' for x in CORE_TERMS)
    core = [(n, t.format(terms=terms)) for n, t in SOURCE_TEMPLATES]
    start = int(cursor or 0) % len(REGIONS)
    end = min(start + BATCH_SIZE, len(REGIONS))
    batch = [(f"region: {region}", region) for region in REGIONS[start:end]]
    wrapped = end == len(REGIONS)
    return core + batch, (0 if wrapped else end), wrapped


def _collect_one(item):
    label, q = item
    try:
        results = search(q)
        for e in results:
            e['region'] = _region(label)
            e['kind'] = label
        return results, False
    except Exception:
        return [], True


def _throttled_decision(store):
    # A failed reservation is not a new model result. Never reuse stale
    # probabilities or provenance from the previous decision.
    return {
        "scenario_id": SCENARIO_ID,
        "scenario_question": SCENARIO_QUESTION,
        "scenario_answer": "UNKNOWN",
        "probability": None,
        "model_probability": None,
        "confidence": 0,
        "risk": None,
        "model_risk": None,
        "decision": "WATCH",
        "reason": "AI call not attempted: reservation unavailable",
        "signals": [],
        "missing_indicators": [],
        "next_event": "UNKNOWN",
        "horizon": "UNKNOWN",
        "forecast_basis": "",
        "analysis_provider": "not_called",
        "model_name": None,
        "hallucination_guard": "not_run_reservation_unavailable",
        "pattern": {},
        "evidence_chain": {},
        "analytical_status": "NOT_ATTEMPTED",
    }

def _no_evidence_decision(pattern, chain, signals):
    return {
        'scenario_id': SCENARIO_ID,
        'scenario_question': SCENARIO_QUESTION,
        'scenario_answer': 'UNKNOWN',
        'probability': None,
        'model_probability': None,
        'confidence': 0,
        'risk': None,
        'model_risk': None,
        'decision': 'WATCH',
        'reason': 'No target-specific evidence events survived retrieval/URL validation; analysis not performed',
        'facts': [],
        'inferences': [],
        'evidence_event_ids': [],
        'signals': signals,
        'missing_indicators': ['валидные результаты публичного поиска', 'независимые источники', 'target-specific evidence'],
        'next_event': 'UNKNOWN',
        'horizon': 'UNKNOWN',
        'forecast_basis': 'no evidence',
        'analysis_provider': 'not_called',
        'hallucination_guard': 'not_run_no_evidence',
        'pattern': pattern,
        'evidence_chain': chain,
        'analytical_status': 'FAILED_NO_EVIDENCE',
    }


def _ai_valid(decision):
    return (
        decision.get("analysis_provider") == "openai"
        and decision.get("analytical_status") == "OK"
        and str(decision.get("hallucination_guard", "")).startswith("passed_evidence_gate")
        and isinstance(decision.get("probability"), (int, float))
    )


def _analytical_status(decision):
    provider = decision.get('analysis_provider')
    if provider == 'fallback':
        return 'FAILED_AI'
    if provider == 'not_called' or provider == 'cached':
        return 'NOT_ATTEMPTED'
    if provider == 'openai' and str(decision.get('hallucination_guard', '')).startswith('passed_evidence_gate'):
        return 'OK'
    return 'FAILED_AI'


def telegram(text):
    result = {"sent": False, "status_code": None, "error": None}
    if not SETTINGS.telegram_token or not SETTINGS.telegram_chat_id:
        result["error"] = "telegram_not_configured"
        return result
    for attempt in range(3):
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{SETTINGS.telegram_token}/sendMessage",
                json={"chat_id": SETTINGS.telegram_chat_id, "text": text[:4000]},
                timeout=20,
            )
            result["status_code"] = response.status_code
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            if response.status_code == 200 and payload.get("ok") is True:
                result["sent"] = True
                return result
            result["error"] = str(payload.get("description") or f"telegram_http_{response.status_code}")[:300]
            if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                return result
        except requests.RequestException as exc:
            result["error"] = f"{type(exc).__name__}: {str(exc)[:250]}"
            if attempt == 2:
                return result
    return result


def _evidence_ids(events):
    relevant = [e for e in events if _stage(e) > 0 or safe_root_event(e)]
    relevant = sorted(relevant, key=lambda e: (_stage(e), _timestamp(e)), reverse=True)[:20]
    return [hashlib.sha256((str(e.get('url', '')) + '|' + str(e.get('title', ''))).encode()).hexdigest()[:16] for e in relevant]


def _episode_duplicate(store, forecast, evidence_ids):
    recent = [r for r in store.forecasts() if r.get('scenario_id') == SCENARIO_ID and not r.get('resolved')]
    fp = forecast_record(forecast, 0, evidence_ids=evidence_ids).get('evidence_fingerprint')
    now = datetime.now(timezone.utc).timestamp()
    return any(r.get('evidence_fingerprint') == fp and now - float(r.get('created_ts', 0)) < 6 * 3600 for r in recent)


def _retrieval_telemetry(items, collected, new_events=0, previous_total=0):
    regional_items = [x for x in items if x[0].startswith(('regional', 'region')) or ': ' in x[0]]
    with_results = sum(bool(collected.get(i, [])) for i in range(len(items)))
    regional_with_results = sum(bool(collected.get(i, [])) for i, item in enumerate(items) if item in regional_items)
    attempted = len(items)
    score = round(100 * with_results / attempted, 1) if attempted else 0.0
    filter_counts = {'raw_results':0,'after_search_url_filter':0,'after_site_filter':0,'after_dedup':0}
    for result in collected.values():
        telemetry=getattr(result,'telemetry',{}) or {}
        for key in filter_counts:
            filter_counts[key]+=int(telemetry.get(key,0) or 0)
    filter_counts['events_after_dedup']=int(new_events)
    filter_counts['events_total_valid']=int(previous_total + new_events)
    return {
        'queries_attempted': attempted,
        'queries_with_results': with_results,
        'regional_queries_attempted': len(regional_items),
        'regional_queries_with_results': regional_with_results,
        'result_count': sum(len(v) for v in collected.values()),
        'retrieval_coverage_score': score,
        'coverage_is_retrieval_not_reality': True,
        'filter_counts': filter_counts,
    }


def _collect_region_batch(store, regions_batch):
    """Собирает события для батча регионов с AI-планировщиком и AI-фильтром."""
    from .ai import plan_queries, filter_events

    all_events = []
    telemetry = {
        "regions_planned": len(regions_batch),
        "regions_checked": [],
        "queries_generated": 0,
        "queries_executed": 0,
        "queries_failed": 0,
        "network_requests_failed": 0,
        "raw_results": 0,
        "after_search_url_filter": 0,
        "after_site_filter": 0,
        "after_ai_filter": 0,
        "events_added": 0,
    }

    for region in regions_batch:
        try:
            queries = plan_queries(region)
        except Exception:
            telemetry["queries_failed"] += 1
            continue
        telemetry["queries_generated"] += len(queries)
        if not queries:
            telemetry["queries_failed"] += 1
            continue

        region_events = []
        region_failed = False
        for q in queries:
            try:
                results = search(q)
                search_telemetry = getattr(results, "telemetry", {}) or {}
                telemetry["network_requests_failed"] += int(search_telemetry.get("request_failures", 0) or 0)
                request_successes = search_telemetry.get("request_successes")
                if request_successes is not None and int(request_successes) <= 0:
                    telemetry["queries_failed"] += 1
                    region_failed = True
                    continue
                telemetry["queries_executed"] += 1
                for key in ("raw_results", "after_search_url_filter", "after_site_filter"):
                    telemetry[key] += int(search_telemetry.get(key, 0) or 0)
                for e in results:
                    e["region"] = region
                    e["kind"] = f"AI-planned: {region}"
                    e["query"] = q
                region_events.extend(results)
            except Exception:
                telemetry["queries_failed"] += 1
                region_failed = True
                continue

        print(f"DEBUG region={region} queries={len(queries)} region_events={len(region_events)}", file=__import__("sys").stderr, flush=True)
        if region_events:
            try:
                filtered = filter_events(region_events)
                telemetry["after_ai_filter"] += len(filtered)
                all_events.extend(filtered)
            except Exception:
                telemetry["queries_failed"] += 1
                region_failed = True

        if not region_failed:
            telemetry["regions_checked"].append(region)

    return all_events, telemetry


def _scenario_expired(now=None):
    now = now or datetime.now(timezone.utc)
    try:
        valid_until = datetime.strptime(SETTINGS.scenario_valid_until, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("RISKWATCH_SCENARIO_VALID_UNTIL must use YYYY-MM-DD") from exc
    return now.date() > valid_until


def run():
    store = Store()
    if _scenario_expired():
        return {
            "scenario_id": SCENARIO_ID,
            "scenario_question": SCENARIO_QUESTION,
            "scenario_answer": "UNKNOWN",
            "probability": None,
            "risk": None,
            "confidence": 0,
            "analysis_provider": "not_called",
            "analytical_status": "SCENARIO_EXPIRED",
            "reason": "SCENARIO_EXPIRED",
        }

    cursor = int(store.get_meta("regional_cursor", 0) or 0)
    cycle = int(store.get_meta("regional_cycle", 0) or 0)
    start = cursor % len(REGIONS)
    end = min(start + BATCH_SIZE, len(REGIONS))
    regions_batch = REGIONS[start:end]
    wrapped = end == len(REGIONS)
    next_cursor = 0 if wrapped else end

    events, telemetry = _collect_region_batch(store, regions_batch)
    telemetry["dated_events_found"] = sum(bool(_timestamp(e)) and _has_target(e) for e in events)
    if wrapped:
        store.set_meta("regional_cursor", 0)
        store.set_meta("regional_cycle", cycle + 1)
    else:
        store.set_meta("regional_cursor", next_cursor)

    telemetry_snapshot = {
        "window_ts": datetime.now(timezone.utc).timestamp(),
        "regions_checked": list(dict.fromkeys(telemetry.get("regions_checked", []))),
        "regions_checked_count": len(set(telemetry.get("regions_checked", []))),
        "queries_generated": int(telemetry.get("queries_generated", 0)),
        "queries_executed": int(telemetry.get("queries_executed", 0)),
        "queries_failed": int(telemetry.get("queries_failed", 0)),
        "network_requests_failed": int(telemetry.get("network_requests_failed", 0)),
        "dated_events_found": int(telemetry.get("dated_events_found", 0)),
        "regional_cycle": int(store.get_meta("regional_cycle", cycle) or 0),
    }
    if hasattr(store, "record_telemetry"):
        store.record_telemetry(telemetry_snapshot)

    previous_total = len(store.recent(3000))

    import json as _json
    from pathlib import Path as _Path
    _Path("/tmp/riskwatch_pre_a1.json").write_text(
        _json.dumps([
            {
                "url": e.get("url", ""),
                "title": e.get("title", ""),
                "snippet": e.get("snippet", ""),
                "query": e.get("query", ""),
                "region": e.get("region", ""),
            }
            for e in events
        ], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    import sys as _sys
    print(f"DEBUG PRE-A1: {len(events)} events", file=_sys.stderr)

    new_events = store.add_events([e for e in events if _has_target(e)])
    telemetry["events_added"] = new_events

    all_events = store.recent(3000)
    resolved = resolve_forecasts(store.forecasts(), all_events, store.telemetry() if hasattr(store, 'telemetry') else [])
    if resolved != store.forecasts():
        store.replace_forecasts(resolved)

    scenario_events = [e for e in all_events if _has_target(e)]
    pattern = build_forecast(scenario_events)
    graph = build_evidence_graph(all_events)
    chain = compact_chain(graph)
    pattern["evidence_chain"] = chain
    pattern["retrieval"] = telemetry
    pattern["retrieval"]["regional_cursor"] = int(store.get_meta("regional_cursor", 0) or 0)
    pattern["retrieval"]["regional_cycle"] = int(store.get_meta("regional_cycle", 0) or 0)
    pattern["retrieval"]["regional_batch_wrapped"] = wrapped
    pattern["retrieval"]["regional_collection_failed"] = False

    signals = [f"pattern_stage={pattern.get('pattern_stage',0)}", f"structure_score={pattern.get('structure_score',0)}"]

    if not all_events or not graph.get("nodes"):
        decision = _no_evidence_decision(pattern, chain, signals)
        decision["calibration"] = calibration_summary(resolved)
        decision["probability_calibration"] = {"probability": None, "status": "no_evidence", "sample": len([r for r in resolved if r.get("resolved")])}
        store.save_decision(decision)
        return decision

    calibration = calibration_summary(resolved)
    if os.getenv("RESERVATION_OK", "").lower() == "true":
        decision = analyze(scenario_events, pattern, graph)
    else:
        decision = _throttled_decision(store)

    decision["analytical_status"] = _analytical_status(decision)
    raw_model_probability = decision.get("probability")
    ai_valid = _ai_valid(decision)
    model_probability = int(raw_model_probability) if ai_valid else None
    horizon = pattern.get("next_event_horizon")
    cal = calibrate_probability(model_probability, resolved, horizon=horizon) if ai_valid else {
        "probability": None, "status": "invalid_ai_or_missing_probability",
        "sample": len([x for x in resolved if x.get("outcome") in (0, 1)]),
    }
    calibrated = ai_valid and cal.get("status") in ("preliminary", "measured")
    calibrated_probability = float(cal.get("probability")) if calibrated else None
    issued_probability = calibrated_probability if calibrated else None

    decision["model_probability"] = model_probability
    decision["probability"] = issued_probability
    decision["probability_calibration"] = cal
    decision["model_risk"] = int(decision["risk"]) if ai_valid and decision.get("risk") is not None else None
    decision["risk"] = round(issued_probability) if calibrated else None
    if not ai_valid:
        decision["confidence"] = 0
    decision["pattern"] = pattern
    decision["signals"] = signals
    decision["calibration"] = calibration
    decision["evidence_chain"] = chain
    decision["scenario_question"] = SCENARIO_QUESTION
    decision["next_event"] = pattern.get("next_stage", "UNKNOWN")
    decision["horizon"] = horizon or "UNKNOWN"
    decision["forecast_basis"] = render_context(pattern, calibration)
    decision["analytical_status"] = _analytical_status(decision)

    evidence_ids = _evidence_ids(all_events)
    if ai_valid and not _episode_duplicate(store, pattern, evidence_ids):
        forecast = forecast_record(pattern, model_probability, evidence_ids=evidence_ids, calibrated_probability=issued_probability)
        forecast.update({
            "analysis_provider": decision.get("analysis_provider"),
            "analytical_status": decision.get("analytical_status"),
            "hallucination_guard": decision.get("hallucination_guard"),
            "model_name": decision.get("model_name"),
            "legacy_unverified": False,
        })
        store.save_forecast(forecast)
    decision["calibration"] = calibration_summary(store.forecasts())
    decision["telegram_delivery"] = {"sent": False, "status_code": None, "error": "not_attempted"}

    p = float(decision.get("probability")) if decision.get("probability") is not None else None
    c = int(decision.get("confidence", 0))
    answer = decision.get("scenario_answer", "UNKNOWN")
    structural_warning = (not calibrated and int(pattern.get("evidence_score", 0)) >= 75 and int(pattern.get("structure_score", 0)) >= 65 and int(chain.get("metrics", {}).get("chain_score", 0)) >= 55)
    if (calibrated and p is not None and p >= SETTINGS.alert_threshold) or structural_warning:
        alert_type = "CALIBRATED_RISK_ALERT" if calibrated else "STRUCTURAL_WARNING_UNCALIBRATED"
        probability_text = f"{p:.1f}%" if p is not None else "UNAVAILABLE"
        delivery = telegram("RISKWATCH %s\n\n%s\n\nОтвет системы: %s\nКалиброванная вероятность: %s\nМодельная некалиброванная оценка: %s\nМодельный риск: %s/100\nУверенность модели: %s%%\n\nСледующий вероятный шаг: %s\nГоризонт: %s\nЦепь доказательств: %s/100\n\n%s\n\nСигналы: %s\nОтсутствующие индикаторы: %s" % (
            alert_type, SCENARIO_QUESTION, answer, probability_text, decision.get("model_probability") if decision.get("model_probability") is not None else "UNAVAILABLE", decision.get("model_risk") if decision.get("model_risk") is not None else "UNAVAILABLE", c,
            decision.get("next_event", "UNKNOWN"), decision.get("horizon", "UNKNOWN"), chain.get("metrics", {}).get("chain_score", 0), decision.get("reason", ""),
            "; ".join(decision.get("signals", [])[:6]), "; ".join(decision.get("missing_indicators", [])[:6])
        ))
        decision["telegram_delivery"] = delivery
    store.save_decision(decision)
    return decision
