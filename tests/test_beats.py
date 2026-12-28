import pytest
from conftest import setup_basic_story
from fakes import FakeLLM
from novelharness.beats import suggest_beats
from novelharness.frontmatter import read_doc
from novelharness.errors import HarnessError


def test_suggest_beats_writes_planned_file(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM(); fake.queue("writer", "1. Lâm Thanh nhận thư.\n2. Cô mở thư.\n3. Một tiếng gõ cửa.")
    path = suggest_beats(story, cfg, 3, client=fake)
    assert path == story.beats(3)
    doc = read_doc(path)
    assert doc.meta["chapter"] == 3 and doc.meta["status"] == "planned" and doc.meta["target_words"] == 2000
    assert doc.meta["title"] == "" and doc.meta["pov"] == ""
    assert doc.body.strip().startswith("1. Lâm Thanh nhận thư.") and "3. Một tiếng gõ cửa." in doc.body
    user = fake.calls[0]["messages"][1]["content"]
    for needle in ["<outline_arc>", "<tom_tat_truyen>", "<doan_truoc>", "chương 3"]:
        assert needle in user
    assert fake.calls[0]["role"] == "writer"


def test_suggest_beats_refuses_existing_beat_and_missing_arc(project, cfg):
    story = setup_basic_story(project)
    with pytest.raises(HarnessError):
        suggest_beats(story, cfg, 2, client=FakeLLM())          # beat ch.2 đã có
    (project / "story/outline/arcs/arc-01.md").unlink()
    with pytest.raises(HarnessError, match="arc"):
        suggest_beats(story, cfg, 3, client=FakeLLM())
