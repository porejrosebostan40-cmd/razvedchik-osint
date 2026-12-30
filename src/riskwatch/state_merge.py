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
