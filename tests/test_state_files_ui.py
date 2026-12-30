from novelharness.state_files import (
    STATE_FIELDS,
    CharacterState,
    ThreadItem,
    ensure_character_state,
    parse_character_states,
    patch_thread,
    remove_character_state,
    rename_character_state,
    stale_thread_warnings,
    thread_issues,
    upsert_character_state,
)


def _char_section(name: str, marker: int | None = None, **fields: str) -> str:
    lines = [f"### {name}"]
    for field_name in STATE_FIELDS:
        lines.append(f"- {field_name}: {fields.get(field_name, '—')}")
    if marker is not None:
        lines.append(f"- Cập nhật đến chương: {marker}")
    return "\n".join(lines)


BASE_STATES = (
    "# Trạng thái nhân vật\n\n"
    + _char_section(
        "Lâm Thanh",
        3,
        **{
            "Vị trí": "Bến Cảng",
            "Tình trạng": "tỉnh",
            "Đang giữ": "bút",
            "Quan hệ": "—",
            "Mục tiêu": "tìm thư",
            "Thông tin đã biết": "—",
        },
    )
    + "\n\n"
    + _char_section(
        "Người Khác",
        **{"Vị trí": "Hà Nội"},
    )
    + "\n"
)

THREADS = (
    "# Mối dây\n\n"
    "- [ ] T1 | Ai gửi thư | mở ở chương 1\n"
    "- [ ] T2 | Hạn chót | mở ở chương 2 | hạn chương 5\n"
    "- [x] T3 | Đã đóng | mở ở chương 1 | đóng ở chương 2\n"
    "- [ ] T4 | Gia hạn | mở ở chương 1 | hạn chương 3\n"
)


def test_parse_character_states_order_fields_and_markers():
    text = (
        BASE_STATES
        + "\n### Thiếu Marker\n- Vị trí: Huế\n- Sở thích: đọc sách\n"
    )
    parsed = parse_character_states(text)
    assert list(parsed) == ["Lâm Thanh", "Người Khác", "Thiếu Marker"]
    assert parsed["Lâm Thanh"] == CharacterState(
        "Lâm Thanh",
        {
            "Vị trí": "Bến Cảng",
            "Tình trạng": "tỉnh",
            "Đang giữ": "bút",
            "Quan hệ": "—",
            "Mục tiêu": "tìm thư",
            "Thông tin đã biết": "—",
        },
        3,
    )
    assert parsed["Người Khác"].fields["Vị trí"] == "Hà Nội"
    assert all(
        parsed["Người Khác"].fields[f] == "—"
        for f in STATE_FIELDS
        if f != "Vị trí"
    )
    assert parsed["Người Khác"].updated_chapter == 0
    assert parsed["Thiếu Marker"].fields["Vị trí"] == "Huế"
    assert parsed["Thiếu Marker"].fields["Mục tiêu"] == "—"
    assert "Sở thích" not in parsed["Thiếu Marker"].fields
    assert parsed["Thiếu Marker"].updated_chapter == 0
    assert parse_character_states("# Trạng thái nhân vật\n\n") == {}


def test_ensure_character_state_creates_and_is_idempotent():
    base = "# Trạng thái nhân vật\n\n"
    out = ensure_character_state(base, "Lâm Thanh", chapter=4)
    assert out.startswith(base)
    assert "### Lâm Thanh" in out
    for field_name in STATE_FIELDS:
        assert f"- {field_name}: —" in out
    assert "- Cập nhật đến chương: 4" in out
    assert ensure_character_state(out, "Lâm Thanh", chapter=9) == out
    assert ensure_character_state(BASE_STATES, "Lâm Thanh", chapter=9) == BASE_STATES

    added = ensure_character_state(BASE_STATES, "Người Mới", chapter=6)
    assert "- Cập nhật đến chương: 6" in added
    assert list(parse_character_states(added)) == ["Lâm Thanh", "Người Khác", "Người Mới"]
    assert ensure_character_state(added, "Người Mới", chapter=7) == added


