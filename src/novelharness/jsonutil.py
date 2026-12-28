from __future__ import annotations

import json
import re
from typing import Any

from .errors import JsonParseError

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
_DECODER = json.JSONDecoder()


def _try_loads(text: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return False, None


def extract_json(text: str) -> Any:
    if text is None:
        raise JsonParseError("Không có nội dung JSON.")
    stripped = text.strip()
    ok, value = _try_loads(stripped)
    if ok:
        return value
    for match in _FENCE_RE.finditer(text):
        inner = match.group(1).strip()
        ok, value = _try_loads(inner)
        if ok:
            return value
    for i, ch in enumerate(text):
        if ch not in "{[":
            continue
        try:
            value, _ = _DECODER.raw_decode(text[i:])
        except json.JSONDecodeError:
            continue
        return value
    raise JsonParseError("Không tìm thấy JSON hợp lệ trong phản hồi.")
