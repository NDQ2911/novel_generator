from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from .errors import FrontmatterError
from .textutil import normalize_text

_FENCE = "---"


@dataclass
class Doc:
    meta: dict
    body: str


def parse_text(text: str) -> Doc:
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0] != _FENCE:
        return Doc({}, text)
    try:
        closing = lines.index(_FENCE, 1)
    except ValueError as exc:
        raise FrontmatterError("Thiếu dòng '---' đóng frontmatter") from exc
    raw_yaml = "\n".join(lines[1:closing])
    try:
        data = yaml.safe_load(raw_yaml) if raw_yaml.strip() else None
    except yaml.YAMLError as exc:
        raise FrontmatterError(f"YAML frontmatter không hợp lệ: {exc}") from exc
    if data is not None and not isinstance(data, dict):
        raise FrontmatterError("Frontmatter phải là một ánh xạ YAML (key: value)")
    body = "\n".join(lines[closing + 1:])
    return Doc(dict(data or {}), body)


def dump_text(doc: Doc) -> str:
    if doc.meta:
        yaml_text = yaml.safe_dump(doc.meta, allow_unicode=True, sort_keys=False).rstrip("\n")
        return f"{_FENCE}\n{yaml_text}\n{_FENCE}\n{doc.body}"
    return f"{_FENCE}\n{_FENCE}\n{doc.body}"


def read_doc(path: Path) -> Doc:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise FrontmatterError(f"{path}: không đọc được file UTF-8: {exc}") from exc
    try:
        return parse_text(text)
    except FrontmatterError as exc:
        raise FrontmatterError(f"{path}: {exc}") from exc


def write_text_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_doc(path: Path, doc: Doc) -> None:
    write_text_atomic(path, dump_text(doc))


def slugify(name: str) -> str:
    norm = normalize_text(name)
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return slug
