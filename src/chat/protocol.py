"""Line-delimited JSON protocol for LAN chat."""

from __future__ import annotations

import json
import time
from typing import Any

MAX_HISTORY = 100
DEFAULT_CHUNK_SIZE = 32 * 1024  # 32 KiB raw bytes (~43 KiB base64)


def encode_message(payload: dict[str, Any]) -> bytes:
    """Serialize a protocol message to UTF-8 JSON terminated by newline."""
    return (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def decode_message(line: bytes) -> dict[str, Any] | None:
    """Parse a single JSON line; returns None on malformed input."""
    text = line.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


def make_chat_event(
    nick: str,
    color: str,
    text: str,
    ts: float | None = None,
) -> dict[str, Any]:
    return {
        "type": "chat",
        "nick": nick,
        "color": color,
        "text": text,
        "ts": ts if ts is not None else time.time(),
    }


def make_system_event(text: str, ts: float | None = None) -> dict[str, Any]:
    return {
        "type": "system",
        "text": text,
        "ts": ts if ts is not None else time.time(),
    }
