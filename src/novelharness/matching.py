from __future__ import annotations

import re

from .index import ENTITY_KINDS, IndexEntry
from .textutil import normalize_text


def _entity_entries(entries: list[IndexEntry]) -> list[IndexEntry]:
    return [e for e in entries if e.kind in ENTITY_KINDS]


def _names(entry: IndexEntry) -> list[str]:
    return [entry.title, *entry.aliases]


def find_mentions(text: str, entries: list[IndexEntry]) -> list[str]:
    norm_text = normalize_text(text)
    found: list[str] = []
    seen: set[str] = set()
    for entry in _entity_entries(entries):
        matched = False
        for name in _names(entry):
            norm = normalize_text(name).strip()
            if not norm:
                continue
            pattern = rf"(?<!\w){re.escape(norm)}(?!\w)"
            if re.search(pattern, norm_text):
                matched = True
                break
        if matched and entry.path not in seen:
            seen.add(entry.path)
            found.append(entry.path)
    return found


def find_by_name(name: str, entries: list[IndexEntry]) -> list[str]:
    target = normalize_text(name).strip()
    if not target:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for entry in _entity_entries(entries):
        if entry.path in seen:
            continue
        if any(normalize_text(n).strip() == target for n in _names(entry) if n):
            seen.add(entry.path)
            found.append(entry.path)
    return found
