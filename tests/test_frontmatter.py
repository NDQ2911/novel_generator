import pytest
from novelharness.frontmatter import Doc, parse_text, dump_text, read_doc, slugify, normalize_text
from novelharness.errors import FrontmatterError

def test_roundtrip_unicode():
    doc = Doc(meta={"name": "Lâm Thanh", "aliases": ["Thanh", "Lâm ca"]}, body="# Lâm Thanh\n\nNội dung.")
    assert parse_text(dump_text(doc)) == doc

def test_no_frontmatter_means_empty_meta():
    assert parse_text("# Thân\n") == Doc(meta={}, body="# Thân\n")

def test_malformed_or_non_dict_frontmatter_raises():
    with pytest.raises(FrontmatterError):
        parse_text("---\nname: [hỏng\n---\nthân")
    with pytest.raises(FrontmatterError):
        parse_text("---\n- a\n---\nthân")

def test_read_doc_handles_bom_crlf_and_names_file_on_error(tmp_path):
    p = tmp_path / "a.md"
    p.write_bytes("\ufeff---\r\nname: Lâm Thanh\r\n---\r\n# Lâm Thanh\r\n".encode("utf-8"))
    assert read_doc(p) == Doc(meta={"name": "Lâm Thanh"}, body="# Lâm Thanh\n")
    bad = tmp_path / "hong.md"
    bad.write_text("---\nname: [hỏng\n---\n", "utf-8")
    with pytest.raises(FrontmatterError, match="hong.md"):
        read_doc(bad)

def test_slugify_and_normalize():
    assert slugify("Lâm Thanh") == "lam-thanh"
    assert slugify("  Bến Cảng! ") == "ben-cang"
    assert normalize_text("Đặng  Thuỳ") == "dang thuy"
