"""Stream identity helpers."""

from __future__ import annotations

import uuid

STREAM_ID_NAMESPACE = uuid.UUID("6f286924-a886-5b85-97b6-b9d2f587d9e5")


def make_stream_id(stream: dict) -> str:
    raw_id = str(stream.get("id") or "").strip()
    if raw_id:
        try:
            return uuid.UUID(raw_id).hex
        except ValueError:
            return uuid.uuid5(STREAM_ID_NAMESPACE, raw_id).hex

    seed = f"{stream.get('name', '')}|{stream.get('url', '')}"
    return uuid.uuid5(STREAM_ID_NAMESPACE, seed).hex
