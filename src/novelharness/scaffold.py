from __future__ import annotations

from pathlib import Path

from .default_prompts import DEFAULT_CONFIG_TOML, DEFAULT_PROMPTS, STORY_TEMPLATES
from .frontmatter import write_text_atomic


def _write_if_missing(path: Path, text: str, created: list[str], root: Path, label: str | None = None) -> None:
    if path.exists():
        return
    write_text_atomic(path, text)
    created.append(label if label is not None else path.relative_to(root).as_posix())


def init_project(root: Path) -> list[str]:
    root = Path(root)
    created: list[str] = []

    for rel in (
        "story/bible/characters",
        "story/bible/locations",
        "story/bible/items",
        "story/bible/factions",
        "story/outline/arcs",
        "story/outline/chapters",
        "story/chapters",
        "story/state",
        "prompts",
    ):
        (root / rel).mkdir(parents=True, exist_ok=True)

    _write_if_missing(root / "config.toml", DEFAULT_CONFIG_TOML, created, root, "config.toml")
    for name, text in DEFAULT_PROMPTS.items():
        rel = f"prompts/{name}.md"
        _write_if_missing(root / rel, text.rstrip("\n") + "\n", created, root, rel)
    for rel, text in STORY_TEMPLATES.items():
        _write_if_missing(root / "story" / rel, text, created, root, f"story/{rel}")

    return created