def test_upsert_character_state_partial_update_and_marker_never_decreases():
    out = upsert_character_state(
        BASE_STATES,
        "Lâm Thanh",
        {"Vị trí": "Phòng trọ", "Mục tiêu": "Trốn", "Sở thích": "x"},
        chapter=2,
    )
    parsed = parse_character_states(out)
    assert parsed["Lâm Thanh"].fields["Vị trí"] == "Phòng trọ"
    assert parsed["Lâm Thanh"].fields["Mục tiêu"] == "Trốn"
    assert parsed["Lâm Thanh"].fields["Tình trạng"] == "tỉnh"
    assert parsed["Lâm Thanh"].updated_chapter == 3
    assert "Sở thích" not in out
    assert parsed["Người Khác"] == parse_character_states(BASE_STATES)["Người Khác"]

    out2 = upsert_character_state(
        out,
        "Lâm Thanh",
        {"Tình trạng": "bị thương", "Vị trí": "bệnh xá"},
        chapter=7,
    )
    parsed2 = parse_character_states(out2)
    assert parsed2["Lâm Thanh"].fields["Tình trạng"] == "bị thương"
    assert parsed2["Lâm Thanh"].fields["Vị trí"] == "bệnh xá"
    assert parsed2["Lâm Thanh"].fields["Mục tiêu"] == "Trốn"
    assert parsed2["Lâm Thanh"].updated_chapter == 7
    assert out2.count("- Cập nhật đến chương: 7") == 1

    created = upsert_character_state(
        BASE_STATES,
        "Người Mới",
        {"Vị trí": "Cảng", "Sở thích": "y"},
        chapter=5,
    )
    parsed3 = parse_character_states(created)
    assert list(parsed3)[-1] == "Người Mới"
    assert parsed3["Người Mới"] == CharacterState(
        "Người Mới",
        {f: ("Cảng" if f == "Vị trí" else "—") for f in STATE_FIELDS},
        5,
    )
    assert "Sở thích" not in created

    # Missing field line in an existing section is inserted when updated.
    sparse = "# Trạng thái nhân vật\n\n### A\n- Vị trí: X\n- Cập nhật đến chương: 1\n"
    filled = upsert_character_state(sparse, "A", {"Mục tiêu": "Đi"}, chapter=2)
    parsed4 = parse_character_states(filled)
    assert parsed4["A"].fields["Vị trí"] == "X"
    assert parsed4["A"].fields["Mục tiêu"] == "Đi"
    assert parsed4["A"].updated_chapter == 2
    assert filled.index("- Mục tiêu: Đi") < filled.index("- Cập nhật đến chương: 2")


def test_rename_character_state():
    out, ok = rename_character_state(BASE_STATES, "Lâm Thanh", "Lâm Thanh Mới")
    assert ok is True
    assert "### Lâm Thanh Mới" in out and "### Lâm Thanh\n" not in out
    parsed = parse_character_states(out)
    assert list(parsed) == ["Lâm Thanh Mới", "Người Khác"]
    assert parsed["Lâm Thanh Mới"].fields["Vị trí"] == "Bến Cảng"
    assert parsed["Lâm Thanh Mới"].updated_chapter == 3
    assert parsed["Người Khác"] == parse_character_states(BASE_STATES)["Người Khác"]

    assert rename_character_state(BASE_STATES, "Không Có", "X") == (BASE_STATES, False)
    assert rename_character_state(BASE_STATES, "Lâm Thanh", "Người Khác") == (
        BASE_STATES,
        False,
    )
    assert rename_character_state(BASE_STATES, "Người Khác", "Người Khác") == (
        BASE_STATES,
        False,
    )


def test_remove_character_state_preserves_other_sections():
    out, ok = remove_character_state(BASE_STATES, "Lâm Thanh")
    assert ok is True
    assert "### Lâm Thanh" not in out
    assert "\n\n\n" not in out
    assert out == "# Trạng thái nhân vật\n\n" + _char_section(
        "Người Khác", **{"Vị trí": "Hà Nội"}
    ) + "\n"

    out_last, ok_last = remove_character_state(BASE_STATES, "Người Khác")
    assert ok_last is True
    assert out_last == "# Trạng thái nhân vật\n\n" + _char_section(
        "Lâm Thanh",
        3,
        **{
            "Vị trí": "Bến Cảng",
            "Tình trạng": "tỉnh",
            "Đang giữ": "bút",
            "Quan hệ": "—",
            "Mục tiêu": "tìm thư",
            "Thông tin đã biết": "—",
        },
    ) + "\n"

    spaced = BASE_STATES.replace("\n\n### Người Khác", "\n\n\n### Người Khác")
    out_spaced, ok_spaced = remove_character_state(spaced, "Lâm Thanh")
    assert ok_spaced is True
    assert "### Lâm Thanh" not in out_spaced and "\n\n\n" not in out_spaced
    assert "### Người Khác" in out_spaced

    missing, ok_missing = remove_character_state(BASE_STATES, "Không Có")
    assert missing == BASE_STATES and ok_missing is False


