"""Conflict-safe merging of RiskWatch event metadata."""


PRESERVE_REMOTE_IF_LOCAL_EMPTY = (
    "published_ts",
    "published",
    "discovered_ts",
    "published_source",
)


def merge_event(remote_event, local_event):
    """Prefer local values, but never erase established metadata with null/empty values."""
    remote = remote_event if isinstance(remote_event, dict) else {}
    local = local_event if isinstance(local_event, dict) else {}
    merged = dict(remote)
    merged.update(local)
    for key in PRESERVE_REMOTE_IF_LOCAL_EMPTY:
        if local.get(key) in (None, "") and remote.get(key) not in (None, ""):
            merged[key] = remote[key]
    return merged


def merge_events(remote_events, local_events):
    """Merge event dictionaries by event id, preserving remote metadata on null overwrites."""
    remote = remote_events if isinstance(remote_events, dict) else {}
    local = local_events if isinstance(local_events, dict) else {}
    merged = dict(remote)
    for event_id, local_event in local.items():
        remote_event = merged.get(event_id)
        if isinstance(remote_event, dict) and isinstance(local_event, dict):
            merged[event_id] = merge_event(remote_event, local_event)
        else:
            merged[event_id] = local_event
    return merged



def merge_decisions(remote_decisions, local_decisions, limit=80):
    """Deduplicate decision history by timestamp; prefer the current local snapshot."""
    import json

    merged = {}
    for decision in list(remote_decisions or []) + list(local_decisions or []):
        if not isinstance(decision, dict):
            continue
        timestamp = decision.get("ts")
        if timestamp is None:
            key = ("record", json.dumps(decision, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        else:
            key = ("ts", str(timestamp))
        merged[key] = decision

    def sort_key(decision):
        try:
            return float(decision.get("ts", 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    return sorted(merged.values(), key=sort_key)[-max(1, int(limit)):]



def merge_migration_log(remote_log, local_log, limit=100):
    """Deduplicate migration audit entries by canonical JSON while preserving order."""
    import json

    unique = {}
    for entry in list(remote_log or []) + list(local_log or []):
        if not isinstance(entry, dict):
            continue
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        unique[key] = entry
    return list(unique.values())[-max(1, int(limit)):]
