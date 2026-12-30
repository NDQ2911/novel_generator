"""Quản lý thư viện nhiều truyện trong một thư mục gốc."""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from .config import Config, load_config
from .errors import HarnessError, NotFoundError, ValidationError
from .frontmatter import read_doc, slugify, write_doc
from .index import rebuild_index
from .scaffold import init_project
from .story import Story

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


@dataclass
class StoryCard:
    slug: str
    name: str
    premise: str
    latest_chapter: int
    character_count: int
    event_count: int
    updated: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class StoryOverview:
    slug: str
    name: str
    premise: str
    latest_chapter: int
    latest_draft_chapter: int
    character_count: int
    event_count: int
    note_count: int
    pending: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_slug(value: str, *, what: str = "slug") -> str:
    """Kiểm tra slug an toàn (chữ thường, số, gạch ngang; tối đa 64 ký tự)."""
    if not isinstance(value, str) or not SLUG_RE.fullmatch(value):
        raise ValidationError(
            f"{what} không hợp lệ: {value!r} (chỉ dùng chữ thường, số và dấu gạch ngang)."
        )
    return value


def _percent_decoded(rel: str) -> str:
    decoded = rel
    for _ in range(5):
        try:
            next_decoded = unquote(decoded, encoding="utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValidationError(f"Đường dẫn chứa mã hoá % không hợp lệ: {rel!r}") from exc
        if next_decoded == decoded:
            return decoded
        decoded = next_decoded
    return decoded


def safe_story_path(root: Path, rel: str) -> Path:
    """Ghép đường dẫn tương đối vào root và chặn mọi kiểu thoát khỏi root."""
    root = Path(root)
    if not isinstance(rel, str) or not rel.strip() or "\x00" in rel:
        raise ValidationError(f"Đường dẫn không hợp lệ: {rel!r}")
    if "\\" in rel:
        raise ValidationError(f"Đường dẫn không được chứa dấu '\\': {rel!r}")
    if "%" in rel:
        decoded = _percent_decoded(rel)
        if decoded != rel and (
            ".." in decoded
            or "/" in decoded
            or "\\" in decoded
            or "\x00" in decoded
            or _DRIVE_RE.match(decoded)
        ):
            raise ValidationError(f"Đường dẫn chứa mã hoá % nguy hiểm: {rel!r}")
    if rel.startswith("/") or _DRIVE_RE.match(rel):
        raise ValidationError(f"Đường dẫn tuyệt đối không được phép: {rel!r}")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValidationError(f"Đường dẫn không hợp lệ (không được chứa '..'): {rel!r}")
    root_resolved = root.resolve()
    candidate = (root_resolved / Path(*parts)).resolve()
    if not candidate.is_relative_to(root_resolved) or candidate == root_resolved:
        raise ValidationError(f"Đường dẫn vượt ra ngoài thư mục truyện: {rel!r}")
    return candidate


def _backup_file(cache_dir: Path, src: Path) -> Path | None:
    src = Path(src)
    if not src.exists():
        return None
    history = Path(cache_dir) / "history"
    history.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    stamp = f"{now.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}"
    target = history / f"{stamp}-{src.name}"
    i = 2
    while target.exists():
        target = history / f"{stamp}-{i}-{src.name}"
        i += 1
    shutil.copy2(src, target)
    return target


def _premise_meta(story_root: Path) -> tuple[str, str, str | None]:
    path = Path(story_root) / "bible" / "premise.md"
    if not path.is_file():
        return "", "", None
    try:
        doc = read_doc(path)
    except (HarnessError, OSError, UnicodeDecodeError) as exc:
        return "", "", f"Không đọc được bible/premise.md: {exc}"
    raw_name = doc.meta.get("name")
    raw_desc = doc.meta.get("description")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    premise = raw_desc.strip() if isinstance(raw_desc, str) else ""
    return name, premise, None


def _count_md(folder: Path) -> int:
    if not folder.is_dir():
        return 0
    return sum(1 for path in folder.glob("*.md") if path.is_file())


def _latest_updated(story_root: Path) -> str:
    if not story_root.exists():
        return ""
    latest = 0.0
    for path in story_root.rglob("*"):
        try:
            rel = path.relative_to(story_root)
        except ValueError:
            continue
        if ".harness" in rel.parts or rel.as_posix() == "index.md":
            continue
        if not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > latest:
            latest = mtime
    if latest <= 0:
        return ""
    return datetime.fromtimestamp(latest).isoformat(timespec="seconds")


def _pending_sort_key(key: str) -> tuple[int, int, str]:
    if key.isascii() and key.isdigit():
        try:
            return (0, int(key), key)
        except ValueError:
            pass
    return (1, 0, key)


def _pending_keys(cache_dir: Path) -> list[str]:
    path = Path(cache_dir) / "state-pending.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    keys = [key for key in data if isinstance(key, str) and key.strip()]
    return sorted(keys, key=_pending_sort_key)


def _build_card(slug: str, project_root: Path, cfg: Config | None, warnings: list[str]) -> StoryCard:
    story = Story(cfg.story_dir if cfg is not None else project_root / "story")
    name, premise, read_warning = _premise_meta(story.root)
    all_warnings = list(warnings)
    if read_warning:
        all_warnings.append(read_warning)
    if cfg is None or not name:
        name = slug
    return StoryCard(
        slug=slug,
        name=name,
        premise=premise,
        latest_chapter=story.latest_official_chapter(),
        character_count=_count_md(story.root / "bible" / "characters"),
        event_count=_count_md(story.root / "events"),
        updated=_latest_updated(story.root),
        warnings=all_warnings,
    )


class Library:
    """Thư viện truyện: mỗi truyện là một thư mục con có config.toml."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

    def list_stories(self) -> list[StoryCard]:
        """Liệt kê truyện hợp lệ (bỏ thư mục ẩn và thư mục không có config.toml)."""
        cards: list[StoryCard] = []
        try:
            entries = sorted(self.root.iterdir(), key=lambda p: p.name)
        except OSError:
            return cards
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not (entry / "config.toml").is_file():
                continue
            try:
                slug = validate_slug(entry.name)
            except ValidationError:
                continue
            try:
                cfg: Config | None = load_config(entry)
                warnings: list[str] = []
            except (HarnessError, OSError, UnicodeDecodeError) as exc:
                cfg = None
                warnings = [f"Không đọc được config.toml: {exc}"]
            cards.append(_build_card(slug, entry, cfg, warnings))
        return cards

    def _unique_slug(self, base: str) -> str:
        candidate = base
        i = 2
        while (self.root / candidate).exists():
            suffix = f"-{i}"
            candidate = f"{base[: 64 - len(suffix)].rstrip('-')}{suffix}"
            i += 1
        return candidate

    def create_story(self, name: str, premise: str = "") -> StoryCard:
        """Tạo project truyện mới từ tên + tiền đề (slug hoá, chống trùng)."""
        clean_name = name.strip() if isinstance(name, str) else ""
        if not clean_name:
            raise ValidationError("Tên truyện không được để trống.")
        clean_premise = premise.strip() if isinstance(premise, str) else ""
        base = slugify(clean_name)[:64].strip("-") or "truyen"
        slug = self._unique_slug(base)
        project_root = self.root / slug
        init_project(project_root)
        cfg = load_config(project_root)
        story = Story(cfg.story_dir)

        premise_path = story.root / "bible" / "premise.md"
        doc = read_doc(premise_path)
        doc.meta["name"] = clean_name
        if clean_premise:
            doc.meta["description"] = clean_premise[:120]
            doc.body = f"# {clean_name}\n\n{clean_premise}\n"
        write_doc(premise_path, doc)

        rebuild_index(story, cfg)
        return _build_card(slug, project_root, cfg, [])

    def story_root(self, slug: str) -> Path:
        """Đường dẫn thư mục truyện đã kiểm tra slug và tồn tại."""
        validate_slug(slug, what="slug truyện")
        path = safe_story_path(self.root, slug)
        if not path.is_dir() or not (path / "config.toml").is_file():
            raise NotFoundError(f"Không tìm thấy truyện '{slug}'.")
        return path

    def open_story(self, slug: str) -> tuple[Story, Config]:
        """Mở truyện: trả (Story, Config) sau khi kiểm tra slug/tồn tại."""
        path = self.story_root(slug)
        cfg = load_config(path)
        return Story(cfg.story_dir), cfg

    def overview(self, slug: str) -> StoryOverview:
        """Tổng quan truyện: đếm thực thể/sự kiện/ghi chú, chương, pending."""
        story, cfg = self.open_story(slug)
        name, premise, read_warning = _premise_meta(story.root)
        warnings = [read_warning] if read_warning else []
        return StoryOverview(
            slug=slug,
            name=name or slug,
            premise=premise,
            latest_chapter=story.latest_official_chapter(),
            latest_draft_chapter=story.latest_draft_chapter(),
            character_count=_count_md(story.root / "bible" / "characters"),
            event_count=_count_md(story.root / "events"),
            note_count=_count_md(story.root / "notes"),
            pending=_pending_keys(cfg.cache_dir),
            warnings=warnings,
        )

    def rename_story(self, slug: str, name: str) -> StoryCard:
        """Đổi tên hiển thị (meta.name của premise.md), không đổi thư mục."""
        story, cfg = self.open_story(slug)
        clean_name = name.strip() if isinstance(name, str) else ""
        if not clean_name:
            raise ValidationError("Tên truyện không được để trống.")
        premise_path = story.root / "bible" / "premise.md"
        if not premise_path.is_file():
            raise NotFoundError(f"Không tìm thấy bible/premise.md của truyện '{slug}'.")
        doc = read_doc(premise_path)
        doc.meta["name"] = clean_name
        _backup_file(cfg.cache_dir, premise_path)
        write_doc(premise_path, doc)
        rebuild_index(story, cfg)
        return _build_card(slug, cfg.root, cfg, [])

    def delete_story(self, slug: str) -> Path:
        """Chuyển truyện vào <root>/.trash/<slug>-<stamp>/ (unique) và trả đích."""
        project_root = self.story_root(slug)
        trash_root = self.root / ".trash"
        trash_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = f"{slug}-{stamp}"
        dest = trash_root / base
        i = 2
        while dest.exists():
            dest = trash_root / f"{base}-{i}"
            i += 1
        shutil.move(str(project_root), str(dest))
        return dest