def test_patch_thread_close_open_and_deadline():
    out, warns = patch_thread(THREADS, "T1", current_chapter=4, closed=True)
    assert warns == []
    assert "- [x] T1 | Ai gửi thư | mở ở chương 1 | đóng ở chương 4" in out
    assert "- [ ] T2 | Hạn chót | mở ở chương 2 | hạn chương 5" in out

    unchanged, warns = patch_thread(THREADS, "T1", current_chapter=8, closed=False)
    assert warns == [] and unchanged == THREADS

    already_closed, warns = patch_thread(THREADS, "T3", current_chapter=9, closed=True)
    assert warns == [] and already_closed == THREADS

    reopened, warns = patch_thread(THREADS, "T3", current_chapter=9, closed=False)
    assert warns == []
    assert "- [ ] T3 | Đã đóng | mở ở chương 1\n" in reopened
    assert "đóng ở chương 2" not in reopened

    no_change, warns = patch_thread(THREADS, "T1", current_chapter=4, closed=None)
    assert warns == [] and no_change == THREADS

    added_deadline, warns = patch_thread(
        THREADS, "T1", current_chapter=4, set_deadline=True, han_chuong=7
    )
    assert warns == []
    assert "- [ ] T1 | Ai gửi thư | mở ở chương 1 | hạn chương 7" in added_deadline

    replaced_deadline, warns = patch_thread(
        THREADS, "T2", current_chapter=4, set_deadline=True, han_chuong=9
    )
    assert warns == []
    assert "- [ ] T2 | Hạn chót | mở ở chương 2 | hạn chương 9" in replaced_deadline

    removed_deadline, warns = patch_thread(
        THREADS, "T4", current_chapter=4, set_deadline=True, han_chuong=None
    )
    assert warns == []
    assert "- [ ] T4 | Gia hạn | mở ở chương 1\n" in removed_deadline
    assert "hạn chương" not in removed_deadline.split("T4")[1]

    ignored_deadline, warns = patch_thread(
        THREADS, "T1", current_chapter=4, set_deadline=False, han_chuong=99
    )
    assert warns == [] and ignored_deadline == THREADS

    closed_with_deadline, warns = patch_thread(
        THREADS, "T2", current_chapter=6, closed=True
    )
    assert warns == []
    assert (
        "- [x] T2 | Hạn chót | mở ở chương 2 | đóng ở chương 6 | hạn chương 5"
        in closed_with_deadline
    )


def test_patch_thread_missing_warns_and_keeps_text():
    out, warns = patch_thread(THREADS, "T99", current_chapter=4, closed=True)
    assert out == THREADS
    assert len(warns) == 1
    assert "T99" in warns[0]
    assert "Không tìm thấy" in warns[0]


def test_stale_thread_warnings_and_thread_issues_match_old_output():
    text = (
        "# Mối dây\n\n"
        "- [ ] T1 | Ai gửi thư | mở ở chương 1 | hạn chương 2\n"
        "- [ ] T2 | Mối cũ | mở ở chương 1\n"
        "- [x] T3 | Đã đóng | mở ở chương 1 | đóng ở chương 2 | hạn chương 2\n"
        "- [ ] T4 | Mới | mở ở chương 4 | hạn chương 10\n"
    )
    expected = [
        "Mối dây T1 đã quá hạn chương 2 (hiện chương 5) — Ai gửi thư",
        "Mối dây T1 mở quá lâu: 4 chương kể từ chương 1 (ngưỡng 3) — Ai gửi thư",
        "Mối dây T2 mở quá lâu: 4 chương kể từ chương 1 (ngưỡng 3) — Mối cũ",
    ]
    assert stale_thread_warnings(text, current_chapter=5, threshold=3) == expected
    assert stale_thread_warnings(text, current_chapter=5, threshold=0) == []

    assert thread_issues(
        ThreadItem("T1", "Ai gửi thư", 1, None, 2), current_chapter=5, threshold=3
    ) == expected[:2]
    assert thread_issues(
        ThreadItem("T3", "Đã đóng", 1, 2, 2), current_chapter=5, threshold=3
    ) == []
    assert thread_issues(
        ThreadItem("T1", "Ai gửi thư", 1, None, 2), current_chapter=5, threshold=0
    ) == []
