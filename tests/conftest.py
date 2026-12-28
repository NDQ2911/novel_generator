import pytest
from novelharness.scaffold import init_project
from novelharness.config import load_config
from novelharness.frontmatter import Doc, write_doc

@pytest.fixture
def project(tmp_path):
    init_project(tmp_path)
    return tmp_path

@pytest.fixture
def cfg(project):
    return load_config(project)

def add_entity(project, kind, slug, name, aliases=(), description="", body="", **extra):
    folder = {"character": "characters", "location": "locations", "item": "items", "faction": "factions"}[kind]
    meta = {"type": kind, "name": name, "aliases": list(aliases), "status": "alive", "description": description, **extra}
    write_doc(project / "story" / "bible" / folder / f"{slug}.md", Doc(meta, body or f"# {name}\n"))

def add_chapter(project, n, title="Chương thử", body="Nội dung chương.", **extra):
    meta = {"chapter": n, "title": title, "pov": "Lâm Thanh", "words": len(body.split()), "status": "final", "finalized": "2026-12-28", **extra}
    write_doc(project / "story" / "chapters" / f"ch-{n:03d}.md", Doc(meta, body))
