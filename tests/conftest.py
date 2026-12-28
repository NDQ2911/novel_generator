import pytest
from novelharness.scaffold import init_project
from novelharness.config import load_config
from novelharness.frontmatter import Doc, write_doc
from novelharness.story import Story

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

def write_beat(project, n, title, pov, entities, body, *, target=2200, arc=1, status="planned"):
    meta = {"chapter": n, "arc": arc, "title": title, "pov": pov, "target_words": target,
            "entities": list(entities), "status": status}
    write_doc(project / "story/outline/chapters" / f"ch-{n:03d}.beats.md", Doc(meta, body))

def setup_basic_story(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", ["Thanh", "Lâm ca"], "nữ phóng viên",
               body="# Lâm Thanh\n\n## Ngoại hình\nCao gầy.\n")
    add_entity(project, "character", "tran-minh", "Trần Minh", ["Minh"], "bạn cũ",
               body="# Trần Minh\n\nTừng đi tù ở bến cảng.")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng", body="# Bến Cảng\n\nCầu tàu cũ.")
    add_entity(project, "item", "la-thu", "Lá thư", [], "thư niêm sáp", body="# Lá thư\n\nKhông có tem.")
    add_chapter(project, 1, "Mở đầu", "Trời mưa. Lâm Thanh đứng ở bến cảng.")
    write_doc(project / "story/state/character-states.md", Doc({}, (
        "# Trạng thái nhân vật\n\n### Lâm Thanh\n- Vị trí: Bến Cảng\n- Tình trạng: tỉnh\n"
        "- Đang giữ: bút\n- Quan hệ: —\n- Mục tiêu: tìm thư\n- Thông tin đã biết: —\n"
        "- Cập nhật đến chương: 1\n\n### Người Khác\n- Vị trí: Hà Nội\n")))
    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"],
               "1. Lâm Thanh về phòng trọ.\n2. Cô phát hiện lá thư trong ngăn kéo.")
    return Story(project / "story")
