# Flutter UI + FastAPI Local Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bổ sung server FastAPI cục bộ và ứng dụng Flutter Windows desktop cho `novel` để quản lý nhiều truyện trong một thư viện, sửa thế giới/nhân vật/sự kiện/ghi chú/cốt truyện, viết–kiểm tra–viết lại–chốt chương, tìm kiếm và chat AI — dựa trên nguyên bộ dữ liệu Markdown trong `story/` và các module `novelharness` hiện có.

**Architecture:** Thêm các module lõi vào `src/novelharness/` (`filetx`, `library`, `events`, `notes`, `entities`, `chat`, `suggest`, `server/*`) và refactor `finalize.py`, `retrieval.py`, `state_files.py`, `beats.py`. Gói con `novelharness.server` là FastAPI bind `127.0.0.1`, xác thực header `X-Novel-Token`, SSE cho mọi endpoint gọi model, khoá ghi/AI theo từng truyện. Ứng dụng Flutter Windows trong `app/` dùng Riverpod, gọi HTTP/SSE qua `ApiClient`, đọc `runtime.json` app-local và tự spawn/kill tiến trình server con.

**Tech Stack:** Python ≥ 3.11, `httpx`, `PyYAML`, optional `fastapi>=0.115`, `uvicorn>=0.30`; Flutter 3.38.7 / Dart 3.10.7 (`C:\flutter\bin\flutter.bat`), package `flutter_riverpod`, `http`, `file_selector`, `path`; Markdown preview tự viết trong Dart (không thêm package render).

**Spec:** `docs/superpowers/specs/2026-12-30-flutter-ui-design.md`

## Global Constraints

- Markdown + YAML frontmatter trong `story/` là nguồn sự thật duy nhất; `.harness/` chỉ là cache xoá được.
- Core runtime chỉ `httpx` + `PyYAML`; server deps ở `[project.optional-dependencies] server = ["fastapi>=0.115", "uvicorn>=0.30"]`; test server dùng `pytest.importorskip("fastapi")`; 94 test cũ luôn xanh.
- Python ≥ 3.11, Windows, UTF-8; CLI tiếng Việt, mã định danh tiếng Anh.
- Trần 6 chat call/lệnh (kể cả server); token `ceil(len/3.3)`; ngân sách hiệu dụng `0.9 × context_tokens`; lookup ≤ 5 file; không DB/vector store làm nguồn sự thật.
- Mọi ghi file: `backup_file` vào `.harness/history/` + ghi nguyên tử; nhiều file dùng snapshot/rollback (`filetx.py`); giữ file cũ nếu parse sau khi ghi lỗi.
- Validate mọi `slug`, `story_id`, `event_id`, `note_id`, `chat_id`, `run_id` bằng regex an toàn; resolve path và kiểm tra `is_relative_to(story_root)`; từ chối `..` và đường dẫn tuyệt đối.
- Server chỉ bind `127.0.0.1`; mọi route trừ `GET /health` cần `X-Novel-Token`; tắt docs/OpenAPI/CORS; không trả hoặc log API key; `/runs` che key.
- SSE events dùng chung: `progress {message}`, `delta {text}`, `done <result>`, `error <error body>`. Đóng SSE giữa chừng → dừng model, không ghi file nào (nháp cũ giữ nguyên; chat bỏ tin nhắn dở), nhả khoá.
- Flutter: Windows desktop 1280×800, min 1024×640; không cần server thật khi `flutter test`; `flutter analyze` sạch; lỗi hiện SnackBar tiếng Việt và giữ nội dung form; stream xong chưa lưu hiện nhãn "chưa lưu".
- Commit sau từng task; push `origin main` sau mỗi khối (cuối task cuối khối).
- Chạy test backend từ `D:\personal_project`: `.venv\Scripts\python.exe -m pytest -q`. Flutter: `C:\flutter\bin\flutter.bat analyze` / `test` trong `app\`.

## Review Focus

- **Path/id traversal:** `..`, absolute, backslash, `%2e%2e`, chữ hoa, slug lạ ở story/entity/event/note/chat/run/pinned path — mọi hàm nhận id phải từ chối; test ở Task 1, 2, 3, 5, 10, 12.
- **File hỏng / frontmatter lỗi:** event/note/report/chat/entity hỏng không làm sập danh sách; sửa state tay mà parse lỗi phải giữ bản cũ — test ở Task 2, 3, 4, 5, 9, 12.
- **Huỷ SSE & khoá:** đóng stream giữa chừng dừng model, không ghi file, nhả khoá; hai tác vụ AI/ghi cùng truyện → 409; lỗi provider trả JSON lỗi không lộ key — test ở Task 14, 15, 16, 25.
- **Finalize từng phần & lệch dữ liệu:** từ chối 1 patch → nhận phần còn lại + ghi pending; file đổi giữa preview/commit → 409; lỗi giữa chừng rollback — test ở Task 7, 15, 27.
- **Rò rỉ scope tìm kiếm / chỉ mục tăng dần:** search canon không bao giờ trả note/chat/nháp/beats/state; sửa 1 file chỉ đổi chunk file đó và giữ vector file khác; đổi schema rebuild một lần — test ở Task 6, 10.
- **Khoá API trong lịch sử:** `/runs/{id}` không lộ giá trị key từ env hay chuỗi `sk-`/`AIza`/`Bearer` — test ở Task 16.
- **UI SSE & form:** huỷ stream giữ text đã stream với nhãn chưa lưu nhưng không lưu server; lỗi giữ form; debounce tìm kiếm huỷ kết quả cũ — test ở Task 25, 26, 29.

---

## Khối 1 — Server core (module dữ liệu + API core)

### Task 1: Errors, giao dịch file, Library

**Files:**
- Modify: `src/novelharness/errors.py`, `src/novelharness/story.py`, `pyproject.toml`
- Create: `src/novelharness/filetx.py`, `src/novelharness/library.py`
- Test: `tests/test_library.py`, `tests/test_filetx.py`

**Interfaces:**
- `errors.py`: `NotFoundError(HarnessError)`, `ConflictError(HarnessError)`, `ValidationError(HarnessError)`.
- `filetx.py`: `snapshot_files(paths: list[Path]) -> dict[Path, bytes | None]`, `restore_files(snapshot) -> None`, `write_file_safe(cache_dir: Path, path: Path, text: str) -> None` (backup nếu tồn tại → mkdir → `write_text_atomic`), `move_to_trash(cache_dir: Path, src: Path) -> Path` (chuyển vào `.harness/trash/<stamp>-<name>`).
- `story.py`: `Story.latest_official_chapter() -> int`, `Story.latest_draft_chapter() -> int` (0 nếu không có; quét `chapters/ch-NNN.md` / `ch-NNN.draft.md`).
- `library.py`: `SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")`; `validate_slug(value: str, *, what: str = "slug") -> str` (raise `ValidationError`); `safe_story_path(root: Path, rel: str) -> Path` (từ chối tuyệt đối, `..`, `is_relative_to` sai). Dataclass `StoryCard(slug, name, premise, latest_chapter, character_count, event_count, updated, warnings: list[str])`, `StoryOverview(slug, name, premise, latest_chapter, latest_draft_chapter, character_count, event_count, note_count, pending: list[str], warnings: list[str])`. `class Library`: `__init__(root: str | Path)` (tạo root nếu thiếu), `list_stories() -> list[StoryCard]`, `create_story(name: str, premise: str = "") -> StoryCard`, `open_story(slug: str) -> tuple[Story, Config]`, `story_root(slug: str) -> Path`, `overview(slug: str) -> StoryOverview`, `rename_story(slug: str, name: str) -> StoryCard`, `delete_story(slug: str) -> Path`.
- `pyproject.toml`: thêm `server = ["fastapi>=0.115", "uvicorn>=0.30"]` vào `[project.optional-dependencies]`.
- `library.py` chỉ dùng module chuẩn + `frontmatter`, `scaffold`, `config`, `story`, `index`, `errors`, `events`/`notes` chỉ khi có ở task sau — ở task này đếm character/event bằng quét file thô (characters `bible/characters/*.md`, events `events/*.md`) để tránh import vòng; Task 5/2 có thể thay bằng module khi cần nhưng giữ contract.

**Hành vi chính:**
- `list_stories`: chỉ subdir trực tiếp có `config.toml`, bỏ qua thư mục bắt đầu bằng `.`; config lỗi → card với `name=slug`, `warnings=["Không đọc được config.toml: ..."]`.
- `create_story`: tên rỗng → `ValidationError`; slug = `slugify(name)` (fallback `"truyen"`), thêm `-2`, `-3`... nếu trùng; `init_project(root)`; sửa `bible/premise.md`: `meta["name"] = name`, `meta["description"] = premise[:120]` nếu có, body = `# {name}\n\n{premise}` (nếu có) hoặc giữ template; `rebuild_index`; trả card.
- `overview`: pending đọc trực tiếp keys của `.harness/state-pending.json` nếu file tồn tại (lỗi parse bỏ qua, coi như rỗng); Task 7 có thể thay bằng `load_pending` nhưng giữ contract; `updated` = ISO mtime mới nhất dưới `story/` (bỏ `.harness`, `index.md`).
- `delete_story`: kiểm tra slug; chuyển vào `<root>/.trash/<slug>-<YYYYmmdd-HHMMSS>/` (unique hậu tố `-2`); trả path đích.
- `rename_story`: đặt `meta["name"]` trong `bible/premise.md` (giữ key khác; backup + write_doc), `rebuild_index`, trả card; không đổi thư mục.

**Steps:**
- [x] 1. Viết `tests/test_filetx.py` và `tests/test_library.py`: snapshot/restore khôi phục cả file mới lẫn file cũ; `write_file_safe` tạo bản backup trong `.harness/history/`; `move_to_trash`; tạo truyện (slug hoá tiếng Việt, trùng tên → `-2`, premise ghi vào `name` + body); list bỏ qua thư mục ẩn và báo warning cho config hỏng; `validate_slug` từ chối `../x`, `/abs`, `A`, `a b`, `""`; `safe_story_path` chặn thoát root; `story_root("../x")` → `ValidationError`; xoá truyện vào `.trash/` và không còn trong list; rename chỉ đổi `meta.name`.
- [x] 2. Chạy `.venv\Scripts\python.exe -m pytest -q tests/test_filetx.py tests/test_library.py`; kỳ vọng FAIL (ImportError).
- [x] 3. Cài đặt các interface trên (di chuyển `_snapshot_files`/`_restore_files` từ `finalize.py` sang `filetx.py` sau ở Task 7, chưa sửa `finalize.py` ở task này).
- [x] 4. Chạy lại 2 file test → PASS; chạy toàn bộ pytest → vẫn xanh.
- [x] 5. Commit: `git add src/novelharness/errors.py src/novelharness/filetx.py src/novelharness/library.py src/novelharness/story.py pyproject.toml tests/test_filetx.py tests/test_library.py && git commit -m "feat: add library and file transaction helpers"`.

### Task 2: Sự kiện có cấu trúc (`events.py`)

**Files:**
- Create: `src/novelharness/events.py`
- Test: `tests/test_events.py`

**Interfaces:**
- `IMPORTANCE_LEVELS = ("main", "supporting", "mentioned")`, `IMPORTANCE_LABELS = {"main": "Chính", "supporting": "Phụ", "mentioned": "Nhắc đến"}`, `_RANK = {"main": 3, "supporting": 2, "mentioned": 1}`.
- Dataclass `EventParticipant(name: str, importance: str = "mentioned")`; `StoryEvent(id, title, chapter: int | None, order: int, time_label: str, participants: list[EventParticipant], status: str, body: str)`.
- `normalize_participants(raw: object) -> tuple[list[EventParticipant], list[str]]`: bỏ item không phải dict/name rỗng; importance lạ → `"mentioned"` + warning tiếng Việt; trùng `name` (so sau strip, phân biệt hoa thường? so chính xác sau strip) giữ mức rank cao hơn.
- `parse_event(text: str, *, event_id: str) -> tuple[StoryEvent, list[str]]`: đọc `read_doc`-style từ chuỗi (`parse_text`); thiếu `title` → `ValidationError`; `chapter` int dương hoặc `None`; `order` int mặc định 0; `status` ngoài `canon|draft` → `"canon"` + warning; `id` trong file không khớp `event_id` → warning và dùng `event_id`.
- `render_event(event: StoryEvent) -> str` (frontmatter key đúng thứ tự spec: `id,title,chapter,order,time_label,participants,status`; dùng `dump_text(Doc(meta, body))`).
- `list_events(story: Story) -> tuple[list[StoryEvent], list[str]]`: đọc `story/events/*.md`; file tên `evt-<slug>.md`; file hỏng → warning + bỏ qua; sort `(chapter is None, chapter or 0, order, filename)`.
- `read_event(story, event_id) -> StoryEvent` (validate slug; `NotFoundError`).
- Chữ ký chốt cho CRUD (dùng thống nhất ở route): `create_event(story: Story, cache_dir: Path, payload: dict) -> tuple[StoryEvent, list[str]]`; `update_event(story: Story, cache_dir: Path, event_id: str, payload: dict) -> tuple[StoryEvent, list[str]]`; `delete_event(story: Story, cache_dir: Path, event_id: str) -> Path` (move vào `.harness/trash/`). `cache_dir` dùng cho backup/trash.
- `create_event`: payload keys `id?`, `title` (bắt buộc), `chapter?`, `order?`, `time_label?`, `participants?`, `status?` (mặc định `canon`), `body?`; id = `payload.id` (validate slug) hoặc slugify(title) unique `-2`; trùng id → `ConflictError`; ghi `evt-<id>.md` bằng `write_doc`.
- `update_event`: giữ id; key vắng giữ giá trị cũ; `write_file_safe(cache_dir, ...)`; trả event mới + warnings.
- `current_position(story: Story) -> dict`: `{"current_chapter": int, "draft_chapter": int | None, "note": str}` — `draft_chapter` chỉ khi `story.latest_draft_chapter() > current_chapter`; `note = "Có nháp chương D mới hơn chương chính thức N."` hoặc `""`.
- Route dùng đúng các chữ ký trên.

**Steps:**
- [x] 1. Viết `tests/test_events.py`: parse/render roundtrip giữ `participants`; title thiếu → `ValidationError`; importance lạ bị chuẩn hoá `mentioned` + warning nhưng không lỗi; trùng tên giữ mức cao hơn; sort theo chapter/order/tên file, sự kiện không chương xuống cuối; file frontmatter hỏng chỉ sinh warning, các file khác vẫn đọc; create sinh id slug unique, mặc định `status=canon`; update giữ field vắng mặt và tạo backup; delete chuyển file vào `.harness/trash/`; `read_event("../x")` → `ValidationError`; `current_position` chú thích nháp mới hơn.
- [x] 2. Chạy `pytest -q tests/test_events.py` → FAIL.
- [x] 3. Cài đặt `events.py`.
- [x] 4. Chạy test → PASS; chạy toàn bộ pytest → xanh.
- [x] 5. Commit: `git add src/novelharness/events.py tests/test_events.py && git commit -m "feat: add structured story events"`.

### Task 3: Ghi chú (`notes.py`)

**Files:**
- Create: `src/novelharness/notes.py`
- Test: `tests/test_notes.py`

**Interfaces:**
- Dataclass `Note(id, title, linked_characters: list[str], linked_chapters: list[int], linked_events: list[str], updated: str, body: str)`.
- `parse_note(text: str, *, note_id: str) -> tuple[Note, list[str]]`: title thiếu → `ValidationError`; `linked_chapters` ép int (bỏ item không ép được kèm warning); `updated` thiếu → hôm nay `date.today().isoformat()`.
- `render_note(note: Note) -> str`: frontmatter `title, linked_characters, linked_chapters, linked_events, updated`.
- `list_notes(story: Story, *, character: str | None = None, chapter: int | None = None, event: str | None = None) -> tuple[list[Note], list[str]]`: `story/notes/*.md`, file hỏng → warning + bỏ qua; lọc theo liên kết nếu tham số có; sort `(updated desc, id asc)`.
- `read_note(story, note_id) -> Note`; `create_note(story, cache_dir, payload: dict) -> Note` (title bắt buộc, id slugify từ title unique); `update_note(story, cache_dir, note_id, payload: dict) -> Note` (key vắng giữ cũ, `updated` = hôm nay); `delete_note(story, cache_dir, note_id) -> Path` (trash).
- Response JSON dùng `dataclasses.asdict` + `path: f"notes/{id}.md"` ghép ở server.

**Steps:**
- [x] 1. Viết `tests/test_notes.py`: roundtrip frontmatter/body; `linked_chapters` ép `"2"`→`2`, bỏ giá trị rác kèm warning; list lọc theo character/chapter/event; sort updated giảm dần; file YAML hỏng không sập list; create/update/delete (backup + trash); `read_note("../a")` → `ValidationError`.
- [x] 2. Chạy `pytest -q tests/test_notes.py` → FAIL.
- [x] 3. Cài đặt `notes.py`.
- [x] 4. Chạy test → PASS; toàn bộ pytest xanh.
- [x] 5. Commit: `git add src/novelharness/notes.py tests/test_notes.py && git commit -m "feat: add story notes CRUD"`.

### Task 4: Helper `state_files` cho state/thread UI

**Files:**
- Modify: `src/novelharness/state_files.py`
- Test: `tests/test_state_files_ui.py`

**Interfaces (thêm vào `state_files.py`, giữ nguyên hành vi cũ):**
- `@dataclass CharacterState(name: str, fields: dict[str, str], updated_chapter: int)`.
- `parse_character_states(text: str) -> dict[str, CharacterState]` (theo thứ tự file; field thiếu = `"—"`; marker thiếu = 0).
- `ensure_character_state(text: str, name: str, *, chapter: int) -> str`: nếu chưa có `### name` thì thêm section 6 trường `—` + `- Cập nhật đến chương: {chapter}`; đã có → giữ nguyên.
- `upsert_character_state(text: str, name: str, values: dict[str, str], *, chapter: int) -> str`: tạo section nếu thiếu; chỉ cập nhật field có trong `values` và thuộc `STATE_FIELDS`; marker = `max(marker cũ, chapter)`.
- `rename_character_state(text: str, old_name: str, new_name: str) -> tuple[str, bool]`: đổi heading `### old` → `### new`; thiếu old → `(text, False)`; new đã tồn tại → `(text, False)`.
- `remove_character_state(text: str, name: str) -> tuple[str, bool]`: bỏ cả section (gồm dòng trống thừa).
- `patch_thread(text: str, thread_id: str, *, current_chapter: int, closed: bool | None = None, set_deadline: bool = False, han_chuong: int | None = None) -> tuple[str, list[str]]`: `closed=None` không đổi; `closed=True` khi đang mở đặt `closed_chapter=current_chapter`, `closed=False` xoá closed; `set_deadline=True` thay/xoá `han_chuong`; thread không có → warning giữ text gốc.
- `thread_issues(item: ThreadItem, *, current_chapter: int, threshold: int) -> list[str]` trả đúng câu cảnh báo hiện tại; `stale_thread_warnings` gọi lại helper này (message không đổi để test cũ xanh).

**Steps:**
- [x] 1. Viết `tests/test_state_files_ui.py`: parse state nhiều nhân vật + marker; ensure tạo mới không nhân đôi khi gọi lại; upsert cập nhật một phần, marker không giảm (`chapter` nhỏ hơn marker cũ giữ marker cũ); rename đổi heading, rename sang tên đã có trả False; remove xoá đúng section, nhân vật khác nguyên vẹn; `patch_thread` đóng/mở/đổi hạn/xoá hạn; thread không tồn tại warning; `stale_thread_warnings` giữ nguyên output cũ.
- [x] 2. Chạy `pytest -q tests/test_state_files_ui.py tests/test_state_files.py` → FAIL (file mới).
- [x] 3. Cài đặt các helper.
- [x] 4. Chạy 2 file test → PASS.
- [x] 5. Commit: `git add src/novelharness/state_files.py tests/test_state_files_ui.py && git commit -m "feat: add character state and thread editing helpers"`.

### Task 5: Thực thể CRUD + vòng đời state nhân vật (`entities.py`)

**Files:**
- Create: `src/novelharness/entities.py`
- Test: `tests/test_entities.py`

**Interfaces:**
- `ENTITY_DIRS = {"character": "bible/characters", "location": "bible/locations", "item": "bible/items", "faction": "bible/factions"}`.
- `@dataclass EntityRecord(slug: str, type: str, name: str, meta: dict, body: str)`.
- `list_entities(story: Story, *, type: str | None = None) -> list[EntityRecord]`: quét 4 thư mục (hoặc 1), bỏ file `index.md`/hỏng (dùng `type` từ frontmatter nếu có, fallback theo thư mục); sort `(type, name.lower(), slug)`; type lạ → `ValidationError`.
- `get_entity(story, slug) -> EntityRecord` (tìm slug trong 4 thư mục; không có → `NotFoundError`).
- `create_entity(story, cfg, payload: dict) -> tuple[EntityRecord, list[str]]`: `type` bắt buộc ∈ 4 loại, `name` bắt buộc; nếu đã có entity cùng `type` với `name` trùng sau `strip()` (không phân biệt hoa thường) → `ConflictError` (route trả 409, đúng spec 9.2); slug = slugify(name), thêm `-2...` nếu trùng slug với entity khác tên; meta: `type, name, aliases` (list[str], nhận string đơn), `status` (mặc định `"draft"`), `description` (str); với `character` thêm optional `tinh_cach` (str, mặc định `""`), `dac_diem` (list[str]); body = payload `body` hoặc `# {name}\n`; ghi bằng `write_doc`. Nếu `character`: snapshot [entity file, state file]; ghi entity; `ensure_character_state(text, name, chapter=story.latest_official_chapter())`; ghi state qua `write_file_safe`; lỗi → restore; `rebuild_index`.
- `update_entity(story, cfg, slug, payload: dict) -> tuple[EntityRecord, list[str]]`: bắt đầu từ `doc.meta` hiện có (giữ key lạ); chỉ cập nhật key có trong payload (`name, aliases, status, description, tinh_cach, dac_diem, body`; `type` không đổi); name rỗng → `ValidationError`; đổi `name` thành tên trùng entity khác cùng type → `ConflictError` (không tính chính nó). Đổi `name` của `character`: snapshot state file; `rename_character_state(old, new)`; lỗi/không đổi được → giữ file cũ (rollback toàn bộ) trừ khi old chưa có section; ghi cả 2 an toàn; `rebuild_index`. Không đổi tên file slug.
- `delete_entity(story, cfg, slug) -> tuple[Path, list[str]]`: với character snapshot [entity, state]; `move_to_trash(cfg.cache_dir, entity_path)`; `remove_character_state` (nếu có) + `write_file_safe`; lỗi giữa chừng → rollback (file entity trở lại, state cũ) rồi raise; `warnings = entity_references(story, name)`; `rebuild_index`; trả `(trash_path, warnings)`. Loại khác chỉ move trash.
- `entity_references(story, name) -> list[str]`: các đường dẫn tương đối nơi tên xuất hiện: beats (`outline/chapters/*.beats.md`), events participants, notes `linked_characters`, state headings; mỗi file 1 mục.
- `character_state(story, name) -> CharacterState | None`; `character_events(story, name, aliases) -> list[dict]` (`{id, title, chapter, importance}` sắp theo thứ tự event); `character_notes(story, name) -> list[Note]` (dùng `notes.list_notes(character=name)`).
- Mọi thao tác ghi dùng `filetx.snapshot_files`/`restore_files`/`write_file_safe`; sau đổi/danh sách gọi `rebuild_index` (create/update/delete).

**Steps:**
- [x] 1. Viết `tests/test_entities.py` (dùng fixture `project`, `cfg` từ `tests/conftest.py`; xem conftest để dùng đúng tên fixture): tạo đủ 4 loại; tạo trùng `name` cùng type → `ConflictError` (cả lúc tạo lẫn đổi tên); tạo character tự thêm section state 6 trường `—` + marker chương chính thức mới nhất (0 khi chưa có chương, N khi đã có chương N); sửa giữ key lạ trong frontmatter; sửa `tinh_cach`/`dac_diem` ghi đúng; đổi tên character đổi heading state (backup state tồn tại); xoá character chuyển file vào `.harness/trash/`, xoá section state, trả warning khi event/note/beat còn tham chiếu; giả lập `write_text_atomic` raise khi ghi state lúc tạo/xoá → file entity/state khôi phục nguyên vẹn; slug traversal (`get_entity("../x")`, `list_entities(type="bad")`); entity hỏng bị bỏ qua không sập list; `status` hỏng giữ nguyên string? (không validate status).
- [x] 2. Chạy `pytest -q tests/test_entities.py` → FAIL.
- [x] 3. Cài đặt `entities.py`.
- [x] 4. Chạy test → PASS; toàn bộ pytest xanh (check `test_phase2.py` không bị ảnh hưởng).
- [x] 5. Commit: `git add src/novelharness/entities.py tests/test_entities.py && git commit -m "feat: add entity CRUD with character state lifecycle"`.

### Task 6: Chỉ mục tìm kiếm tăng dần + hai phạm vi

**Files:**
- Modify: `src/novelharness/retrieval.py`, `src/novelharness/cli.py`
- Test: `tests/test_search_incremental.py` (giữ `tests/test_retrieval.py` xanh nguyên)

**Interfaces:**
- `SCHEMA_VERSION = 2`; `@dataclass SearchFile(rel: str, kind: str, is_canon: bool, chunk_kind: str)`; `Chunk` thêm field cuối `kind: str = "doc"`, `is_canon: bool = True`.
- `iter_scope_files(story: Story, scope: str = "canon") -> list[SearchFile]`:
  - `scope="all"`: mọi `story/**/*.md` trừ `index.md`, `*.report.md`: `bible/**` → kind `"bible"`, is_canon True; `outline/arcs/*.md` → `"arc"` True; `outline/chapters/*.beats.md` → `"beats"` False; `chapters/ch-NNN.md` → `"chapter"` True, chunk_kind `"chapter"`; `chapters/ch-NNN.draft.md` → `"draft"` False, chunk_kind `"chapter"`; `events/*.md` → `"event"`, is_canon = (frontmatter `status == "canon"`); `notes/*.md` → `"note"` False; `state/*.md` → `"state"` False; `ai/chats/*.md` → `"chat"` False. File không parse được frontmatter → vẫn index body, is_canon False cho event.
  - `scope="canon"`: chỉ `bible/**/*.md` **trừ** `bible/timeline.md`, `outline/arcs/*.md`, `chapters/ch-NNN.md` (đúng file chính thức).
  - Sorted theo `rel`; scope khác → `ValidationError`.
- `is_pipeline_canon(rel: str, kind: str) -> bool`: kind ∈ {`bible`,`arc`,`chapter`} và `rel != "bible/timeline.md"`.
- `iter_indexable_files(story)` giữ nguyên chữ ký, trả `[(rel, chunk_kind), ...]` từ scope canon (tương thích ngược).
- Schema SQLite: `meta(key,value)`; `files(path PRIMARY KEY, mtime_ns, size, hash, kind, is_canon)`; `chunks(id PK, path, heading, text, tokens, kind, is_canon)`; `chunks_fts(id UNINDEXED, text)`; `vectors(id, model, vec, PRIMARY KEY(id, model))`. Mở DB mà `meta.schema_version != str(SCHEMA_VERSION)` → xoá toàn bộ bảng + tạo lại, set version một lần.
- `ensure(story) -> int`: index scope `"all"`; so `files` hiện có với file thực tế (mtime_ns, size, sha256 text): file xoá → xoá chunks/fts/vectors của path + row `files`; file mới/đổi → xoá chunks/fts/vectors của **đúng path đó** rồi chunk lại bằng `chunk_text(rel, read_doc(path).body, kind=chunk_kind)` + insert chunks/fts (kind, is_canon lưu trên chunks) + upsert `files`; file không đổi → giữ nguyên chunk + vector. Trả số file đã đổi/xoá.
- `rebuild(story) -> int`: xoá sạch bảng dữ liệu rồi `ensure`; trả **tổng số chunk** (để `assert idx.rebuild(story) >= 4` cũ vẫn đúng).
- `search(query, *, exclude=None, limit=10, embedder=None, embed_model="", scope="canon", canon_only=False) -> list[ChunkHit]`: giữ RRF/BM25/cosine; chỉ xét chunk `is_pipeline_canon` khi `scope="canon"`, mọi chunk khi `scope="all"` (nếu `canon_only` chỉ chunk có `is_canon=True`); `exclude` vẫn loại theo path; semantic chỉ cosine trên vector của chunk được phép (bỏ qua id không còn trong chunks).
- `result_item(hit: ChunkHit, *, query: str) -> dict`: `{"path","title","kind","snippet","score","is_canon"}` — title = `chunk.heading` nếu có, nếu không lấy dòng chữ đầu tiên của text (strip `#`), fallback `Path(path).stem`; snippet = ~240 ký tự quanh vị trí token đầu tiên của query (ellipsis `…`); score `round(score, 4)`.
- CLI `novel search` thêm cờ `--all`: mặc định giữ hành vi + output cũ (scope canon); `--all` → `scope="all"`.

**Steps:**
- [x] 1. Viết `tests/test_search_incremental.py`: (a) tạo entity + note + draft + event canon/draft + beats + state + chat + timeline; `ensure` rồi `search(..., scope="all")` tìm thấy thân note/draft/chat/event, `scope="canon"` không bao giờ trả các path đó và không trả timeline; `canon_only=True` loại note/draft/beats/state/chat/event draft nhưng giữ event canon + timeline; (b) sửa 1 entity: `ensure` trả 1; spy `chunk_text`/hash so sánh: id chunk + vector của file khác còn nguyên trong bảng `vectors`, chunk file sửa đổi; (c) xoá file → chunk bị xoá khỏi `chunks_fts`; (d) file không đổi → `ensure` trả 0; (e) tạo DB schema cũ (`meta.schema_version=1` rác) → mở index tự rebuild 1 lần; (f) `result_item` trả đủ 6 key, snippet chứa từ khoá, event canon `is_canon=True`; (g) CLI `search` mặc định không trả note, `--all` trả note (dùng `capsys`).
- [x] 2. Chạy `pytest -q tests/test_search_incremental.py tests/test_retrieval.py tests/test_context.py` → FAIL.
- [x] 3. Cài đặt `retrieval.py` + cờ `--all` trong `cli.py`.
- [x] 4. Chạy lại → PASS; toàn bộ pytest xanh.
- [x] 5. Commit: `git add src/novelharness/retrieval.py src/novelharness/cli.py tests/test_search_incremental.py && git commit -m "feat: incremental search index with canon and all scopes"`.

### Task 7: Refactor finalize thành preview/commit từng patch

**Files:**
- Modify: `src/novelharness/finalize.py`
- Test: `tests/test_finalize_preview.py` (giữ `tests/test_finalize.py`, `tests/test_review_fixes.py`, `tests/test_phase2.py` xanh)

**Interfaces:**
- Dùng `filetx.snapshot_files/restore_files`; giữ alias `_snapshot_files = snapshot_files`, `_restore_files = restore_files` trong `finalize.py` để test cũ (nếu import) không vỡ.
- Dataclass mới:
  - `PreviewPatch(patch_id: str, group: str, path: str, description: str, diff: str, evidence: list[str], warnings: list[str], new_text: str)`.
  - `FinalizePreview(chapter: int, summary: str, events: list[str], new_threads: list[str], close_threads: list[str], milestones: list[str], patches: list[PreviewPatch], warnings: list[str], fingerprint: str, state_only: bool = False, skip_state: bool = False)`.
  - `FinalizeResult` giữ nguyên field hiện có (`chapter, chapter_path, applied, rejected, warnings`).
- Gán `patch_id`: đếm theo group trong danh sách patches: `f"{patch.group}:{i}"` (i bắt đầu 0 cho từng group); nhiều `thuc_the_moi` tách id riêng `thuc_the_moi:0`, `thuc_the_moi:1`...
- `prepare_finalize(story, cfg, chapter, *, client=None, skip_state=False, state_only=False, today=None, cancel_check: Callable[[], None] | None = None) -> FinalizePreview`:
  - `skip_state and state_only` → `ValidationError`.
  - `state_only`: bắt buộc có chương chính thức (`ValidationError`); đọc `_load_pending_raw`; không có entry → preview `patches=[]`, `warnings=["Không có state-pending cho chương N."]`, vẫn lưu record; có snapshot proposal → dựng `_proposal_from_dict` + `build_patches`, lọc còn patch thuộc `paths` pending; không có snapshot và cần model mà `client is None` → `ValidationError("Cần client để tạo proposal state...")`; ghi snapshot pending `{paths: STATE_FILES, proposal: dict}` (cache) nếu vừa sinh mới.
  - Thường: bắt buộc có draft + beat (`ValidationError`); `skip_state=True` → `patches=[]`; ngược lại `client is None` → `ValidationError`; sinh summary + proposal + `build_patches` (tái dùng đúng code Phase A hiện tại, gồm `warns`).
  - Trước khi ghi preview gọi `cancel_check()` nếu có; lưu record vào `.harness/ui-preview.json` (atomic; dict key `str(chapter)` → `{fingerprint, state_only, skip_state, summary, events, new_threads, close_threads, milestones, proposal: dict | None, patches: [{patch_id, group, path, description, diff, evidence, warnings, new_text}], warnings}`) rồi trả `FinalizePreview`.
- `_preview_fingerprint(story, chapter, patch_paths) -> str`: sha256 trên danh sách `(rel, sha256(bytes))` sắp xếp của: `STATE_FILES` + `chapters/ch-NNN.draft.md` + `chapters/ch-NNN.md` + `outline/chapters/ch-NNN.beats.md` + `patch_paths` + `notes?` không; file không tồn tại dùng marker `<missing>`. Chỉ dùng để so sánh trước/sau preview.
- `commit_finalize(story, cfg, chapter, *, accept_patch_ids: list[str] | None = None, preview: FinalizePreview | None = None, search=None, today=None) -> FinalizeResult`:
  - Nếu `preview is None`: đọc record `.harness/ui-preview.json`; thiếu → `ConflictError("Chưa có bản xem trước cho chương N. Hãy xem trước lại.")`; dựng lại `FinalizePreview` từ record (diff để trống hoặc render lại từ old/new — record không cần old_text; commit chỉ cần new_text). So `fingerprint` hiện tại (tính lại trên cùng tập path) với `preview.fingerprint`; khác → `ConflictError("Dữ liệu đã thay đổi từ lúc xem trước. Hãy xem trước lại.")`.
  - Chọn patch: `accept_patch_ids` `None`/rỗng → tất cả; mỗi phần tử khớp `patch_id` chọn patch đó, khớp `group` chọn mọi patch của group; id lạ → `ValidationError`; dedupe giữ thứ tự.
  - `applied = [path đã chọn]`, `rejected = [path các patch bị từ chối]`.
  - Logic pending giữ như cũ: `skip_state=True` → entry `{"paths": STATE_FILES, "proposal": None}`; có rejected → `{"paths": rejected, "proposal": _proposal_to_dict(proposal)}` (nếu state_only/đã có proposal; nếu skip_state thì proposal None); ngược lại pop entry.
  - `state_only=False`: backup + ghi chương chính thức từ draft (meta `chapter,title,pov,words,status=final,finalized=today,sources`), cập nhật beat meta `status=final` (giữ key khác), ghi các patch đã nhận bằng `write_file_safe`/`_write_patch`; sau cùng `rebuild_index`, `search.rebuild` nếu có, unlink draft null-safe.
  - `state_only=True`: chỉ ghi patch nhận + cập nhật pending; không đổi chương/beat/draft.
  - Snapshot trước khi ghi gồm: chương chính thức, beat, draft, file pending, `index.md`, `.harness/index.json`, các patch path, `.harness/ui-preview.json`; rollback toàn bộ nếu exception; thành công xoá record chapter trong `ui-preview.json`.
  - Trả `FinalizeResult(chapter, chapter_path, applied, rejected, warns)` với `warns = preview.warnings` (cộng warning pending nếu cần như hành vi cũ).
- `finalize_chapter(story, cfg, chapter, *, client=None, yes=False, skip_state=False, state_only=False, confirm=None, out=print, today=None, search=None) -> FinalizeResult`: gọi `prepare_finalize(..., client=client, skip_state=skip_state, state_only=state_only, today=today)`; nếu `state_only=False` in/confirm từng patch bằng `render_patch_diff(FilePatch(...))` đúng format cũ (`confirm(patch)` nếu không `yes`), sinh `accepted_ids` gồm patch_id được đồng ý; `yes=True` → `accept_patch_ids=None`; gọi `commit_finalize(..., accept_patch_ids=accepted_ids, preview=preview, search=search, today=today)`; trả kết quả. Với preview không có patch (state-only rỗng) in warning như cũ.

**Steps:**
- [x] 1. Viết `tests/test_finalize_preview.py`: preview trả patch_id duy nhất dạng `group:i` (đề xuất có 2 `thuc_the_moi` → 2 id khác nhau), diff/evidence/warnings có mặt, chưa ghi file chương/state nào; commit với `accept_patch_ids=[một số id]` chỉ ghi các patch đó, patch còn lại vào pending (đọc `load_pending`), chương chính thức + beat status final + draft bị xoá; commit với tên group nhận cả group; list rỗng/None nhận tất cả; id lạ → `ValidationError`; sửa draft (hoặc state file) sau preview → commit `ConflictError`; preview không tồn tại → commit `ConflictError`; `state_only` với pending có sẵn → preview + commit chỉ áp state, không đổi chương/draft; `state_only` không pending → warning result; skip_state tạo pending toàn bộ STATE_FILES; giả lập `write_file_safe` raise giữa commit → snapshot rollback (chương, beat, draft, state, pending, ui-preview như trước); preview bị huỷ qua `cancel_check` raise → không tạo `ui-preview.json`.
- [x] 2. Chạy `pytest -q tests/test_finalize_preview.py tests/test_finalize.py` → FAIL.
- [x] 3. Refactor `finalize.py` (di chuyển code Phase A/B hiện có vào prepare/commit, giữ format thông báo CLI cũ).
- [x] 4. Chạy các file test finalize + toàn bộ pytest → PASS (94 cũ vẫn xanh).
- [x] 5. Commit: `git add src/novelharness/finalize.py tests/test_finalize_preview.py && git commit -m "refactor: split finalize into prepare and per-patch commit"`.

### Task 8: Nền server FastAPI, xác thực, runtime file, CLI `serve`

**Files:**
- Create: `src/novelharness/server/__init__.py`, `src/novelharness/server/runtime.py`, `src/novelharness/server/deps.py`, `src/novelharness/server/app.py`, `src/novelharness/server/routes_core.py`
- Modify: `src/novelharness/__init__.py` (thêm `__version__ = "0.1.0"`), `src/novelharness/cli.py` (subcommand `serve`)
- Test: `tests/test_server_core.py`, `tests/conftest_server.py`

**Interfaces:**
- `runtime.py`: `app_home() -> Path` = env `NOVEL_HARNESS_HOME` nếu có, ngược lại `%LOCALAPPDATA%\NovelHarness` (fallback `Path.home() / ".novelharness"`), mkdir; `runtime_path(home: Path | None = None) -> Path` = `home/runtime.json`; `write_runtime(*, port: int, token: str, library: Path, home: Path | None = None) -> Path` ghi atomic `{"port", "token", "library", "version", "started_at"}`; `read_runtime(home: Path | None = None) -> dict | None`.
- `deps.py`:
  - `@dataclass ServerState`: `library: Library`, `token: str`, `home: Path`, `client_factory: Callable[[Config, str], object] | None`, `ollama_probe: Callable[[str], str] | None`, `locks: LockManager`, `search_cache: SearchCache`.
  - `LockManager`: `lock_for(slug) -> threading.Lock`; `@contextmanager hold(slug)` blocking acquire/release; `try_acquire(slug) -> bool` / `release(slug)` cho SSE (luồng khác gọi).
  - `SearchCache`: giữ tối đa 4 `SearchIndex` theo slug kiểu LRU (`OrderedDict`); `get(slug, cfg) -> SearchIndex` mở `cfg.cache_dir / "search.sqlite"`, evict + close cái cũ; `close_all()`.
  - `error_body(code: str, message: str, detail=None) -> dict` = `{"error": {"code", "message", "detail"}}`; `http_error(exc: HarnessError) -> tuple[int, dict]`: `NotFoundError`→404 `khong_tim_thay`, `ConflictError`→409 `xung_dot`, `ValidationError`→422 `du_lieu_khong_hop_le`, `ProviderError`→502 `provider_loi`, còn lại 400 `loi_harness`; exception khác → 500 `loi_noi_bo` message `"Lỗi nội bộ server. Xem log server để biết chi tiết."` (không lộ exception/key).
- `app.py`: `create_app(*, library: Path | str, token: str, home: Path | None = None, client_factory=None, ollama_probe=None) -> FastAPI`; `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)`; `app.state.services = ServerState(...)`.
  - Middleware/HTTP: mọi request trừ `GET /health` phải có header `X-Novel-Token` khớp `secrets.compare_digest`; thiếu/sai → 401 `{"error":{"code":"khong_duoc_phep","message":"Thiếu hoặc sai token.","detail":null}}`.
  - Exception handlers: `HarnessError`; `RequestValidationError` → 422 code `yeu_cau_khong_hop_le`; `StarletteHTTPException` → giữ status với body lỗi (404 `khong_tim_thay`, 405...); `Exception` → log traceback vào `home/logs/server.log` rồi 500 generic.
  - `GET /health` → `{"status": "ok", "version": __version__}` (không cần token).
  - `GET /api/settings` → `{"library": str(library.root), "version": __version__}`.
  - Router `routes_core.py`:
    - `GET /api/library` → `{"stories": [StoryCard asdict...]}`.
    - `POST /api/library/stories` body `{name: str, premise: str = ""}` → 201 `StoryCard`; `ValidationError` 422.
    - `GET /api/stories/{story_id}` → `StoryOverview` dict + `name` (`premise.meta.name` hoặc slug) + `directory` (str `story.root`); slug sai/không tồn tại → 404/422 qua `open_story`.
    - `PATCH /api/stories/{story_id}` body `{name: str}` → `StoryCard`.
    - `DELETE /api/stories/{story_id}?confirm=<slug>`: query `confirm` thiếu/khác slug → `ValidationError`; ok → `{"slug", "trashed_to"}`.
    - `GET /api/stories/{story_id}/world/{key}` (`key ∈ premise|world|style|rules`, khác → 404): đọc `bible/<key>.md` (file thiếu coi như `Doc({}, "")`), trả `{"key","path","meta","body","raw"}` (`raw = dump_text(doc)`).
    - `PUT /api/stories/{story_id}/world/{key}` body `{body?: str, meta?: dict}`: meta mới = `{**meta cũ, **meta gửi}` (giữ key lạ); body mới nếu có; `write_file_safe(cfg.cache_dir, path, dump_text(Doc(meta, body)))`; `rebuild_index`; trả như GET.
- `cli.py`: thêm `serve` parser (`--port` int default 8765, `--library` default `Path.home() / "Documents" / "NovelHarness"` — cùng thư viện mặc định với Flutter Task 18, `--token` default None, `--home` default None); `_cmd_serve` import uvicorn lazy, thiếu → in `"Thiếu fastapi/uvicorn. Cài bằng: pip install -e \".[server]\""` trả 1; token = args.token hoặc `secrets.token_urlsafe(32)`; tạo library dir, `write_runtime(...)`, in `Server chạy tại http://127.0.0.1:<port> — token: <token>` + runtime path, `uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")` (app = `create_app(library=..., token=..., home=...)`). `python -m novelharness serve ...` chạy qua `__main__.py` sẵn có.

**Steps:**
- [x] 1. Viết `tests/conftest_server.py` (module bị skip nếu thiếu fastapi bằng `pytest.importorskip("fastapi")`; fixture `server_env(tmp_path)` tạo project truyện thật + `Library`, `token="test-token"`, `create_app(... client_factory=...)`, `TestClient`, headers `{"X-Novel-Token": "test-token"}`) và `tests/test_server_core.py`: `/health` không token 200; `/api/library` thiếu/sai token 401 đúng shape; `/docs` và `/openapi.json` 404; route lạ trả JSON lỗi; `GET/POST/PATCH/DELETE` library/story (tạo truyện → thư mục + `config.toml` + `story/`; list thấy; rename đổi `bible/premise.md` name; delete thiếu/sai confirm 422, đúng confirm 200 → `.trash/`); `story_id="../x"` → 422; world GET mặc định + PUT body/meta giữ key lạ + `banned_words` được ghi; `GET /api/settings`; runtime file ghi/đọc đúng JSON, env `NOVEL_HARNESS_HOME` được tôn trọng.
- [x] 2. Cài `fastapi`/`uvicorn` vào `.venv` (`pip install -e ".[dev,server]"`), chạy `pytest -q tests/test_server_core.py` → FAIL.
- [x] 3. Cài đặt các module server + CLI `serve`.
- [x] 4. Chạy test server core → PASS; pytest toàn bộ (khi thiếu fastapi vẫn chạy phần core, không import lỗi).
- [x] 5. Commit: `git add src/novelharness/__init__.py src/novelharness/server src/novelharness/cli.py tests/conftest_server.py tests/test_server_core.py && git commit -m "feat(server): add local FastAPI app foundation and serve command"`.

### Task 9: Route core dữ liệu (entities, states, threads, events, notes)

**Files:**
- Create: `src/novelharness/server/routes_data.py`
- Modify: `src/novelharness/server/app.py` (include router)
- Test: `tests/test_server_data.py`

**Interfaces (JSON, mọi route dưới `/api/stories/{story_id}`; dùng `LockManager.hold(slug)` cho ghi):**
- Entities:
  - `GET /entities?type=` → `{"entities": [{"slug","type","name","meta","body","state": CharacterState dict | null, "warnings": []}], "warnings": [...]}` (type sai → 422; lỗi từng file → warnings).
  - `POST /entities` body `{type, name, aliases?, status?, description?, tinh_cach?, dac_diem?, body?}` → 201 `{"entity": {...}, "warnings": [...]}`.
  - `GET /entities/{slug}` → `{"slug","type","name","meta","body","state": {"name","fields","updated_chapter"} | null, "events": [{"id","title","chapter","importance"}], "notes": [Note dict]}`.
  - `PUT /entities/{slug}` body như POST (mọi field optional trừ không rỗng name nếu gửi) → `{"entity": {...}, "warnings": [...]}`.
  - `DELETE /entities/{slug}` → `{"slug", "trashed_to", "warnings": [...]}`.
- States:
  - `GET /states` → `{"states": [{"name","fields": {6 field: value}, "updated_chapter"}], "warnings": []}` (thứ tự file; file thiếu → states rỗng).
  - `PUT /states/{name}` body `{"values": {<field>: str}}` (field lạ → 422; giá trị không phải str → 422; thiếu key → giữ value cũ/`—`): `chapter = story.latest_official_chapter()`; `upsert_character_state`; `write_file_safe`; parse lại bằng `parse_character_states` — nếu không thấy `name` sau ghi → restore snapshot + `ValidationError`; trả state entry.
  - `GET /state-docs` → `{"summary": raw state/summary.md, "changelog": raw state/changelog.md}` (file thiếu → `""`; dùng cho màn Mối dây & trạng thái).
- Threads:
  - `GET /threads` → `{"current_chapter": N, "threads": [{"thread_id","text","opened_chapter","closed_chapter","han_chuong","warnings": thread_issues(...)}], "warnings": stale_thread_warnings(...)}` (file thiếu → threads rỗng).
  - `PATCH /threads/{tid}` body `{"closed"?: bool, "han_chuong"?: int|null}`: `closed`/`han_chuong` vắng thì giữ; `patch_thread(..., current_chapter=N, closed=body.get("closed"), set_deadline=("han_chuong" in body), han_chuong=body.get("han_chuong"))`; `han_chuong` phải int ≥ 0 hoặc None; `write_file_safe`; parse lại `parse_threads` thấy tid → nếu không restore + `ValidationError`; trả `{"thread": {...}, "warnings": [...]}` (warning nếu tid không tồn tại).
- Events:
  - `GET /events` → `{"events": [event dict + "path"], "position": {"current_chapter","draft_chapter","note"}, "warnings": [...]}`.
  - `POST /events` body như Task 2 → 201 `{"event": {...}, "warnings": [...]}`.
  - `GET /events/{event_id}` → event + `"notes": [Note liên quan linked_events chứa id]`, `"unresolved_participants": [name]` (tên không khớp name/alias character nào).
  - `PUT /events/{event_id}` body như POST → `{"event", "warnings"}`.
  - `DELETE /events/{event_id}` → `{"event_id", "trashed_to"}`.
- Notes:
  - `GET /notes?character=&chapter=&event=` → `{"notes": [note dict + "path"], "warnings": [...]}` (chapter query int).
  - `POST /notes` → 201 `{"note": {...}}`; `GET /notes/{note_id}` → note + `"path"` and related flags? trả note + `path`; `PUT /notes/{note_id}` body `{title?, linked_characters?, linked_chapters?, linked_events?, body?}` → `{"note": {...}}`; `DELETE /notes/{note_id}` → `{"note_id", "trashed_to"}`.
- Entity/event/note JSON từ `asdict(record)` bỏ field nội bộ thừa, thêm `"path"` tương đối.

**Steps:**
- [x] 1. Viết `tests/test_server_data.py` (dùng `conftest_server`): entities CRUD qua API (tạo character → 201 + state section xuất hiện trong `/states`; sửa giữ key lạ; đổi tên cập nhật `/states`; xoá → `/events`/notes liên quan warning, file vào trash); `PUT /states/{name}` tạo mới + marker = chương chính thức mới nhất (tạo chương chính thức trước), field lạ 422, tên URL-encoded tiếng Việt `L%C3%A2m%20Thanh` hoạt động; GET `/state-docs`; threads GET/PATCH đóng/mở/đổi hạn/xoá hạn + warning deadline; events CRUD + sắp xếp + position + unresolved participants + event hỏng không sập list; notes CRUD + filter + linked chapter; traversal id (`..`, `%2e%2e`) → 404/422; thiếu token 401.
- [x] 2. Chạy `pytest -q tests/test_server_data.py` → FAIL.
- [x] 3. Cài đặt `routes_data.py` + include router.
- [x] 4. Chạy test → PASS.
- [x] 5. Commit: `git add src/novelharness/server/routes_data.py src/novelharness/server/app.py tests/test_server_data.py && git commit -m "feat(server): add entity, state, thread, event and note routes"`.

### Task 10: Route core outline, chapters, search, pending

**Files:**
- Create: `src/novelharness/server/routes_story.py`
- Modify: `src/novelharness/server/app.py`
- Test: `tests/test_server_outline_chapters.py`

**Interfaces (dưới `/api/stories/{story_id}`):**
- Outline:
  - `GET /outline` → `{"arcs": [{"slug","title","meta","body","path"}], "chapters": [{"chapter": n, "title", "status": "planned"|"final"|"none", "has_final": bool, "has_draft": bool, "beat": {"meta","body","path"} | null, "arc_slug": str | null}], "progress": {"planned": int, "final": int, "total": int}}`. `arcs`: `outline/arcs/*.md` sort theo filename, `slug=stem`; `chapters`: n = 1..N với N = max số chương có trong beats/final/draft (0 → `[]`); title = beat.meta.title hoặc final meta title hoặc `"Chương n"`; status = beat.meta.status nếu beat tồn tại (mặc định `planned` nếu thiếu), ngược lại `"none"`; `arc_slug`: `arc-{beat.meta.arc:02d}` nếu beat.meta.arc int (hoặc meta.arc str khớp file). `planned` = số beat tồn tại, `final` = số beat có status `final`.
  - `PUT /outline/arcs/{slug}` body `{"title": str, "body": str, "meta"?: dict}`: slug validate; tạo mới meta `{"title": title, **meta}` hoặc cập nhật `{**meta cũ, "title": title, **meta}`; `write_file_safe`; `rebuild_index`; trả arc dict. Title rỗng → 422.
  - `GET /outline/chapters/{n}/beats` → `{"chapter": n, "exists": bool, "path": "outline/chapters/ch-NNN.beats.md", "meta": {...}, "body": str}`; thiếu file → meta mặc định `{"chapter": n, "title": "", "pov": "", "target_words": 2000, "status": "planned"}`, body `""`.
  - `PUT /outline/chapters/{n}/beats` body `{"body": str, "meta"?: dict}`: meta mới = `{**meta hiện có/mặc định, **meta gửi, "chapter": n}`; validate `target_words` int > 0, `status ∈ {planned, final}`, `entities` list[str] nếu có; `write_file_safe`; trả như GET; không đổi `chapters/ch-NNN.md`.
- Chapters:
  - `GET /chapters` → `{"chapters": [{"chapter", "title", "has_draft", "has_official", "status": "none"|"draft"|"final", "words": int (draft nếu có, ngược lại official), "has_report": bool, "report_conclusion": "ok"|"can_sua"|null, "pending": bool}], "max_chapter": N, "pending": [str keys]}`; N = max chương trong beats/final/draft; title lấy từ beat/final/draft meta hoặc `"Chương n"`; report đọc bằng `read_report(story.report(n))` (lỗi/hỏng → has_report False).
  - `GET /chapters/{n}` → `{"chapter", "title", "beat": {"meta","body"} | null, "draft": {"meta","body","words","path"} | null, "official": {"meta","body","words","path"} | null, "report": {"checked": str|null, "conclusion", "issues": [Issue dict], "warnings": [str], "context_sources": [str]} | null, "notes": [Note dict liên kết chapter n theo linked_chapters], "pending": [path state pending của chương n]}`. `n` ≤ 0 → 422; chương không có gì → vẫn trả object với các field null (không 404, trừ report).
  - `PUT /chapters/{n}/draft` body `{"body": str, "title"?: str}`: đọc draft hiện có hoặc tạo Doc mới; meta cũ giữ nguyên, cập nhật `chapter=n`, `title` nếu gửi/thiếu thì beat title/f`Chương n`, `status="draft"`, `words=count_words(body)`; `write_file_safe` + `write_doc`-tương đương an toàn (backup rồi `write_doc`); trả draft payload.
  - `GET /chapters/{n}/report` → report payload như trên; thiếu → `NotFoundError`.
- Pending: `GET /chapters/{n}/pending` → `{"chapter": n, "paths": load_pending(cfg.cache_dir).get(str(n), [])}`.
- Search:
  - `GET /search?q=&limit=10&include_noncanon=true`: `q.strip()` rỗng → 422; `limit` kẹp 1..50; `idx = services.search_cache.get(slug, cfg)`; `idx.ensure(story)`; `hits = idx.search(q, scope="all", canon_only=not include_noncanon, limit=limit)`; trả `{"results": [result_item(hit, query=q)...], "warning": idx.last_warning}`; không dùng embedder (lexical, offline).
  - `POST /search/reindex` → `idx.rebuild(story)` rồi trả `{"chunks": n}` (đồng thời gọi `ensure` ngầm định).
- Mọi write gọi `services.search_cache.get(slug, cfg).ensure(story)` sau khi ghi hoặc để lazy lần search sau (chọn: **lazy** — route search luôn `ensure`; không cần gọi sau write).
- `app.py` thêm shutdown event `services.search_cache.close_all()`.

**Steps:**
- [x] 1. Viết `tests/test_server_outline_chapters.py`: outline rỗng → arcs/chapter mặc định từ scaffold (`arc-01.md` tồn tại sau `init_project`) + chapters `[]`; PUT arc tạo mới + sửa giữ key lạ; GET/PUT beats (meta validate target_words/status, entities list); GET chapters list với beat/draft/final + report conclusion + pending; GET chapter detail (draft/official/notes/pending); PUT draft tạo mới rồi sửa giữ meta lạ + backup; report thiếu 404 + sau khi ghi report file hiểu đúng `context_sources`; search: index thấy note/draft, `include_noncanon=false` chỉ canon, q rỗng 422, reindex trả chunks; pending lấy từ file pending; fixture tạo dữ liệu bằng module core rồi gọi API.
- [x] 2. Chạy `pytest -q tests/test_server_outline_chapters.py` → FAIL.
- [x] 3. Cài đặt `routes_story.py` + include router.
- [x] 4. Chạy test → PASS; toàn bộ pytest xanh.
- [x] 5. Commit + push khối 1: `git add src/novelharness/server/routes_story.py src/novelharness/server/app.py tests/test_server_outline_chapters.py && git commit -m "feat(server): add outline, chapter, search and pending routes" && git push origin main`.

---

## Khối 2 — Server AI, SSE, chat, lịch sử

### Task 11: Prompt `chat` thứ 9, fallback model, doctor truyện

**Files:**
- Modify: `src/novelharness/default_prompts.py`, `src/novelharness/config.py`, `src/novelharness/prompts.py`, `src/novelharness/runs.py`
- Create: `src/novelharness/server/doctor.py`
- Test: `tests/test_chat_prompt.py`, `tests/test_runs_mask.py`

**Interfaces:**
- `DEFAULT_PROMPTS["chat"]`: system prompt tiếng Việt cho trợ lý biên tập: trả lời Markdown, bám ngữ cảnh `<ngu_canh>`/lịch sử, **không tự nhận đã sửa file**, đề xuất nội dung rõ ràng để tác giả tự lưu.
- `config.load_config`: sau fallback `reader`, nếu `"chat" not in models` → copy `writer` (ModelRef mới cùng provider/name/temperature/top_p/stream). `test_config` cũ không đổi; test mới kiểm tra fallback.
- `prompts.py`: `CHAT_PROMPT = "chat"`; `ensure_chat_prompt(cfg: Config) -> Path`: nếu `cfg.root / "prompts" / "chat.md"` chưa có → ghi `DEFAULT_PROMPTS["chat"].rstrip() + "\n"` bằng `write_text_atomic`; đã có → không ghi đè.
- `scaffold.init_project` tự có `prompts/chat.md` nhờ vòng lặp `DEFAULT_PROMPTS`; CLI doctor vẫn kiểm `PROMPT_NAMES` (8 prompt) không đổi.
- `runs.py`: `mask_secrets(text: str, cfg: Config | None = None, *, env: Mapping[str, str] | None = None) -> str`:
  - env truyền vào (mặc định `os.environ`): lấy các biến có tên kết thúc bằng `_API_KEY` hoặc `_TOKEN` hoặc trùng `api_key_env` của provider trong cfg (nếu có), giá trị len ≥ 6 → thay bằng `***`;
  - regex thay `sk-[A-Za-z0-9_\-]{8,}`, `AIza[0-9A-Za-z_\-]{20,}`, `(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}` → `\1***`.
- `server/doctor.py`: định nghĩa một nguồn trong `prompts.py`: `CORE_PROMPT_NAMES = ("write","lookup","check","reader","rewrite","summarize","state","beats")`, `SERVER_PROMPT_NAMES = (*CORE_PROMPT_NAMES, "chat")`; `cli.PROMPT_NAMES = CORE_PROMPT_NAMES` giữ public (vẫn 8); `server/doctor.py` import `SERVER_PROMPT_NAMES` để kiểm 9 prompt (không import từ `cli`); `probe_ollama(base_url: str) -> str` (httpx GET `{base_url}/models` timeout 3, trả `"ok"` / `"không kết nối được (...)"`, bắt mọi exception); `story_doctor(story: Story, cfg: Config, *, probe: Callable[[str], str] = probe_ollama) -> dict`: `{"ok": bool, "prompts": [{"name","present"} x9], "models": [{"role","provider","name","api_key_env","key_present"}], "providers": [{"name","base_url","api_key_env","key_present","status"}]}` — provider có `api_key_env`: status `"key_ok"`/`"key_missing"`; không có (Ollama): `probe(base_url)`; `ok=False` nếu thiếu prompt, writer provider thiếu key, hoặc provider không key có status != `"ok"`.

**Steps:**
- [ ] 1. Viết `tests/test_chat_prompt.py`: scaffold tạo `prompts/chat.md`; project cũ thiếu `chat.md` → `ensure_chat_prompt` ghi từ default, gọi lại không đổi nội dung đã sửa tay; config cũ thiếu `[model] chat` → fallback bằng writer; config có `chat` riêng → dùng đúng; CLI doctor vẫn báo `8/8` prompt (không đếm chat); `story_doctor` với project cũ thiếu `chat.md` báo missing + `ok False`, sau `ensure_chat_prompt` đủ 9 và `ok True` (probe giả trả "ok"); probe giả lỗi + Ollama provider → ok False. Viết `tests/test_runs_mask.py`: che giá trị key từ env, `sk-...`, `AIza...`, `Bearer ...`; text thường không đổi.
- [ ] 2. Chạy `pytest -q tests/test_chat_prompt.py tests/test_runs_mask.py` → FAIL.
- [ ] 3. Cài đặt prompt/config/prompts/doctor/mask. Nếu test cũ (vd `test_phase1`) đếm cứng số prompt scaffold = 8, cập nhật kỳ vọng thành 9 (hành vi mới theo spec); test doctor CLI giữ 8.
- [ ] 4. Chạy 2 file test + toàn bộ pytest → PASS.
- [ ] 5. Commit: `git add src/novelharness/default_prompts.py src/novelharness/config.py src/novelharness/prompts.py src/novelharness/runs.py src/novelharness/server/doctor.py tests/test_chat_prompt.py tests/test_runs_mask.py && git commit -m "feat: add chat prompt, chat model fallback and secret masking"`.

### Task 12: Phiên chat AI (`chat.py`)

**Files:**
- Create: `src/novelharness/chat.py`
- Test: `tests/test_chat.py`

**Interfaces:**
- `CHAT_DIR = "ai/chats"`; `@dataclass ChatTurn(role: str, text: str, date: str)` (`role ∈ {"user","assistant"}`); `@dataclass ChatSession(id: str, title: str, created: str, updated: str, model: str, pinned: list[str], turns: list[ChatTurn])`.
- `parse_chat(text: str, *, chat_id: str) -> ChatSession`: frontmatter `title, created, updated, model, pinned` (pinned optional, lọc str an toàn); thân: khối `## Bạn` / `## Trợ lý`; mỗi khối lấy nội dung tới thẻ ngày dòng cuối dạng `_YYYY-MM-DD_` (hoặc dòng `<!-- date: ... -->`? **Chốt format**: `## Bạn\n\n<text>\n\n_2026-12-30_\n`; text nhiều dòng giữ nguyên).
- `render_chat(session: ChatSession) -> str` (frontmatter + các khối trên).
- `list_chats(story: Story) -> list[dict]`: quét `story/ai/chats/*.md`; file hỏng → bỏ qua (không sập); trả `{id,title,updated,model,pinned,turn_count}` sort updated desc, id asc.
- `create_chat(story: Story, cache_dir: Path, *, title: str = "Cuộc trò chuyện mới", model: str = "") -> ChatSession`: id = slugify(title) unique `-2`; created=updated=hôm nay ISO; ghi `write_doc` (meta + body `""`); trả session.
- `read_chat(story: Story, chat_id: str) -> ChatSession` (validate slug, `NotFoundError`).
- `update_chat(story: Story, cache_dir: Path, chat_id: str, *, title: str | None = None, pinned: list[str] | None = None) -> ChatSession`: validate pinned (xem dưới); backup + ghi; trả session.
- `delete_chat(story: Story, cache_dir: Path, chat_id: str) -> Path` (chuyển vào `.harness/trash/`).
- `validate_pinned(story: Story, pinned: list[str]) -> list[str]`: mỗi ref phải khớp 1 trong regex `bible/(characters|locations|items|factions)/<slug>.md`, `chapters/ch-\d{3}(\.draft)?\.md`, `events/evt-<slug>.md`, `notes/<slug>.md`; resolve + `is_relative_to(story.root)`; sai → `ValidationError`; bỏ trùng giữ thứ tự.
- `build_chat_context(story: Story, cfg: Config, *, pinned: list[str], message: str, history: list[ChatTurn]) -> tuple[str, list[ChatTurn]]`: ghép `## Tóm tắt truyện` (body `state/summary.md`), `## Trạng thái nhân vật` (`select_character_states` từ `state/character-states.md` nếu có, fallback toàn bộ cắt ngắn), `## Tệp được ghim` (nội dung từng file, cắt mỗi file tối đa ~1500 token), sau đó cắt `history` từ mới nhất về cũ cho vừa ngân sách `int(cfg.budget.context_tokens * 0.9) - estimate_tokens(prompt chat) - estimate_tokens(context) - estimate_tokens(message) - reserve` với `reserve = min(1500, int(0.9*context_tokens)//4)`; trả `(context_text, history_được_giữ_theo_thứ_tự_cũ→mới)`.
- `send_chat_message(story: Story, cfg: Config, cache_dir: Path, chat_id: str, text: str, *, client, pinned: list[str] | None = None, stream_out=None, cancel_check=None) -> ChatSession`: `text.strip()` rỗng → `ValidationError`; `ensure_chat_prompt(cfg)`; đọc session; nếu `pinned is not None` validate + dùng; build context + history (không gồm message mới); messages = `[{"role":"system","content": prompt + "\n\n<ngu_canh>\n" + context + "\n</ngu_canh>"}, *turns, {"role":"user","content": text}]`; gọi `client.chat("chat", messages, max_tokens=1500, stream=None, on_delta=stream_out)`; **chỉ sau khi chat trả về thành công** mới thêm 2 turn (user text, assistant reply.text.strip(), cùng ngày hôm nay), cập nhật `updated`, `model = cfg.models["chat"].name`, nếu title mặc định và chưa có turn nào → title = 40 ký tự đầu của text; trước khi ghi gọi `cancel_check()` nếu có; backup + ghi `write_doc`; trả session mới. Lỗi/cancel trước bước ghi → không thay đổi file.

**Steps:**
- [ ] 1. Viết `tests/test_chat.py`: roundtrip render/parse (text nhiều dòng, tiếng Việt, pinned); list bỏ qua file hỏng + sort updated; create id unique; update title/pinned; delete vào trash; `read_chat("../x")` `ValidationError`; `validate_pinned` chấp nhận 4 loại, từ chối `../`, absolute, `bible/premise.md` (không nằm trong loại ghim); context chứa tóm tắt + state + nội dung file ghim, history cắt bớt khi vượt ngân sách (budget nhỏ trong config); `send_chat_message` với FakeLLM ghi 2 turn + cập nhật title/model, messages gửi model có system chứa `<ngu_canh>`; FakeLLM raise `ProviderError` → file không đổi; `on_delta` raise exception giữa stream (giả lập huỷ) → file không đổi; chat.md được tự tạo cho project cũ; role gọi là `"chat"`.
- [ ] 2. Chạy `pytest -q tests/test_chat.py` → FAIL.
- [ ] 3. Cài đặt `chat.py`.
- [ ] 4. Chạy test → PASS; toàn bộ pytest xanh.
- [ ] 5. Commit: `git add src/novelharness/chat.py tests/test_chat.py && git commit -m "feat: add AI chat sessions with context and history"`.

### Task 13: Đề xuất AI có cấu trúc + tách `generate_beats_text`

**Files:**
- Modify: `src/novelharness/beats.py`
- Create: `src/novelharness/suggest.py`
- Test: `tests/test_suggest.py`

**Interfaces:**
- `beats.py`: `generate_beats_text(story, cfg, chapter, *, client, arc: int | None = None, stream_out=None) -> str` chứa toàn bộ logic dựng prompt + gọi `client.chat("writer", ..., max_tokens=800, on_delta=stream_out)` + kiểm tra rỗng (giữ nguyên message lỗi cũ); `suggest_beats(...)` gọi `generate_beats_text` rồi ghi beat như cũ (hành vi + lỗi không đổi, test `test_beats.py` xanh).
- `suggest.py`:
  - `SUGGEST_KINDS = ("character", "event", "beat", "note")`.
  - `suggest_ai(story, cfg, kind: str, payload: dict, *, client, stream_out=None) -> dict`:
    - kind sai → `ValidationError`; `payload` có thể chứa `instruction` (str), `chapter` (int), `current` (dict gợi ý hiện có).
    - Dựng user message gồm ngữ cảnh ngắn: premise body, summary body (nếu có), danh sách tên nhân vật hiện có; thêm `instruction` + `current` JSON nếu có; với `event` thêm draft/beat chương (nếu `chapter`); với `beat` thêm arc + đoạn chương trước (dùng helper sẵn có/`tail_text`); yêu cầu trả **một JSON hợp lệ** đúng khoá: character `{name, aliases, status, description, tinh_cach, dac_diem, body}`, event `{title, chapter, order, time_label, participants:[{name, importance}], status:"draft", body}`, note `{title, linked_characters, linked_chapters, linked_events, body}`, beat `{body}` (5–10 dòng `1. ...`).
    - System prompt viết inline tiếng Việt (không thêm file prompt mới); gọi `client.chat("chat", messages, max_tokens=1200, stream=None, on_delta=stream_out)`; `extract_json`; sai cấu trúc/thiếu khoá bắt buộc → `JsonParseError`.
    - Chuẩn hoá: điền mặc định (`aliases: []`, `dac_diem: []`, `status: "draft"`, `participants: []` qua `events.normalize_participants` → list dict + warnings; `linked_*: []`; `body: ""`); với event chuẩn hoá participants + `status` luôn `"draft"` (AI không tự tạo canon); trả `{"kind": kind, "draft": {...}, "warnings": [...]}`. **Không ghi file nào.**

**Steps:**
- [ ] 1. Viết `tests/test_suggest.py`: mỗi kind với FakeLLM trả JSON hợp lệ → dict draft đúng khoá + giá trị mặc định; event có participant trùng/importance lạ → dedupe + warning, status luôn `"draft"`; JSON hỏng/thiếu `title` (note/event) → `JsonParseError`; `kind` lạ → `ValidationError`; không có file mới nào trong `story/`; `generate_beats_text` trả text và **không** tạo file beat, còn `suggest_beats` vẫn ghi file (chạy lại `test_beats.py`).
- [ ] 2. Chạy `pytest -q tests/test_suggest.py tests/test_beats.py` → FAIL.
- [ ] 3. Tách `generate_beats_text` + cài đặt `suggest.py`.
- [ ] 4. Chạy test → PASS.
- [ ] 5. Commit: `git add src/novelharness/beats.py src/novelharness/suggest.py tests/test_suggest.py && git commit -m "feat: add structured AI suggestions without saving"`.

### Task 14: SSE helper + huỷ stream an toàn

**Files:**
- Create: `src/novelharness/server/sse.py`
- Modify: `src/novelharness/checks.py` (thêm `cancel_check` optional), `src/novelharness/finalize.py` (`prepare_finalize` đã có `cancel_check` từ Task 7)
- Test: `tests/test_server_sse.py`

**Interfaces:**
- `class StreamCancelled(Exception)`.
- `class StreamContext`: `__init__(emit: Callable[[str, dict], None] | None = None)`; `progress(message: str)` (emit `progress`); `delta(text: str)` (gọi `check_cancel()` rồi emit `delta` nếu có emit; JSON mode emit None vẫn check_cancel); `check_cancel()` raise `StreamCancelled` nếu đã cancel; `cancel()` set `threading.Event`; property `cancelled`.
- `format_sse(event: str, data: object) -> str` → `f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"`.
- `error_payload(exc: Exception) -> tuple[int, dict]` dùng `http_error` của `deps.py`; exception lạ → (500, body `loi_noi_bo`).
- `async def model_response(request: Request, *, lock: threading.Lock, work: Callable[[StreamContext], dict]) -> Response`:
  - `sse = "text/event-stream" in request.headers.get("accept", "")`.
  - Khoá: thử `lock.acquire(blocking=False)`; bận → raise `ConflictError("Truyện đang có tác vụ AI khác chạy. Hãy đợi hoặc huỷ tác vụ đó.")` (handler chung trả 409 JSON, kể cả khi client xin SSE vì chưa mở stream).
  - JSON mode: `result = await run_in_threadpool(_run_json)` với `_run_json`: `ctx = StreamContext(None)`; `try: return work(ctx) finally: lock.release()`; lỗi propagate → handler chung.
  - SSE mode: `loop = asyncio.get_running_loop()`; `queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()`; `ctx = StreamContext(lambda ev, data: loop.call_soon_threadsafe(queue.put_nowait, (ev, data)))`; thread `threading.Thread(target=_worker, daemon=True)` chạy:
    ```python
    try:
        result = work(ctx)
        if not ctx.cancelled:
            ctx.check_cancel()
            loop.call_soon_threadsafe(queue.put_nowait, ("done", result))
    except StreamCancelled:
        pass
    except Exception as exc:
        status, payload = error_payload(exc) if isinstance(exc, HarnessError) else error_payload(exc)
        loop.call_soon_threadsafe(queue.put_nowait, ("error", payload))
    finally:
        lock.release()
        loop.call_soon_threadsafe(queue.put_nowait, ("__end__", None))
    ```
    Async generator `gen()`: `try: while True: ev, data = await queue.get(); if ev == "__end__": break; yield format_sse(ev, data)` / `finally: ctx.cancel()`. Trả `StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})`. Chú ý: `ctx.check_cancel()` trước khi emit `done` đảm bảo client đã đóng thì không gửi done; các `work` tự gọi `ctx.check_cancel()`/`ctx.delta` trước khi ghi file.
- `checks.run_check(..., cancel_check: Callable[[], None] | None = None)`: gọi `cancel_check()` trước `write_text_atomic(report_path, ...)` (nếu raise → không ghi report, lỗi lan ra); giữ mặc định None.

**Steps:**
- [ ] 1. Viết `tests/test_server_sse.py`: app test nhỏ có route dùng `model_response` với `work` giả: JSON mode trả dict + header; SSE mode nhận đủ `delta` (2 lần) + `done` đúng thứ tự; `work` raise `ProviderError` → event `error` shape lỗi; `work` raise ValueError → `error` body generic không lộ message nội bộ; khoá đang giữ → 409 JSON; **huỷ**: work lặp gọi `ctx.delta("x")` tới khi bị cancel rồi mới ghi file marker; TestClient `client.stream("GET", ..., headers={"Accept":"text/event-stream"})` đọc 1 event rồi thoát context; chờ tối đa 2s: marker không được tạo, `lock.locked()` trở lại False; `run_check` với `cancel_check` raise → report cũ (nếu có) không bị ghi đè.
- [ ] 2. Chạy `pytest -q tests/test_server_sse.py` → FAIL.
- [ ] 3. Cài đặt `sse.py` + `cancel_check` trong `checks.py`.
- [ ] 4. Chạy test → PASS; `tests/test_checks.py` vẫn xanh.
- [ ] 5. Commit: `git add src/novelharness/server/sse.py src/novelharness/checks.py tests/test_server_sse.py && git commit -m "feat(server): add SSE streaming helper with safe cancellation"`.

### Task 15: Route AI (write/check/rewrite/beats/suggest/finalize)

**Files:**
- Create: `src/novelharness/server/routes_ai.py`
- Modify: `src/novelharness/server/app.py`, `src/novelharness/writer.py` (thêm tham số `target_words` optional), `src/novelharness/checks.py` (nếu cần progress không bắt buộc)
- Test: `tests/test_server_ai.py`

**Interfaces:**
- Helper trong `routes_ai.py`: `_client(state, cfg, slug, label)` → nếu `state.client_factory` có thì `state.client_factory(cfg, label)`, ngược lại `LLMClient(cfg, runlog=RunLog(cfg.cache_dir, label))`; `_search(state, slug, cfg)` → `idx = state.search_cache.get(slug, cfg); idx.ensure(story); return idx`.
- Mọi route dưới `/api/stories/{story_id}` gọi `model = await model_response(request, lock=state.locks.lock_for(slug), work=_work)` trừ commit (JSON thường, `with state.locks.hold(slug)`):
  - `POST /chapters/{n}/write` body `{lookup?: "auto"|"off", target_words?: int}`: validate lookup, target_words int > 0 nếu có; `ctx.progress("Đang dựng ngữ cảnh...")`; `res = write_chapter(story, cfg, n, client=client, lookup=lookup, search=_search(...), stream_out=ctx.delta, target_words=target_words)` (thêm tham số `target_words: int | None = None` vào `write_chapter`: nếu có ghi đè `ctx.beat.target_words` trước khi tính `max_tokens`, không sửa file beat); **không gọi check**; trả `{"chapter": n, "draft_path": story.rel(res.draft_path), "warnings": res.warnings, "usage": res.usage, "finish_reason": res.finish_reason, "truncated": res.truncated, "sources": list(res.context.all_sources)}`.
  - `POST /chapters/{n}/check` body `{reader?: bool}`: `res = run_check(story, cfg, n, client=client, search=_search(...), reader=bool(reader), cancel_check=ctx.check_cancel)`; đọc `sources` từ report file (`read_doc(story.report(n)).meta.get("context_sources")`); trả `{"chapter": n, "conclusion": res.conclusion, "issues": [asdict(i)], "warnings": res.warnings, "context_sources": sources}`.
  - `POST /chapters/{n}/rewrite` body `{mode?: "errors"|"force"}` (mặc định `errors`, khác → 422): `res = rewrite_chapter(story, cfg, n, client=client, force=(mode == "force"), search=_search(...), stream_out=ctx.delta)`; `res is None` → `{"rewritten": False, "warnings": ["Không có lỗi cần viết lại. Dùng mode 'force' nếu muốn viết lại cưỡng bức."]}`; ngược lại `{"rewritten": True, "chapter": n, "draft_path": story.rel(res.draft_path), "warnings": res.warnings, "usage": res.usage, "finish_reason": res.finish_reason, "truncated": res.truncated, "sources": list(res.context.all_sources)}`.
  - `POST /outline/chapters/{n}/beats/suggest` body `{arc?: int}`: `text = generate_beats_text(story, cfg, n, client=client, arc=arc, stream_out=ctx.delta)`; trả `{"chapter": n, "text": text, "arc": arc}` — **không ghi file**.
  - `POST /ai/suggest` body `{kind: str, ...phần còn lại là payload}`: `res = suggest_ai(story, cfg, kind, payload, client=client, stream_out=ctx.delta)`; trả res.
  - `POST /chapters/{n}/finalize/preview` body optional `{skip_state?: bool}`: client chỉ tạo khi `not skip_state`; `preview = prepare_finalize(story, cfg, n, client=client, skip_state=skip_state, today=date.today().isoformat(), cancel_check=ctx.check_cancel)`; trả `preview_payload(preview)` (bỏ `new_text`, gồm `chapter, summary, events, new_threads, close_threads, milestones, patches:[{patch_id,group,path,description,diff,evidence,warnings}], warnings, state_only, skip_state`).
  - `POST /chapters/{n}/finalize/state-only` (body rỗng): `preview = prepare_finalize(story, cfg, n, client=client, state_only=True, today=..., cancel_check=ctx.check_cancel)`; trả payload như trên với `state_only: true`.
  - `POST /chapters/{n}/finalize/commit` body `{accept_patch_ids?: list[str], skip_state?: bool, state_only?: bool}`: `with state.locks.hold(slug):` đọc record preview của chương (`load_preview_record(cfg.cache_dir, n)` helper public trong `finalize.py`, thiếu → `ConflictError`); nếu `bool(skip_state) != record.skip_state` hoặc `bool(state_only) != record.state_only` → `ValidationError`; `res = commit_finalize(story, cfg, n, accept_patch_ids=body.get("accept_patch_ids"), preview=None, search=_search(...), today=date.today().isoformat())`; trả `{"chapter": n, "chapter_path": story.rel(res.chapter_path), "applied": res.applied, "rejected": res.rejected, "warnings": res.warnings, "pending": load_pending(cfg.cache_dir)}`.
- `finalize.py` bổ sung (Task 7 đã có record): `load_preview_record(cache_dir: Path, chapter: int) -> dict | None` public.

**Steps:**
- [ ] 1. Viết `tests/test_server_ai.py` (FakeLLM từ `tests/fakes.py` qua `client_factory`; helper đọc SSE trả list `(event, data)`):
  - write JSON mode: tạo beat trước, FakeLLM writer trả text → 200, draft file ghi, **không có report file / không gọi check**; `lookup:"off"` không gọi lookup role; `target_words` truyền vào ảnh hưởng `max_tokens` gửi model (kiểm tra `fake.calls`); SSE mode: header đúng, có `delta` + `done`, draft ghi sau done; **huỷ SSE write** với `SlowFakeLLM` (gọi `on_delta` nhiều lần, ngủ nhẹ) đóng stream sau delta đầu → draft cũ giữ nguyên, không có draft mới/đổi nội dung, khoá nhả, gọi lại được; thiếu beat → lỗi 400/422 JSON (không phải SSE thành công).
  - check: FakeLLM check + reader trả JSON hợp lệ → `conclusion`, issues, `context_sources`; `reader:true` gọi thêm role `reader`; lỗi provider trong check → vẫn 200 với warning (hành vi cũ) hoặc SSE `done`; `SlowFakeLLM` huỷ SSE check → không ghi file report (dùng cancel_check).
  - rewrite: mode errors khi có report lỗi → gọi writer, draft đổi, backup tồn tại; mode `force` không cần report; mode sai 422; rewrite SSE stream delta + done.
  - beats/suggest: SSE delta + done có `text`, **không tạo file beat**; JSON mode tương tự.
  - ai/suggest: trả draft, không ghi file.
  - finalize preview (JSON + SSE): patches có `patch_id`, `diff`, `evidence`, `warnings`; không có `new_text` trong payload; commit subset `accept_patch_ids` → chỉ patch nhận ghi, còn lại pending; commit skip_state mismatch → 422; commit khi preview không tồn tại → 409; sửa draft sau preview → commit 409; state-only preview + commit `{state_only: true}` áp state không đổi chương; commit thường sau state-only → 422; khoá đang giữ bởi thread khác → 409; thiếu token → 401.
- [ ] 2. Chạy `pytest -q tests/test_server_ai.py` → FAIL.
- [ ] 3. Cài đặt `routes_ai.py`, sửa `writer.py`/`finalize.py` helper, include router.
- [ ] 4. Chạy test → PASS; toàn bộ pytest xanh.
- [ ] 5. Commit: `git add src/novelharness/server/routes_ai.py src/novelharness/server/app.py src/novelharness/writer.py src/novelharness/finalize.py tests/test_server_ai.py && git commit -m "feat(server): add AI write, check, rewrite, suggest and finalize routes"`.

### Task 16: Route chat, runs, settings, doctor + che key

**Files:**
- Create: `src/novelharness/server/routes_chat.py`
- Modify: `src/novelharness/server/app.py`
- Test: `tests/test_server_chat_runs.py`

**Interfaces (dưới `/api/stories/{story_id}`):**
- Chats:
  - `GET /chats` → `{"chats": list_chats(story)}`.
  - `POST /chats` body `{title?: str}` → 201 `chat_payload(session)` (`{id,title,created,updated,model,pinned,turns:[{role,text,date}]}`).
  - `GET /chats/{chat_id}` → `chat_payload`.
  - `PUT /chats/{chat_id}` body `{title?: str, pinned?: list[str]}` → `chat_payload`.
  - `DELETE /chats/{chat_id}` → `{"deleted": chat_id}`.
  - `POST /chats/{chat_id}/messages` body `{text: str, pinned?: list[str]}` qua `model_response` (SSE/JSON): work: `client = _client(... f"chat-{chat_id}")`; `session = send_chat_message(story, cfg, cfg.cache_dir, chat_id, text, client=client, pinned=pinned, stream_out=ctx.delta, cancel_check=ctx.check_cancel)`; trả `{"chat": chat_payload(session), "reply": turn cuối assistant text, "model": session.model}`. SSE huỷ trước khi ghi → file chat không đổi.
- Runs:
  - `RUN_ID_RE = re.compile(r"^\d{8}-\d{6}-[A-Za-z0-9_.-]+$")`; `GET /runs` → quét `.harness/runs/*/` (bỏ file lạ, dir sai regex bỏ qua); mỗi run: `{"run_id", "label" (phần sau timestamp), "created" (từ tên `YYYYMMDD-HHMMSS` → ISO hoặc raw), "successful": bool (**chốt**: `True` khi run dir có ít nhất một file response/usage và không có file nào trong run dir có tên chứa `error`; ngược lại `False`), "total_tokens": tổng usage.tokens nếu có, "roles": [{"role", "finish_reason", "usage"}]}` sort mới nhất trước; lỗi đọc → warnings, không sập.
  - `GET /runs/{run_id}`: validate regex + `path.is_relative_to(runs_dir)` + tồn tại (`NotFoundError`); trả `{"run_id", "files": [{"name", "content"}]}` sort theo tên; mỗi file đọc utf-8 (lỗi decode → bỏ qua/thay thế), cắt tối đa 200_000 ký tự + ghi chú `…(đã cắt)`, áp `mask_secrets(content, cfg)`.
- Settings/Doctor:
  - `GET /settings` → `{"slug", "name" (premise.meta.name hoặc slug), "directory": str(story.root), "models": [{"role","provider","name"}], "providers": [{"name","base_url","api_key_env","key_present"}], "prompts": [{"name","present"} x9]}` — **không bao giờ trả giá trị key**.
  - `GET /doctor` → `story_doctor(story, cfg, probe=state.ollama_probe or probe_ollama)`.
- `runs.py`: thêm `list_runs(cache_dir) -> list[dict]`, `read_run(cache_dir, run_id, cfg) -> dict`, `mask_secrets(...)` (đã tạo Task 11); route mỏng gọi các helper này.

**Steps:**
- [ ] 1. Viết `tests/test_server_chat_runs.py`: chats CRUD + pinned validate (sai → 422); gửi tin nhắn JSON mode (FakeLLM chat trả lời) → session có 2 turn, file `story/ai/chats/<id>.md` tồn tại + search `include_noncanon=true` tìm thấy nội dung chat, `include_noncanon=false` không thấy; SSE mode nhận delta + done; huỷ SSE với SlowFakeLLM → file chat không có turn mới; provider lỗi → JSON error 502/SSE error event và chat không đổi; `/runs` sau khi gọi write/chat có run log; `/runs/{id}` trả files đã che key (tạo file request.json chứa key env giả + `sk-abcdefgh12345678` → response không chứa key); run_id `../x` → 404/422; `/settings` không chứa value key (đặt env key thật giả rồi khẳng định chuỗi không xuất hiện), có đủ 9 prompt; `/doctor` dùng probe giả qua `ollama_probe` injection, prompt chat thiếu → missing.
- [ ] 2. Chạy `pytest -q tests/test_server_chat_runs.py` → FAIL.
- [ ] 3. Cài đặt `routes_chat.py`, helper `runs.py`, include router.
- [ ] 4. Chạy test → PASS; toàn bộ pytest xanh.
- [ ] 5. Commit + push khối 2: `git add src/novelharness/server/routes_chat.py src/novelharness/server/app.py src/novelharness/runs.py tests/test_server_chat_runs.py && git commit -m "feat(server): add chat routes, run history and story settings" && git push origin main`.

---

## Khối 3 — Flutter app shell, kết nối server, Thư viện, Thế giới

### Task 17: Scaffold Flutter, models, `ApiClient` (JSON + SSE)

**Files:**
- Create (generated + viết tay): `app/` (tạo bằng `C:\flutter\bin\flutter.bat create --platforms=windows --project-name novel_harness_app --org vn.novelharness app` từ repo root), `app/lib/main.dart`, `app/lib/app.dart`, `app/lib/core/theme.dart`, `app/lib/core/models.dart`, `app/lib/core/api_client.dart`
- Modify: `app/pubspec.yaml` (deps `flutter_riverpod`, `http`, `file_selector`, `path`), `app/windows/runner/main.cpp` (size 1280×800, title "Novel Harness"), `app/windows/runner/win32_window.cpp` (WM_GETMINMAXINFO min 1024×640)
- Test: `app/test/api_client_test.dart`, `app/test/models_test.dart` (xóa `app/test/widget_test.dart` mẫu)

**Interfaces:**
- `models.dart` (immutable class + `fromJson`/`toJson`, dùng snake_case key đúng JSON server): `StoryCard`, `StoryOverview`, `WorldDoc(key, meta, body, raw)`, `EntityRecord(slug,type,name,meta,body,state,warnings)` (helper `aliases`, `description`, `tinhCach`, `dacDiem` đọc từ `meta`), `CharacterStateData(name, fields: Map<String,String>, updatedChapter)`, `EntityDetail(entity, state, events: List<EntityEventRef>, notes: List<NoteItem>)`, `ThreadItem(threadId,text,openedChapter,closedChapter,hanChuong,warnings)`, `ThreadsData(currentChapter, threads, warnings)`, `EventParticipant(name, importance)`, `StoryEvent(id,title,chapter,order,timeLabel,participants,status,body)`, `EventsData(events, currentChapter, draftChapter, note, warnings)`, `EventDetail(event, notes, unresolvedParticipants)`, `NoteItem(id,title,linkedCharacters,linkedChapters,linkedEvents,updated,body)`, `ArcItem(slug,title,meta,body)`, `BeatData(chapter, exists, meta, body)`, `OutlineChapter(chapter,title,status,hasFinal,hasDraft,beat,arcSlug)`, `OutlineData(arcs, chapters, planned, finalCount, total)`, `ChapterListItem(chapter,title,hasDraft,hasOfficial,status,words,hasReport,reportConclusion,pending)`, `ChaptersList(chapters,maxChapter,pending)`, `ChapterDetail(chapter,title,beat,draft,official,report,notes,pending)`, `ReportData(checked,conclusion,issues,warnings,contextSources)`, `PreviewPatch(patchId,group,path,description,diff,evidence,warnings)`, `FinalizePreviewData(chapter,summary,events,newThreads,closeThreads,milestones,patches,warnings,stateOnly,skipState)`, `CommitResult(chapter,chapterPath,applied,rejected,warnings,pending)`, `SearchResultItem(path,title,kind,snippet,score,isCanon)`, `ChatTurnItem(role,text,date)`, `ChatSession(id,title,created,updated,model,pinned,turns)`, `RunSummary`, `RunDetail`, `StorySettings`, `DoctorResult`, `WorldSaveRequest` — tất cả parse phòng thủ (giá trị thiếu → mặc định, không throw khi field optional null).
- `ApiException implements Exception`: `code`, `message` (tiếng Việt từ server), `status`; `toString() => message`.
- `SseEvent {final String event; final Map<String,dynamic> data;}`; `class SseConnection { Stream<SseEvent> get events; Future<void> cancel(); }` — `cancel()` đóng `http.Client` riêng của stream (client riêng cho mỗi stream) + cancel subscription nội bộ.
- `class ApiClient { ApiClient({required String baseUrl, required String token, http.Client Function()? clientFactory}); }`:
  - Generic: `Future<Map<String,dynamic>> getJson(String path, {Map<String,String>? query})`, `postJson(path, [body])`, `putJson`, `patchJson`, `deleteJson(path, {query})`; gửi `X-Novel-Token`; non-2xx → parse `{"error": {"code","message"}}` → throw `ApiException`; lỗi mạng → `ApiException("mat_ket_noi", "Không kết nối được server.", 0)`.
  - Typed (gọi generic, trả model): `health()`, `getLibrary()`, `createStory(name, premise)`, `getStory(slug)`, `updateStory(slug, name)`, `deleteStory(slug, confirm)`, `getWorld(slug, key)`, `putWorld(slug, key, {body, meta})`, `getEntities(slug, {type})`, `getEntity(slug, entitySlug)`, `createEntity(slug, data)`, `updateEntity(slug, entitySlug, data)`, `deleteEntity(slug, entitySlug)`, `getStates(slug)`, `putState(slug, name, values)`, `getStateDocs(slug)`, `getThreads(slug)`, `patchThread(slug, tid, {bool? closed, Object? hanChuong = _unset})`, `getEvents(slug)`, `getEvent(slug, id)`, `createEvent(slug, data)`, `updateEvent(slug, id, data)`, `deleteEvent(slug, id)`, `getNotes(slug, {character, chapter, event})`, `createNote(slug, data)`, `updateNote(slug, id, data)`, `deleteNote(slug, id)`, `getOutline(slug)`, `putArc(slug, arcSlug, {title, body, meta})`, `getBeats(slug, n)`, `putBeats(slug, n, {body, meta})`, `getChapters(slug)`, `getChapter(slug, n)`, `saveDraft(slug, n, {body, title})`, `getReport(slug, n)`, `commitFinalize(slug, n, {List<String> acceptPatchIds = const [], bool skipState = false, bool stateOnly = false})`, `getPending(slug, n)`, `search(slug, q, {limit = 10, includeNoncanon = true})`, `reindex(slug)`, `getChats(slug)`, `createChat(slug, {title})`, `getChat(slug, id)`, `updateChat(slug, id, {title, pinned})`, `deleteChat(slug, id)`, `aiSuggest(slug, kind, payload)`, `getRuns(slug)`, `getRun(slug, runId)`, `getAppSettings()`, `getStorySettings(slug)`, `getDoctor(slug)`.
  - Streaming (luôn gửi `Accept: text/event-stream`, POST JSON): `SseConnection streamSse(String method, String path, {Object? body})` parse SSE buffer qua các chunk (`\r\n\r\n`/`\n\n`), mỗi block đọc `event:` + `data:` (multi-line data nối `\n`), JSON decode data; `writeChapterStream(slug, n, {lookup, targetWords})`, `checkChapterStream(slug, n, {reader})`, `rewriteChapterStream(slug, n, {mode})`, `suggestBeatsStream(slug, n, {arc})`, `previewFinalizeStream(slug, n, {skipState})`, `stateOnlyStream(slug, n)`, `sendChatStream(slug, chatId, {text, pinned})`, `aiSuggestStream(slug, kind, payload)` — tất cả trả `SseConnection`.
  - SSE `error` event → emit `SseEvent('error', data)` để caller hiển thị; client không tự throw giữa stream.
- `theme.dart`: `ThemeData` Material 3 sáng, seed `Color(0xFF3B5BDB)`, `useMaterial3: true`, `visualDensity: VisualDensity.compact`, font mặc định; helper `InputDecorationTheme` viền mảnh.
- `app.dart`: `NovelHarnessApp extends ConsumerWidget` → `MaterialApp(title: 'Novel Harness', theme: appTheme, home: const ConnectionGate())` (ConnectionGate tạo ở Task 18; ở task này tạm `Scaffold(body: Center(child: Text('Novel Harness')))`, thay ở task 18).

**Steps:**
- [ ] 1. Tạo project Flutter trong `app/`, thêm deps (`flutter pub add flutter_riverpod http file_selector path`), sửa kích thước cửa sổ tối thiểu/khởi tạo trong runner Windows.
- [ ] 2. Viết `app/test/models_test.dart` (parse JSON mẫu cho từng model, thiếu field optional không lỗi) và `app/test/api_client_test.dart` dùng `http.BaseClient` giả trả `StreamedResponse` (chunk SSE bị cắt giữa dòng, nhiều event `delta`/`done`, `error`): kiểm tra header `X-Novel-Token` + `Accept: text/event-stream`; non-2xx shape `error.message` → `ApiException.message`; parse SSE đúng event/data; `cancel()` đóng client giả.
- [ ] 3. Chạy `C:\flutter\bin\flutter.bat test` trong `app\` → FAIL (model/client chưa có).
- [ ] 4. Cài đặt `models.dart`, `api_client.dart`, `theme.dart`; chạy `flutter analyze` + `flutter test` → PASS. Chạy `flutter build windows --debug` để xác nhận runner biên dịch (nếu môi trường build Windows khả dụng).
- [ ] 5. Commit: `git add app && git commit -m "feat(app): scaffold Flutter desktop app with typed API client and SSE"`.

### Task 18: Cấu hình app, vòng đời server, providers, kết nối + Cài đặt app

**Files:**
- Create: `app/lib/core/app_config.dart`, `app/lib/core/providers.dart`, `app/lib/core/widgets.dart`, `app/lib/features/connection/connection_gate.dart`, `app/lib/features/settings/app_settings_screen.dart`
- Modify: `app/lib/app.dart`, `app/lib/main.dart`
- Test: `app/test/app_config_test.dart`, `app/test/app_settings_test.dart`

**Interfaces:**
- `app_config.dart`:
  - `class AppPaths { AppPaths(this.home); factory AppPaths.defaults() }` — `home` = env `NOVEL_HARNESS_HOME` nếu có, ngược lại `%LOCALAPPDATA%\NovelHarness` (fallback `%USERPROFILE%\.novelharness`); `File get runtimeFile => home/runtime.json`; `File get configFile => home/app-config.json`; `File get serverLog => home/logs/server.log`; `Directory draftsDir` = `home/ui-drafts`.
  - `class AppConfig { String? libraryPath; String? manualBaseUrl; String? manualToken; String language; }` + `load(paths)`, `save(paths)` (ghi tmp + rename), `bool get useManual`.
  - `class RuntimeInfo { int port; String token; String library; }` + `RuntimeInfo? readRuntime(AppPaths)` (JSON hỏng → null).
  - `abstract class ProcessHandle { int get pid; Future<void> kill(); }`; `typedef ProcessStarter = Future<ProcessHandle> Function(String exe, List<String> args, {Map<String,String>? environment, String? workingDirectory, void Function(String line)? onOutput});` mặc định `io.Process.start` + pipe stdout/stderr vào `serverLog` và gọi `onOutput`.
  - `class ServerLauncher`:
    - ctor `ServerLauncher({required AppPaths paths, required ApiClient Function(String baseUrl, String token) apiFactory, Future<bool> Function(String baseUrl) healthCheck, ProcessStarter? starter, String Function()? tokenGenerator, Duration readyTimeout = const Duration(seconds: 15), Duration pollInterval = const Duration(milliseconds: 250)})`.
    - `Future<ApiClient> connect(AppConfig cfg)`: (1) nếu `cfg.useManual` → healthCheck(base) thật → trả `apiFactory(base, token)`; không ok → `ApiException('mat_ket_noi', 'Không kết nối được server thủ công...', 0)`. (2) đọc runtime; nếu có + health ok + (`cfg.libraryPath == null` hoặc `runtime.library` chuẩn hoá bằng `cfg.libraryPath`) → dùng. (3) spawn: library = `cfg.libraryPath ?? defaultLibrary` (`%USERPROFILE%\Documents\NovelHarness`), port 8765, token = tokenGenerator() (mặc định 32 byte base64url), exe = env `NOVEL_PYTHON` ?? `python`, args `['-m','novelharness','serve','--library',library,'--port','8765','--token',token]`, env `NOVEL_HARNESS_HOME=paths.home.path`, workingDirectory `paths.home.path`; lưu handle; poll healthCheck tới `readyTimeout`; thành công → `apiFactory('http://127.0.0.1:8765', token)`; thất bại → kill handle, throw `ApiException('mat_ket_noi', 'Không khởi động được server. Kiểm tra Python đã cài novelharness [server] chưa. Log: <serverLog>', 0)`.
    - `Future<void> dispose()`: nếu có handle đã spawn → `kill()` (mặc định gửi kill, chờ 2s, nếu còn chạy `taskkill /PID <pid> /T /F` qua `io.Process.run`); không kill server do người khác chạy.
- `providers.dart` (Riverpod):
  - `appPathsProvider = Provider<AppPaths>((ref) => AppPaths.defaults())` (test override với tmp dir).
  - `appConfigProvider = AsyncNotifierProvider<AppConfigNotifier, AppConfig>` (load từ file; `save(AppConfig)`).
  - `serverLauncherProvider = Provider<ServerLauncher>(...)`.
  - `class ServerHandle { final ApiClient api; final String baseUrl; final String token; final String? library; }`.
  - `serverHandleProvider = AsyncNotifierProvider<ServerNotifier, ServerHandle>`: `build()` load config → launcher.connect; `retry()` → ref.invalidateSelf/refresh; `restart({String? libraryPath, String? manualBaseUrl, String? manualToken, bool? useManual})` → cập nhật config (save), gọi `launcher.dispose()`, connect lại. Cần dispose launcher khi provider disposed.
  - `apiProvider = Provider<ApiClient>((ref) => ref.watch(serverHandleProvider).requireValue.api)` — màn hình dùng qua provider này; widget test override `serverHandleProvider` bằng `AsyncData` fake hoặc override `apiProvider`.
  - `storyNavProvider = StateProvider<StoryNavTarget?>((ref) => null)`; `enum StorySection { overview, world, characters, events, plot, chapters, state, notes, search, ai, history, settings }`; `class StoryNavTarget { final StorySection section; final Object? arg; final Map<String, Object?>? extra; }` (arg: slug/number/id/prefill map).
  - `UiDraftStore` (đặt trong `providers.dart` hoặc `app_config.dart`): đọc/ghi/xoá draft cục bộ `draftsDir/<story>/<key>.md` đồng bộ; provider `uiDraftStoreProvider`.
- `widgets.dart`: `showErrorSnack(BuildContext, Object error)` (lấy `ApiException.message` hoặc fallback tiếng Việt "Đã xảy ra lỗi."); `confirmDialog(context, {title, message, confirmLabel = 'Đồng ý', danger = false}) -> Future<bool>`; `ErrorRetryView`; `SectionCard`; `KeyValueRow`; `ChipLabel`.
- `ConnectionGate` (ConsumerStatefulWidget): watch `serverHandleProvider`; loading → spinner + "Đang kết nối server..."; error → màn lỗi tiếng Việt + nút "Thử lại" (refresh) và "Cài đặt kết nối" (mở AppSettingsScreen); data → `LibraryScreen` (Task 19 placeholder tạm) + banner mất kết nối: Timer.periodic 8s gọi `api.health()` (chỉ khi widget mounted; test override interval qua provider `healthPollIntervalProvider = Provider<Duration>(...8s)`); lỗi → hiển thị `MaterialBanner`/thanh trên cùng "Mất kết nối server" + nút "Thử lại" (kiểm tra lại health) / "Khởi động lại" (gọi `serverHandleProvider.notifier.restart()`), ẩn khi health ok. Trong `app.dart` dùng `WidgetsBindingObserver` + `didRequestAppExit` gọi `serverLauncher.dispose()` (chỉ child do app spawn) rồi `AppExitResponse.exit`.
- `AppSettingsScreen` (ConsumerStatefulWidget, route riêng từ Library/ConnectionGate): fields: thư mục thư viện (readonly TextField + nút "Chọn thư mục..." gọi `file_selector.getDirectoryPath`, test override qua provider `directoryPickerProvider`), công tắc "Dùng server thủ công" + fields URL/Token (hiện khi bật), dropdown Ngôn ngữ (chỉ `vi`), nút "Lưu & kết nối lại" (cập nhật config + `restart`), nút "Khởi động lại server" (restart giữ config), hiển thị runtime file path + trạng thái kết nối; lỗi SnackBar giữ nội dung form; thành công `Navigator.pop` + SnackBar "Đã lưu cấu hình."

**Steps:**
- [ ] 1. Viết `app/test/app_config_test.dart`: `AppConfig` load/save roundtrip (file thiếu → mặc định); `readRuntime` parse + file hỏng → null; `ServerLauncher` với fakes: manual server health ok được dùng và không spawn; manual health fail → ApiException; runtime có sẵn + library khớp → dùng không spawn; runtime library khác config → spawn; không runtime → spawn đúng args/env/token, health fail vài lần rồi ok → trả api; hết timeout → kill process + ApiException có log path; `dispose()` chỉ kill process đã spawn; token ngẫu nhiên không rỗng.
- [ ] 2. Viết `app/test/app_settings_test.dart`: pump `AppSettingsScreen` trong `ProviderScope` override `appConfigProvider`, `serverLauncherProvider`/fake notifier hoặc fake launcher: nhập thư mục qua picker giả, nhập URL/token thủ công, bật công tắc, bấm "Lưu & kết nối lại" → config lưu đúng + restart được gọi; launcher ném lỗi → SnackBar tiếng Việt, field vẫn giữ giá trị.
- [ ] 3. Chạy `flutter test` → FAIL.
- [ ] 4. Cài đặt `app_config.dart`, `providers.dart`, `widgets.dart`, `connection_gate.dart`, `app_settings_screen.dart`, cập nhật `app.dart`/`main.dart`. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add app config, server lifecycle and connection settings"`.

### Task 19: Màn Thư viện, tạo/đổi tên/xoá truyện, khung trang truyện, Tổng quan

**Files:**
- Create: `app/lib/features/library/library_screen.dart`, `app/lib/features/library/new_story_dialog.dart`, `app/lib/features/story/story_shell.dart`, `app/lib/features/story/overview_screen.dart`
- Modify: `app/lib/features/connection/connection_gate.dart` (data → LibraryScreen), `app/lib/features/settings/app_settings_screen.dart` (chọn folder truyện tạm thời không cần)
- Test: `app/test/support/fakes.dart` (fake API base + dữ liệu mẫu), `app/test/library_test.dart`, `app/test/story_shell_test.dart`

**Interfaces:**
- Provider dữ liệu: `libraryProvider = FutureProvider.autoDispose<List<StoryCard>>((ref) => ref.watch(apiProvider).getLibrary())`; `storyOverviewProvider = FutureProvider.autoDispose.family<StoryOverview, String>(...)`.
- `LibraryScreen`: AppBar "Novel Harness" + actions [IconButton Cài đặt → push AppSettingsScreen, FilledButton.icon "Tạo truyện"]; body: TextField tìm theo tên (lọc client, có `FocusNode`), `GridView` (maxCrossAxisExtent ~360) thẻ truyện: tên, premise tối đa 3 dòng ellipsis, hàng "Chương N" + "X nhân vật · Y sự kiện", "Cập nhật: <ngày>", warning icon nếu card.warnings; `onTap` → push `StoryShell(slug)`; `onSecondaryTapDown` (chuột phải) hoặc nút menu `⋮` → showMenu: Mở, Đổi tên, Xoá. Đổi tên dialog (prefill tên) → `updateStory` → invalidate library; Xoá dialog xác nhận (hiện tên + ghi chú "Truyện sẽ được chuyển vào thư mục .trash") → `deleteStory(slug, slug)` → invalidate; lỗi → SnackBar, dialog giữ nguyên. Rỗng → "Chưa có truyện nào" + nút tạo.
- `NewStoryDialog`: TextField tên (bắt buộc, tự trim), TextField premise (multiline, optional); submit → `createStory`; đang lưu disable; lỗi → hiển thị lỗi trong dialog (giữ nội dung); thành công → pop + invalidate library + push `StoryShell(slug)`.
- `StoryShell` (ConsumerStatefulWidget, nhận `slug`): watch `storyOverviewProvider(slug)`; layout Row: sidebar 230px (nút "← Thư viện" pop, tên truyện, danh sách nav đúng thứ tự spec: Tổng quan/Thế giới, Nhân vật, Mốc sự kiện, Cốt truyện, Chương, Mối dây & trạng thái, Ghi chú, Tìm kiếm, AI, Lịch sử, Cài đặt truyện) + Expanded content. State chọn mục cục bộ khởi tạo từ `storyNavProvider`; lắng nghe `storyNavProvider` (ref.listen) để đổi mục + arg; item "Tổng quan/Thế giới" mở `WorldScreen` (tab Tổng quan nằm trong màn Thế giới hoặc tách: nav có 11 mục, "Tổng quan/Thế giới" là 1 mục duy nhất với 2 tab Tổng quan + 4 tab thiết lập? Spec liệt kê 1 mục "Tổng quan/Thế giới" và mục 8.2 mục 1 là Thiết lập thế giới + mục Tổng quan riêng trước đó: **chốt**: sidebar có mục "Tổng quan" (OverviewScreen) và mục "Thế giới" (WorldScreen) tách riêng — 12 mục, vẫn phủ đủ danh sách spec). Các mục chưa làm (characters/events/plot/chapters/state/notes/search/ai/history/settings) hiển thị placeholder `_ComingSoon(title)` sẽ thay ở khối 4–5. Banner pending nếu `overview.pending.isNotEmpty`: "Có state chưa áp cho chương ...: <nút Bổ sung (chuyển sang Chương)>". Phím tắt Ctrl+F toàn khung → chuyển Search (khi có ở Task 29, trước đó no-op an toàn).
- `OverviewScreen(slug)`: watch overview + `notesProvider` (lấy 5 note mới nhất qua `api.getNotes(slug)`); grid/cột thẻ: "Chương mới nhất" (Chương N hoặc "Chưa có"), "Tiến độ" (số chương chính thức / max_chapter nếu có từ chapters list — gọi `getChapters`), "Nhân vật", "Sự kiện", "Ghi chú", "State chờ" (pending count); danh sách "Ghi chú gần đây" (tap → điều hướng notes); nút truy cập nhanh: Mở chương, Mốc sự kiện, Mối dây & trạng thái, Tìm kiếm (set `storyNavProvider`).
- Test fake: `test/support/fakes.dart` tạo `FakeApi implements ApiClient` (extends ApiClient với baseUrl dummy, override method cần; hoặc cung cấp `FakeServer` giữ dữ liệu trong bộ nhớ: stories, overview, world, entities, events, notes, outline, chapters, chats — đủ dùng lại cho các khối sau; method chưa hỗ trợ throw UnimplementedError).

**Steps:**
- [ ] 1. Viết `test/library_test.dart`: hiển thị danh sách từ fake; gõ ô tìm lọc theo tên; mở dialog tạo, nhập tên + premise → gọi `createStory` đúng args và điều hướng sang `StoryShell`; tạo lỗi → lỗi hiển thị trong dialog, chữ còn nguyên; menu đổi tên → `updateStory` + refresh; xoá → confirm gọi `deleteStory(slug, slug)`, huỷ không gọi. Viết `test/story_shell_test.dart`: sidebar có đủ mục; bấm từng mục placeholder đổi tiêu đề; bấm "← Thư viện" pop; overview hiển thị số liệu + recent notes + banner pending khi có; nút nhanh set nav.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt các màn/provider + nối `ConnectionGate`.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add library screen, story shell and overview"`.

### Task 20: Màn Thiết lập thế giới + widget editor Markdown

**Files:**
- Create: `app/lib/core/markdown.dart` (`MarkdownPreview` widget + `MarkdownEditor` widget), `app/lib/features/world/world_screen.dart`
- Modify: `app/lib/features/story/story_shell.dart` (thay placeholder World), `app/lib/core/providers.dart` (nếu thêm provider)
- Test: `app/test/markdown_editor_test.dart`, `app/test/world_test.dart`

**Interfaces:**
- `MarkdownPreview(text: String, {Key? key})`: renderer nhẹ thuần Dart: headings `#`..`###` (kích thước giảm dần, bold), đoạn văn, danh sách `- ` / `* ` / `1. ` (bullet/number), `**bold**`, `*italic*`, dòng trống ngăn khối; không cần HTML; chữ chọn được (`SelectableText.rich`).
- `MarkdownEditor` (StatefulWidget): props `initialText`, `onSave: Future<void> Function(String text)`, `onLocalDraft: void Function(String text)?` (gọi sau 2s kể từ lần sửa cuối khi dirty — không gọi server), `label`, `minLines = 14`, `dirtyLabel = 'Có thay đổi chưa lưu'`; nội bộ: `TextEditingController`, `_dirty`, `Timer? _autosaveTimer`; Ctrl+S (Shortcuts/Actions) → gọi `_save()`; nút "Lưu" ngoài cùng có thể qua controller hay `GlobalKey<MarkdownEditorState>`: **chốt** expose `MarkdownEditorController` (ChangeNotifier) với `text`, `isDirty`, `setText(String, {bool markDirty = true})`, `markSaved()`; `onSave` được gọi khi Ctrl+S hoặc cha gọi `controller.text`; `MarkdownEditor` hiện badge "Có thay đổi chưa lưu" khi dirty; `enabled`; sau `onSave` thành công cha gọi `markSaved()`, lỗi giữ dirty + text.
- `WorldScreen(slug)`: `DefaultTabController(length: 4)` tabs `Premise`, `Thế giới`, `Văn phong`, `Quy tắc` (key `premise/world/style/rules`); mỗi tab `WorldKeyEditor` (StatefulWidget, `AutomaticKeepAliveClientMixin` để giữ state giữa tab): watch `worldDocProvider(family (slug,key))`; khởi tạo `MarkdownEditorController` từ `doc` + `UiDraftStore.read(slug, 'world-$key')` — nếu có draft cục bộ khác server → banner "Có nháp chưa lưu" nút "Khôi phục"/"Bỏ qua"; header nút "Xem trước" toggle (hiện `MarkdownPreview` cạnh/bên dưới editor), nút "Lưu"; lưu → `putWorld(slug, key, body, meta)` (với key `style`: meta gồm `banned_words` từ chip; key khác chỉ body, server giữ meta cũ) → invalidate `worldDocProvider`, xoá draft cục bộ, SnackBar "Đã lưu"; lỗi → SnackBar giữ nội dung + dirty. Tab Văn phong: section `banned_words`: chips (mỗi chip có nút x) + TextField thêm từ (Enter/thêm) — thay đổi đánh dấu dirty của editor style. Chặn rời màn khi còn tab dirty: dùng `PopScope(canPop: !anyDirty)` + dialog "Còn nội dung chưa lưu. Rời màn?" (Lưu tất cả? đơn giản: "Rời đi" / "Ở lại"); sidebar StoryShell cũng cần cảnh báo: dùng callback `onDirtyChanged`? **Chốt**: `WorldScreen` tự quản lý `PopScope` cho route; với chuyển mục trong sidebar, StoryShell kiểm tra `worldDirtyProvider(slug)` (StateProvider<bool> set bởi WorldScreen khi còn dirty) trước khi đổi mục → hiện dialog xác nhận rời bỏ tương tự, nếu đồng ý reset dirty + đổi mục.
- `worldDocProvider = FutureProvider.autoDispose.family<WorldDoc, ({String slug, String key})>`.

**Steps:**
- [ ] 1. Viết `test/markdown_editor_test.dart`: `MarkdownPreview` render heading/paragraph/list/bold (tìm text); `MarkdownEditor` gõ → hiện badge dirty; Ctrl+S gọi `onSave` với text mới; sau 2s im lặng gọi `onLocalDraft` (dùng `tester.pump(Duration(seconds:2))`), gõ tiếp reset timer; `onSave` ném lỗi → vẫn dirty. Viết `test/world_test.dart`: render 4 tab với dữ liệu fake; sửa tab Premise → Lưu gọi `putWorld` đúng `{body}`; Ctrl+S hoạt động; lỗi lưu → SnackBar + text còn; tab Văn phong thêm/xoá chip `banned_words` → payload meta `banned_words` đúng; bật Xem trước thấy nội dung render; rời tab/mục khi dirty hiện dialog xác nhận; có draft cục bộ → banner khôi phục đưa text vào editor.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt `markdown.dart`, `world_screen.dart`, nối vào StoryShell.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit + push khối 3: `git add app && git commit -m "feat(app): add world setup editor with markdown editing and preview" && git push origin main`.

---

## Khối 4 — Flutter nhân vật, sự kiện, ghi chú, cốt truyện

### Task 21: Nhân vật + thực thể khác

**Files:**
- Create: `app/lib/features/characters/characters_screen.dart`, `app/lib/features/characters/character_detail.dart`, `app/lib/features/world/other_entities_pane.dart`, `app/lib/core/format.dart` (nhãn tiếng Việt cho importance/status/kind + màu chip)
- Modify: `app/lib/features/story/story_shell.dart` (thay placeholder Characters), `app/lib/features/world/world_screen.dart` (thêm hàng chọn "Thiết lập | Địa điểm | Vật phẩm | Phe phái"), `app/lib/core/providers.dart` (nếu cần)
- Test: `app/test/characters_test.dart`, `app/test/other_entities_test.dart`

**Interfaces:**
- Providers: `entitiesProvider = FutureProvider.autoDispose.family<List<EntityRecord>, ({String slug, String? type})>`; `entityDetailProvider = FutureProvider.autoDispose.family<EntityDetail, ({String slug, String entitySlug})>`; `statesProvider(slug)`.
- `format.dart`: `Map<String,String> importanceLabel = {'main':'Chính','supporting':'Phụ','mentioned':'Nhắc đến'}`; màu chip (main primary, supporting secondary, mentioned outline); `String entityTypeLabel(type)`; `String entityStatusLabel(status)` (alive→"Còn sống", dead→"Đã chết", draft→"Nháp", archived→"Lưu trữ", khác giữ nguyên); `String sectionLabel`, `String resultKindLabel(kind, path)` (dùng lại cho Search Task 29).
- `CharactersScreen(slug)`: Row 2 pane: trái (~300px): TextField tìm theo tên/alias (local), hàng FilterChip trạng thái ("Tất cả" + các status có trong dữ liệu), nút "Thêm nhân vật" và "AI gợi ý nhân vật"; danh sách `entityDetail` không cần — item từ `entitiesProvider(type: 'character')` hiển thị tên + description ngắn + chip status. Chọn item → chi tiết; chọn theo `storyNavProvider.arg` nếu có (slug).
- `CharacterDetail(slug, entitySlug?, onCreated)`: nếu `entitySlug == null` → form tạo mới (rỗng, có nút "Lưu nhân vật" → POST `/entities` type character; thành công chọn mới; lỗi SnackBar giữ form); nếu có → watch `entityDetailProvider`. Form meta: `name` (bắt buộc), `aliases` (TextField nhập cách nhau dấu phẩy → list, hiển thị chip), `status` DropdownButtonFormField (alive/draft/archived/dead + giá trị hiện có nếu lạ), `description` (multiline 2 dòng), `tinh_cach` (TextField), `dac_diem` (chips thêm/xoá như banned_words), `body` (`MarkdownEditor` + controller + nút "Lưu hồ sơ" hoặc Ctrl+S → PUT entity với đủ field; dirty guard khi đổi nhân vật). Panel "Trạng thái hiện tại": 6 TextField (`STATE_FIELDS` đúng tên tiếng Việt: Vị trí, Tình trạng, Đang giữ, Quan hệ, Mục tiêu, Thông tin đã biết) khởi tạo từ `detail.state?.fields ?? '—'` + `updated_chapter`; nút "Lưu trạng thái" → `putState(slug, name, values)` → invalidate `entityDetailProvider` + `statesProvider` + SnackBar; panel "Quan hệ": hiển thị giá trị trường `Quan hệ` + danh sách `detail.notes` (chip/tile bấm mở note qua `storyNavProvider = StoryNavTarget(section: notes, arg: note.id)`). Panel "Sự kiện tham gia": list `detail.events` (title, chapter badge, importance chip màu) bấm mở event (nav section events arg id). Panel "Ghi chú liên quan": `detail.notes` (title, updated). Nút "Xoá nhân vật" → confirm dialog (nêu rõ chuyển file vào trash + xoá mục state) → `deleteEntity`; cảnh báo `warnings` trả về hiển thị SnackBar/dialog sau xoá; thành công chọn item kế tiếp/rỗng, invalidate danh sách + states.
- AI gợi ý nhân vật: nút → gọi `aiSuggestStream(slug, 'character', {'instruction': ...})` (có thể mở dialog nhập gợi ý ngắn trước) hiện progress; khi nhận `done` → mở `CharacterDetail` ở chế độ tạo mới với form prefill từ `draft` (name, aliases, status draft, description, tinh_cach, dac_diem, body) + banner "Đề xuất AI — chưa lưu"; **chưa gọi POST** cho tới khi người dùng bấm "Lưu nhân vật"; huỷ → không tạo gì. Lỗi stream → SnackBar.
- `OtherEntitiesPane(slug, type)` trong `WorldScreen`: chọn tab `Địa điểm/Vật phẩm/Phe phái` → pane danh sách + form chi tiết dùng chung (name, aliases, status, description, body MarkdownEditor); create/update/delete qua API tương ứng; không có tinh_cach/state/events panel; xoá confirm; lỗi giữ form. Nút "Thêm <loại>".
- Fake API bổ sung method entities/states/events/notes tương ứng.

**Steps:**
- [ ] 1. Viết `test/characters_test.dart`: danh sách render + tìm kiếm + lọc trạng thái; chọn nhân vật hiện form đầy đủ (tinh_cach, dac_diem, body, state 6 trường, quan hệ, events importance, notes); sửa + Lưu gửi PUT đúng payload (aliases list, dac_diem list, tinh_cach); lưu state gửi PUT `/states/{name}` đủ 6 field; tạo mới gửi POST type character, lỗi giữ form; xoá cần confirm, hiển thị warnings; AI gợi ý điền sẵn form nhưng không gọi POST trước khi bấm Lưu, huỷ không tạo; link note/event đặt `storyNavProvider`. Viết `test/other_entities_test.dart`: tab địa điểm list + tạo/sửa/xoá gọi API type location; không hiện panel state.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt các file trên.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add character profiles and other entity management"`.

### Task 22: Mốc sự kiện (timeline + chi tiết + AI đề xuất)

**Files:**
- Create: `app/lib/features/events/events_screen.dart`, `app/lib/features/events/event_form.dart`
- Modify: `app/lib/features/story/story_shell.dart`
- Test: `app/test/events_test.dart`

**Interfaces:**
- Providers: `eventsProvider = FutureProvider.autoDispose.family<EventsData, String>`; `eventDetailProvider = family<EventDetail, ({String slug, String eventId})>`; `charactersForPickerProvider(slug)` (dùng `entitiesProvider(type:'character')`).
- `EventsScreen(slug)`: nút "Thêm sự kiện", nút "AI đề xuất từ chương" (dialog chọn chương int + ghi chú optional → `aiSuggestStream(slug, 'event', {'chapter': n, 'instruction': ...})` → prefill `EventForm` mới với banner "Đề xuất AI — chưa lưu", chỉ POST khi bấm "Tạo", huỷ không tạo). Timeline: Column scroll; duyệt `events` theo thứ tự server; chèn vạch `Divider` + nhãn "Vị trí hiện tại: chương N" (và `position.note` nếu có) trước sự kiện đầu tiên có `chapter == null || chapter > N` (nếu không có thì cuối danh sách; N=0 → vạch ở đầu); mỗi item: badge `Chương X` (hoặc "Chưa gắn chương"), title, `time_label`, chips nhân vật chính (`importance == 'main'`, màu), badge "Nháp" nếu status draft; tap → panel chi tiết bên phải (hoặc dưới nếu hẹp): title, badge chương/label, `MarkdownPreview(body)`, danh sách participants với chip mức quan trọng + nút mở hồ sơ (nếu tên không khớp character nào → chip cảnh báo "chưa có hồ sơ"), notes liên quan (nút mở note), nút Sửa/Xoá (confirm); `unresolved_participants` từ detail dùng để cảnh báo. Chọn theo `storyNavProvider.arg` (event id) nếu có.
- `EventForm`: fields title (bắt buộc), chapter (Dropdown `Không gắn chương` + 1..max(maxChapter, current+? dùng danh sách chương từ `chaptersProvider` + 0..current+3? **chốt**: TextField số nguyên cho phép trống = null, validate ≥1), order (int, mặc định 0; hiển thị trong "Tùy chọn nâng cao" hoặc luôn hiện), time_label, status Dropdown (canon/draft, mặc định canon khi tạo tay), body MarkdownEditor; participants editor: danh sách dòng [name Autocomplete/TextField gợi ý từ characters + quyền gõ tự do, Dropdown importance 3 mức, nút xoá], nút "+ Thêm nhân vật"; submit → `createEvent`/`updateEvent` với payload `{title, chapter, order, time_label, participants:[{name, importance}], status, body}`; lỗi giữ form; thành công invalidate events/eventDetail/characters detail, chọn event mới. Xoá → confirm → `deleteEvent` → refresh + bỏ chọn.
- Fake API: methods events CRUD.

**Steps:**
- [ ] 1. Viết `test/events_test.dart`: timeline render đúng thứ tự và vạch vị trí (kể cả chú thích nháp mới hơn); item draft có badge Nháp; mở chi tiết thấy participants + importance chips + unresolved warning; sửa importance participants + Lưu gửi PUT đúng list; tạo sự kiện gửi POST đủ field (chapter null khi trống); xoá cần confirm; AI đề xuất: stream trả draft → form prefill, không POST trước khi bấm Tạo; huỷ không POST; lỗi API hiện SnackBar giữ form.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt các file trên.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add event timeline, event form and AI event suggestions"`.

### Task 23: Ghi chú

**Files:**
- Create: `app/lib/features/notes/notes_screen.dart`, `app/lib/features/notes/note_editor.dart`
- Modify: `app/lib/features/story/story_shell.dart`
- Test: `app/test/notes_test.dart`

**Interfaces:**
- Providers: `notesProvider = FutureProvider.autoDispose.family<List<NoteItem>, ({String slug, String? character, int? chapter, String? event})>`.
- `NotesScreen(slug)`: 2 pane: trái danh sách notes + nút "Thêm ghi chú" + bộ lọc theo liên kết (dropdown "Liên kết: Tất cả / Nhân vật / Chương / Sự kiện" + chọn giá trị tương ứng — hoặc chip lọc; gọi `api.getNotes` với tham số); tìm kiếm tiêu đề local. Chọn note theo `storyNavProvider.arg` (note id) hoặc filter theo `extra` khi mở từ màn khác (vd từ nhân vật: `arg: null, extra: {'character': name}` → bật lọc character). Phải: `NoteEditor`. Click note → editor.
- `NoteEditor(slug, note?, onSaved)`: title (bắt buộc), `MarkdownEditor` body, sửa local; chip pickers: "Nhân vật" (multi-select từ characters), "Chương" (multi-select từ chapters list), "Sự kiện" (multi-select từ events) — mỗi picker mở dialog checkbox list, chip hiển thị có nút x; `updated` hiển thị (readonly); nút "Lưu" (Ctrl+S) → `createNote`/`updateNote` payload `{title, body, linked_characters, linked_chapters, linked_events}`; lỗi SnackBar giữ form; thành công invalidate notes + màn liên quan (entity/event/chapter detail provider) và chọn note; nút "Xoá ghi chú" confirm → `deleteNote` → chọn ghi chú kế/rỗng. Tạo mới: `note == null`, nút "Tạo ghi chú".
- Hỗ trợ prefill từ chat (Task 30): `storyNavProvider` extra `{'prefillBody': ..., 'prefillTitle': ...}` khi vào section notes → mở editor tạo mới với body/title điền sẵn, **không tự lưu** cho tới khi bấm Lưu.

**Steps:**
- [ ] 1. Viết `test/notes_test.dart`: list + lọc theo request (fake assert query params); mở note từ nav arg; sửa title/body + chọn link chips → PUT payload đúng mảng `linked_*`; tạo mới → POST; lỗi giữ form; xoá cần confirm → DELETE; prefill từ extra điền sẵn editor nhưng không gọi create trước khi Lưu.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt `notes_screen.dart`, `note_editor.dart`, nối StoryShell.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add notes list, editor and link pickers"`.

### Task 24: Cốt truyện (arc → beat, gợi ý beat stream)

**Files:**
- Create: `app/lib/features/plot/plot_screen.dart`, `app/lib/features/plot/beat_editor.dart`, `app/lib/features/plot/arc_editor.dart`
- Modify: `app/lib/features/story/story_shell.dart`
- Test: `app/test/plot_test.dart`

**Interfaces:**
- Provider: `outlineProvider = FutureProvider.autoDispose.family<OutlineData, String>`.
- `PlotScreen(slug)`: Row 2 pane: trái (rộng ~360): tiêu đề "Cốt truyện" + tiến độ "Beat đã lên: planned · Đã chốt: final / total"; danh sách cây: mỗi arc (`arcs`) là `ExpansionTile` (title `arc.title`, subtitle `slug`) chứa các chapter có `arcSlug == arc.slug` (tile "Chương N — title", chip trạng thái Chưa có beat / Đã lên beat / Đã chốt); nhóm "Chưa gán arc" cho chapter còn lại; nút "Thêm arc" (dialog slug + title → `putArc`). Chọn arc → `ArcEditor` bên phải (title + body MarkdownEditor + "Lưu arc" → `putArc(slug, arc.slug, {title, body, meta: arc.meta})`; tạo mới: slug người dùng nhập, validate hiển thị lỗi server). Chọn chapter → `BeatEditor`. Chọn theo `storyNavProvider.arg` (`int` chapter hoặc `'arc:...'` slug).
- `BeatEditor(slug, chapter, onOpenChapter?)`: watch `beatsProvider(family (slug, chapter))`; meta fields: title TextField, pov TextField, target_words TextField số (>0), entities chips (gợi ý từ characters, gõ tự do), status Dropdown `planned/final`; body `MarkdownEditor`; nút "Lưu beat" → `putBeats(slug, n, {body, meta: {...meta, title, pov, target_words, entities, status}})`. Nút "Gợi ý beat" → `suggestBeatsStream(slug, n, arc: int?)`: hiện vùng preview stream text + progress + nút "Huỷ" (cancel) ; khi `done`: hiện text đề xuất + nút "Dùng làm beat" (copy vào editor body, đánh dấu dirty — **không tự lưu**) và "Đóng"; **không gọi putBeats khi chưa bấm Lưu beat**. `suggestBeatsStream` payload `{arc}` (arc từ dropdown arc hiện có hoặc null).
- Khi lưu beat thành công invalidate outline + beats + chapters list; nếu chapter chưa có câu chuyện (chapters list tăng), progress cập nhật.

**Steps:**
- [ ] 1. Viết `test/plot_test.dart`: cây arc + chapter + progress render đúng; thêm/sửa arc gửi `putArc` payload; chọn chapter hiện beat meta (title/pov/target/entities/status) + body; sửa + Lưu beat gửi `putBeats` đúng meta; "Gợi ý beat" stream text dần vào preview, không gọi `putBeats`; bấm "Dùng làm beat" rồi "Lưu beat" mới gọi; huỷ stream không gọi gì; lỗi lưu giữ form.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt các file trên.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit + push khối 4: `git add app && git commit -m "feat(app): add plot screen with arc and beat editing and beat suggestions" && git push origin main`.

---

## Khối 5 — Flutter chương, kiểm tra, finalize, trạng thái, tìm kiếm, AI, lịch sử, cài đặt

### Task 25: Danh sách chương + màn chương + Viết chương streaming

**Files:**
- Create: `app/lib/features/chapters/chapters_screen.dart`, `app/lib/features/chapters/chapter_screen.dart`, `app/lib/features/chapters/write_chapter_dialog.dart`
- Modify: `app/lib/features/story/story_shell.dart`, `app/lib/core/providers.dart` (nếu cần `pendingProvider`)
- Test: `app/test/chapters_test.dart`, `app/test/chapter_write_test.dart`

**Interfaces:**
- Providers: `chaptersProvider = FutureProvider.autoDispose.family<ChaptersList, String>`; `chapterDetailProvider = FutureProvider.autoDispose.family<ChapterDetail, ({String slug, int chapter})>`.
- `ChaptersScreen(slug)`: nút refresh; nếu `pending` không rỗng → banner "Có state chưa áp: chương ..." + nút "Bổ sung state còn thiếu" (mở dialog chọn chương pending → mở `FinalizeReviewDialog` state-only của Task 27; ở task này nút điều hướng tới màn State hoặc hook callback sẵn `onOpenPending(n)` được nối ở Task 27/28). Danh sách `chapters` (server đã trả 1..N): mỗi tile "Chương N — title", chip trạng thái (`Chưa có nháp`/`Nháp`/`Chính thức`), số từ, chip kết luận report (`ỔN` xanh / `CẦN SỬA` cam) nếu có, badge "State chờ" nếu pending; tap → `ChapterScreen(slug, n)` (route riêng hoặc thay content trong StoryShell; **chốt**: push `MaterialPageRoute` vì màn chương có tab riêng + nút back; sau khi back refresh chapters). `max_chapter == 0` → empty state hướng dẫn sang Cốt truyện tạo beat chương 1 (nút chuyển nav plot).
- `ChapterScreen(slug, n, {int initialTab = 0})`: `DefaultTabController` 3 tab `Nháp`, `Chính thức`, `Kiểm tra`; header: "Chương N — title", chip trạng thái, nút "Viết chương" (mở `WriteChapterDialog`), nút "Chốt chương" (Task 27; tạm ẩn/placeholder), nút "Viết lại..." nằm trong tab Kiểm tra (Task 26). Banner pending nếu `detail.pending` không rỗng. `notes` liên quan hiển thị ở cuối tab Nháp/Chính thức dạng chip mở note (nav notes arg id — đóng ChapterScreen trước khi set nav hoặc push NotesScreen? **chốt**: dùng `Navigator.maybePop` rồi set `storyNavProvider`).
  - Tab Nháp: `MarkdownEditor` (controller khởi tạo từ `detail.draft?.body ?? ''`), nút "Lưu nháp" (và Ctrl+S) → `saveDraft(slug, n, body: text, title: detail.draft?.meta['title'] ?? beat title)`; `onLocalDraft` lưu `UiDraftStore(slug, 'chapter-$n-draft')`; có draft cục bộ khác server → banner khôi phục/bỏ qua; lưu xong `markSaved`, invalidate chapter detail + chapters list, SnackBar "Đã lưu nháp"; lỗi giữ nội dung + dirty. Nếu chưa có draft → editor rỗng + hướng dẫn bấm "Viết chương" hoặc tự viết rồi Lưu.
  - Tab Chính thức: nếu `detail.official == null` → "Chương chưa được chốt."; ngược lại hiển thị meta (title, finalized, words) + `MarkdownPreview(official.body)` read-only (SelectableText).
  - Tab Kiểm tra: Task 26 (placeholder ở task này).
- `WriteChapterDialog`: radio `lookup`: `auto` ("Tự động tra cứu", mặc định) / `off`; TextField `target_words` (tuỷ chọn, số > 0, trống = dùng beat); nút "Bắt đầu viết" → gọi callback `onStart(lookup, targetWords)`. **Luồng viết trong ChapterScreen**: đóng dialog, đưa editor Tab Nháp về trạng thái streaming: xoá nội dung cũ? **chốt**: hiển thị text stream trong editor (thay text hiện tại khi bắt đầu), badge "Đang viết — chưa lưu" + nút "Huỷ" (gọi `connection.cancel()`); mỗi event `delta` append `data['text']`; `progress` hiện dòng trạng thái; khi `done`: dùng payload (warnings + sources) → tải lại chapter detail (nội dung draft server đã ghi) thay editor, `markSaved`, invalidate chapters, hiện panel kết quả: cảnh báo (nếu có) + "Nguồn đã dùng" (list sources) + finish_reason/truncated; `error` → SnackBar lỗi tiếng Việt, **không tự lưu**, giữ nguyên text đang có trong editor với badge "chưa lưu" (nếu trước đó chưa có gì thì để trống?) — **chốt**: khôi phục nội dung draft cũ trong editor (tải lại detail) sau khi báo lỗi; **huỷ giữa chừng**: dừng nhận event, giữ phần đã stream trong editor + badge "chưa lưu (đã huỷ)" + **không** gọi `saveDraft`, server draft cũ không đổi; người dùng có thể bấm "Lưu nháp" nếu muốn giữ. Chặn đóng màn khi đang stream (confirm huỷ trước).
- API client: `writeChapterStream` trả `SseConnection`; test dùng fake stream phát các event theo kịch bản.

**Steps:**
- [ ] 1. Viết `test/chapters_test.dart`: danh sách trạng thái + words + report chip + pending badge; rỗng → hướng dẫn sang plot; tap mở ChapterScreen; tab Chính thức null → thông báo, có dữ liệu → render read-only; lưu nháp gọi `saveDraft` đúng payload + refresh; lỗi lưu giữ text; draft cục bộ hiện banner khôi phục.
- [ ] 2. Viết `test/chapter_write_test.dart`: mở dialog chọn lookup off + target_words → gọi stream đúng tham số; stream phát delta "Xin" " chào" → editor hiện "Xin chào" + badge đang viết/chưa lưu; `done` → gọi refresh detail, hiện warnings + sources, badge dirty tắt; `error` → SnackBar, không gọi saveDraft, tải lại draft cũ; bấm Huỷ trước khi done → `connection.cancel()` được gọi, text đã stream vẫn trong editor với nhãn "chưa lưu", **không** gọi `saveDraft`; sau huỷ có thể sửa + Lưu nháp thủ công.
- [ ] 3. Chạy `flutter test` → FAIL.
- [ ] 4. Cài đặt các file trên; nối StoryShell.
- [ ] 5. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 6. Commit: `git add app && git commit -m "feat(app): add chapter list, chapter tabs and streaming chapter writing"`.

### Task 26: Kiểm tra chương, báo cáo lỗi, viết lại

**Files:**
- Create: `app/lib/features/chapters/check_tab.dart`
- Modify: `app/lib/features/chapters/chapter_screen.dart`
- Test: `app/test/chapter_check_test.dart`

**Interfaces:**
- `CheckTab(slug, chapter, detail)`: dùng `report = detail.report`; phần điều khiển: CheckboxListTile "Đọc như độc giả" (state cục bộ mặc định false); FilledButton "Chạy kiểm tra" → `checkChapterStream(slug, n, reader: value)`, hiện progress + nút Huỷ (huỷ connection, không tự làm gì thêm, giữ report cũ); `done` → invalidate chapterDetailProvider + chaptersProvider, render report mới từ payload (`conclusion`, `issues`, `warnings`, `context_sources`); `error` → SnackBar, giữ report cũ. Nút "Viết lại theo lỗi" gọi `rewriteChapterStream(slug, n, mode: 'errors')`, nút "Viết lại cưỡng bức" (confirm nhẹ: "Viết lại toàn bộ nháp dù có lỗi hay không?") gọi `mode: 'force'`; trong lúc stream hiện text stream trong khung riêng/khu vực "Đang viết lại..." + nút Huỷ; `done`: nếu `rewritten == true` → invalidate detail/chapters, chuyển về Tab Nháp (TabController.animateTo(0)) + SnackBar "Đã viết lại bản nháp." (nếu có warnings hiện trong SnackBar/panel); `rewritten == false` → SnackBar info warnings; huỷ giữa chừng → không refresh, không tự lưu, nháp cũ giữ nguyên (text stream bỏ đi hoặc giữ trong preview có nhãn chưa lưu — **chốt**: giữ trong khung preview với nhãn "chưa lưu (đã huỷ)" và nút "Bỏ"), **không** gọi saveDraft; lỗi stream → SnackBar giữ nguyên. Khoá nút trong lúc đang chạy (không gửi chồng request).
- Hiển thị report: tổng kết badge `ỔN`/`CẦN SỬA` + `checked`; 3 nhóm "Lỗi code" (`source == "code"`), "Lỗi model" (`source == "model"`), "Lỗi độc giả" (`source == "reader"`), nhóm rỗng ghi "(không có)"; mỗi issue: message, excerpt (monospace, trích đoạn), suggestion; mục "Cảnh báo" (report.warnings, gồm cả cảnh báo bỏ qua model nếu có); mục "Nguồn ngữ cảnh" (contextSources). Report null → "Chưa có báo cáo kiểm tra." + gợi ý chạy.
- Lưu ý: endpoint `write` không auto-check nên chỉ report cũ (nếu từng chạy) mới hiện; sau check mới cập nhật.

**Steps:**
- [ ] 1. Viết `test/chapter_check_test.dart`: render report nhóm đúng theo source (issue code/model/reader nằm đúng mục), warnings + context sources; chưa có report → thông báo; bật checkbox reader rồi Chạy kiểm tra → stream nhận `reader:true`, done cập nhật report + refresh; lỗi stream → SnackBar, report cũ còn; "Viết lại theo lỗi" gửi `mode: errors`, done `rewritten: true` chuyển Tab Nháp + refresh; "Viết lại cưỡng bức" có confirm rồi gửi `mode: force`; `rewritten:false` hiện thông báo không lỗi; huỷ stream không gọi refresh/lưu; bấm nút khi đang chạy không gửi request thứ hai.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt `check_tab.dart` + nối tab Kiểm tra.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add chapter check report and rewrite controls"`.

### Task 27: Luồng chốt chương hai pha (preview → duyệt từng patch → commit)

**Files:**
- Create: `app/lib/features/chapters/finalize_review_dialog.dart`, `app/lib/features/chapters/diff_view.dart`
- Modify: `app/lib/features/chapters/chapter_screen.dart`, `app/lib/features/chapters/chapters_screen.dart`, `app/lib/features/story/story_shell.dart` (banner pending mở dialog)
- Test: `app/test/finalize_test.dart`

**Interfaces:**
- `DiffView(diff: String)`: parse unified diff (dòng `+` xanh nền nhạt, `-` đỏ, `@@` xanh lam, còn lại xám); monospace, cuộn ngang; test bằng widget text/color key (`Key('diff-add')`, `Key('diff-del')`).
- `Future<CommitResult?> showFinalizeFlow(BuildContext, {required String slug, required int chapter, bool stateOnly = false, bool skipState = false, required ApiClient api, required WidgetRef ref})` (hoặc widget `FinalizeReviewDialog` được push bằng `showDialog`/`showGeneralDialog` full-screen ~900×700):
  1. Mở dialog loading "Đang chuẩn bị xem trước..." + gọi `previewFinalizeStream(skipState)` hoặc `stateOnlyStream`; thu progress (hiện message) + `done` (payload `FinalizePreviewData`) + `error` (hiện lỗi + nút Đóng/Thử lại; **chưa ghi gì**). Huỷ giữa preview → cancel + đóng, không ghi gì.
  2. Màn duyệt: tiêu đề "Chốt chương N" (+ nhãn "Bổ sung state" nếu stateOnly, "Chốt nhanh (bỏ qua state)" nếu skipState); tóm tắt preview (summary/events/... nếu có — hiển thị ngắn trong ExpansionTile); warnings của preview; danh sách patch: mỗi patch card có `CheckboxListTile` (key `Key('accept-${patch.patch_id}')`, mặc định checked) tiêu đề `"<groupLabel> — <path>"` + description + `DiffView(diff)` + evidence ("Bằng chứng:" từng dòng) + warnings; patch nhiều group `thuc_the_moi` hiển thị từng card riêng biệt theo `patch_id`. Nếu `patches` rỗng và `!skipState` → thông báo "Không có thay đổi state nào." (vẫn có thể chốt chương? **chốt**: khi skipState=false và patches rỗng vẫn cho Chốt — đây là trường hợp không có state update; với stateOnly + rỗng → chỉ Đóng). Nút "Chốt chương" (hoặc "Áp state" khi stateOnly): **disabled khi có ít nhất 1 patch và không patch nào được chọn** (tránh gửi `[]` bị hiểu là nhận tất cả); payload `accept_patch_ids` = danh sách `patch_id` đang checked (nếu tất cả checked vẫn gửi danh sách tường minh; nếu patches rỗng gửi `[]`), `skip_state: skipState`, `state_only: stateOnly` → `api.commitFinalize`; loading khi commit; thành công → đóng dialog, trả `CommitResult`, gọi `SnackBar` "Đã chốt chương N" + nếu rejected không rỗng hiện "Còn state chờ: ..."; invalidate `chapterDetailProvider`, `chaptersProvider`, `storyOverviewProvider`, và state/threads providers; nếu 409 (`ApiException.status == 409`) → hiện lỗi "Dữ liệu đã thay đổi từ lúc xem trước. Hãy xem trước lại." + nút "Xem trước lại" (gọi lại từ bước 1, xoá lựa chọn cũ); lỗi khác → SnackBar, ở lại dialog giữ checkbox đã chọn. Nút "Huỷ" → đóng, không gọi commit.
- `ChapterScreen`: nút "Chốt chương" (mở `showFinalizeFlow(skipState:false)`, disabled khi không có draft; đang preview/commit thì chặn nút khác) + menu/nút phụ "Chốt nhanh (bỏ qua state)" (confirm: "Mọi cập nhật state sẽ vào danh sách chờ. Tiếp tục?" → `showFinalizeFlow(skipState: true)` → review có 0 patch → commit `{accept_patch_ids: [], skip_state: true}`); **sau khi commit thành công** ở tab Nháp mà draft đã bị xoá → tải lại detail, chuyển tab Chính thức (nếu không còn draft); nếu stateOnly → giữ nguyên màn, refresh pending; `ChaptersScreen`/StoryShell banner pending mở dialog chọn chương (nếu nhiều) → `showFinalizeFlow(stateOnly: true)`.
- Nơi khác (StateScreen Task 28) gọi lại `showFinalizeFlow(stateOnly: true)`.

**Steps:**
- [ ] 1. Viết `test/finalize_test.dart` (fake API với `previewFinalizeStream`, `stateOnlyStream`, `commitFinalize`; đọc stream fake): `DiffView` tô đúng dòng thêm/xoá; mở "Chốt chương" gọi preview stream; review hiển thị từng patch card + diff + evidence + warnings, 2 patch `thuc_the_moi:0`/`thuc_the_moi:1` tách 2 checkbox; bỏ check 1 patch rồi Chốt → `commitFinalize` nhận `accept_patch_ids` đúng danh sách còn lại (không chứa id bỏ), `skip_state:false, state_only:false`; bỏ check tất cả → nút Chốt disabled; Huỷ → không gọi commit; 409 → hiện thông báo và nút Xem trước lại gọi preview lần 2; thành công → dialog đóng, SnackBar, refresh provider; "Chốt nhanh" → confirm → preview `{skip_state:true}` → review không patch → commit `{accept_patch_ids: [], skip_state:true}`; `stateOnly` → gọi `stateOnlyStream` và commit `{..., state_only:true}`; preview error → hiện lỗi, không có nút commit; huỷ preview → cancel được gọi.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt `diff_view.dart`, `finalize_review_dialog.dart`, nối nút vào ChapterScreen/ChaptersScreen/StoryShell.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add two-phase finalize review with per-patch selection"`.

### Task 28: Màn "Mối dây & trạng thái"

**Files:**
- Create: `app/lib/features/state/state_screen.dart`
- Modify: `app/lib/features/story/story_shell.dart`
- Test: `app/test/state_screen_test.dart`

**Interfaces:**
- Providers: `stateDocsProvider = FutureProvider.autoDispose.family<StateDocs, String>` (`GET /state-docs` → `{summary, changelog}` raw Markdown); `threadsProvider`; `statesProvider`; `chaptersProvider` (pending).
- `StateScreen(slug)`: cuộn dọc 4 phần:
  1. "Tóm tắt & biên niên" (read-only): `ExpansionTile`/card hiển thị `MarkdownPreview(summary)` và `MarkdownPreview(changelog)`; ghi chú "Chỉ sửa qua Chốt chương".
  2. "Mối dây": watch `threadsProvider(slug)` → hiển thị `warnings` chung nếu có; mỗi thread card: text, "Mở ở chương X", trạng thái Đang mở/Đã đóng, `hạn chương Y` nếu có, chips cảnh báo `thread.warnings`; hành động: nếu mở → nút "Đóng" → confirm dialog ("Đóng mối dây T... ở chương <currentChapter>?") → `patchThread(closed: true)`; nếu đóng → "Mở lại" → confirm → `patchThread(closed: false)`; nút "Đổi hạn" → dialog TextField số (trống = xoá hạn) → confirm → `patchThread(hanChuong: value)`; mọi lỗi SnackBar, không đổi UI tới khi server xác nhận; invalidate threads.
  3. "Trạng thái nhân vật": watch `statesProvider` → bảng (DataTable hoặc list hàng: tên + 6 field rút gọn) + chọn hàng → form 6 TextField (STATE_FIELDS) + `updated_chapter` + nút "Lưu trạng thái" → `putState(slug, name, values)`; nút "Thêm mục nhân vật" (dialog nhập tên + 6 field → PUT upsert) cho nhân vật chưa có mục; lỗi SnackBar giữ form; thành công invalidate states + entityDetail.
  4. "State còn thiếu": từ `chaptersProvider.pending`; rỗng → "Không có state chờ."; có → danh sách chương + nút "Bổ sung state còn thiếu" → `showFinalizeFlow(stateOnly: true)` cho chương tương ứng; xong refresh pending.
- Phím Esc đóng dialog (mặc định `showDialog`).

**Steps:**
- [ ] 1. Viết `test/state_screen_test.dart`: summary + changelog render read-only; thread đang mở có warning chip + "Đóng" yêu cầu confirm (huỷ không gọi API, đồng ý gọi `patchThread closed:true`); thread đã đóng "Mở lại" gửi `closed:false`; "Đổi hạn" nhập số gửi `han_chuong: 20`, để trống gửi `han_chuong: null`; chọn nhân vật form hiện đúng 6 giá trị, sửa + Lưu gửi `putState` đúng map 6 field; thêm mục mới PUT; lỗi API giữ form + SnackBar; có pending → nút Bổ sung mở flow state-only (fake stream + commit gọi `state_only: true`).
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt `state_screen.dart` + nối StoryShell (thay placeholder).
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add story threads and character state editing screen"`.

### Task 29: Tìm kiếm + Lịch sử

**Files:**
- Create: `app/lib/features/search/search_screen.dart`, `app/lib/features/history/history_screen.dart`
- Modify: `app/lib/features/story/story_shell.dart`
- Test: `app/test/search_test.dart`, `app/test/history_test.dart`

**Interfaces:**
- `SearchScreen(slug, {FocusNode? searchFocusNode})`: TextField tìm kiếm (nhận `searchFocusNode` từ StoryShell để Ctrl+F focus); `SwitchListTile` "Chỉ nội dung chính thức" (mặc định **tắt** → gửi `includeNoncanon: true`; bật → `false`); debounce **250ms**: mỗi lần đổi query/toggle huỷ `Timer` cũ, tăng `_requestSeq`, gọi `api.search(slug, q, includeNoncanon: ...)`; chỉ nhận kết quả nếu seq còn mới nhất (kết quả cũ bị bỏ); q rỗng → xoá kết quả không gọi API; đang tải hiện progress nhỏ; lỗi SnackBar giữ query. Kết quả nhóm theo nhãn loại (`resultKindLabel(kind, path)` trong `format.dart`: nhân vật/địa điểm/vật phẩm/phe phái theo path `bible/characters|locations|items|factions`, còn lại bible → "Thiết lập"; arc → "Cốt truyện"; beats → "Beat"; chapter → "Chương chính thức"; draft → "Nháp chương"; event → "Sự kiện"; note → "Ghi chú"; state → "Trạng thái"; chat → "Trò chuyện AI"); mỗi tile: title, path, snippet highlight các từ khoá của query (RichText, không phân biệt hoa thường), badge "Chính thức"/"Không chính thức" (isCanon). Tap kết quả → điều hướng qua `storyNavProvider`: character/location/item/faction/bible premise|world|style|rules → section tương ứng (character → characters arg slug; location/item/faction → world với `extra: {'entityType': type, 'entitySlug': slug}`; premise/world/style/rules → world `extra: {'key': key}`); arc → plot arg `'arc:<slug>'`; beats → plot arg chapter int; chapter/draft → mở `ChapterScreen` (dùng nav section chapters extra `{'chapter': n, 'tab': 0}` — StoryShell/ChaptersScreen xử lý mở thẳng màn chương); event → events arg id; note → notes arg id; state → state; chat → ai arg chat id; timeline → events. Ghi chú: nếu không map được path lạ → mở World/không crash (bỏ qua + SnackBar "Không mở được kết quả này.").
- `HistoryScreen(slug)`: TabBar 2 tab "Phiên chat" / "Lượt chạy AI". Tab chat: watch `chatsProvider` → list title, updated, model, turn_count; tap → `storyNavProvider = StoryNavTarget(section: ai, arg: chatId)`; nút refresh. Tab runs: watch `runsProvider` → list: created/label, success chip (Thành công/Lỗi), total_tokens, roles tóm tắt; tap → mở dialog/panel gọi `api.getRun(slug, runId)` → danh sách file (tên + nội dung monospace trong khung cuộn, đã che key từ server), loading/error state; nút refresh; rỗng → "Chưa có lượt chạy nào.".
- StoryShell: truyền `searchFocusNode` cho SearchScreen; khi nav tới section `chapters` với extra `chapter` → `ChaptersScreen` mở `ChapterScreen` tương ứng (hoặc StoryShell push route đó). Ctrl+F → section search + requestFocus.

**Steps:**
- [ ] 1. Viết `test/search_test.dart` (dùng `tester.pump(Duration)` để kiểm soát debounce): gõ "la" rồi "lam" trong <250ms → chỉ 1 request với "lam"; kết quả cũ trả về muộn (fake completer) bị bỏ qua khi đã có query mới; toggle bật gửi `includeNoncanon:false` và gọi lại; kết quả nhóm đúng nhãn + badge canon + snippet highlight; tap từng loại path đặt `storyNavProvider` đúng section/arg (character, note, event, chapter, draft, beats, arc, chat, state, world key); lỗi hiện SnackBar giữ query. Viết `test/history_test.dart`: tab chat list + tap đặt nav sang AI với chatId; tab runs list hiện token/success + tap gọi `getRun` và hiển thị nội dung file; rỗng hiện thông báo.
- [ ] 2. Chạy `flutter test` → FAIL.
- [ ] 3. Cài đặt 2 màn + nối StoryShell + `format.dart` helper.
- [ ] 4. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 5. Commit: `git add app && git commit -m "feat(app): add full-story search and AI history screens"`.

### Task 30: AI chat + Cài đặt truyện

**Files:**
- Create: `app/lib/features/ai/ai_chat_screen.dart`, `app/lib/features/settings/story_settings_screen.dart`
- Modify: `app/lib/features/story/story_shell.dart`, `app/lib/features/notes/notes_screen.dart` (prefill), `app/lib/features/chapters/chapters_screen.dart`/`chapter_screen.dart` (prefill), `app/lib/features/events/events_screen.dart` (prefill nếu tiện)
- Test: `app/test/chat_test.dart`, `app/test/story_settings_test.dart`

**Interfaces:**
- AI chat providers: `chatsProvider = FutureProvider.autoDispose.family<List<ChatSummary>, String>`; `chatProvider = FutureProvider.autoDispose.family<ChatSession, ({String slug, String chatId})>`.
- `AiChatScreen(slug)`: Row 2 pane. Trái (~260px): nút "Cuộc trò chuyện mới" → `createChat(slug)` (lỗi SnackBar) + list chats (title, updated); chọn chat → load `chatProvider`; nhận `storyNavProvider` arg chat id để mở đúng phiên. Phải: header tên phiên + nút "Ghim ngữ cảnh" → dialog multi-select 4 nhóm (nhân vật/chương/sự kiện/ghi chú — lấy từ entities/chapters/events/notes providers) hiển thị chip hiện có, Lưu → `updateChat(slug, chatId, pinned: refs)`, invalidate chat + chats; danh sách tin nhắn: bubble `Bạn`/`Trợ lý` hiển thị `MarkdownPreview`; assistant bubble có nút "Lưu đề xuất vào..." → dialog chọn đích: (a) "Ghi chú mới" (TextField tiêu đề) → set `storyNavProvider(section: notes, extra: {'prefillTitle': title, 'prefillBody': text})`; (b) "Nháp chương" (TextField số chương) → `storyNavProvider(section: chapters, extra: {'chapter': n, 'prefillDraft': text})`; (c) "Sự kiện mới" → `storyNavProvider(section: events, extra: {'prefillBody': text})`. **Không gọi API ghi nào ở bước này**; màn đích mở editor/form với nội dung điền sẵn + nhãn "Từ AI — chưa lưu", chỉ ghi khi người dùng bấm Lưu/Tạo. Ghi chú: NotesScreen xử lý extra `prefillTitle/prefillBody` (Task 23 đã có); ChaptersScreen xử lý extra `chapter` + `prefillDraft` → mở ChapterScreen tab Nháp với editor khởi tạo text prefill + dirty (không lưu ngay); EventsScreen xử lý `prefillBody` mở EventForm mới điền sẵn body. Ô nhập tin nhắn multiline + nút Gửi (Ctrl+Enter hoặc nút); gửi rỗng bị chặn; gửi → thêm bubble user tạm + bubble assistant streaming (append delta, badge "đang trả lời", nút "Huỷ" gọi `connection.cancel()`); **huỷ**: dừng nhận event, giữ bubble assistant dở với nhãn "chưa lưu (đã huỷ)" và nút "Bỏ", không coi là tin nhắn đã lưu, không gọi API ghi; `done` → thay bằng session từ payload (`chat`), invalidate chat/chats; `error` → SnackBar tiếng Việt, **trả lại nội dung vừa gõ vào ô nhập** (không mất), bỏ bubble tạm, chat đã lưu giữ nguyên; đang stream thì disable Gửi. Lỗi khi chưa có chat nào → gợi ý tạo mới.
- `StorySettingsScreen(slug)`: watch `storySettingsProvider(slug)` + `overviewProvider`; hiển thị: tên hiển thị (TextField + nút "Lưu tên" → `updateStory(slug, name)` → invalidate overview/library; lỗi SnackBar), slug (read-only), thư mục truyện (read-only + nút "Mở thư mục" → injectable `folderOpenerProvider` mặc định `Process.start('explorer', [path])`), bảng model (role/provider/name), trạng thái key provider (Có/Thiếu, không hiện key), danh sách 9 prompt trạng thái Có/Thiếu, nút "Kiểm tra truyện (doctor)" → `getDoctor(slug)` → hiện kết quả `ok`/không + prompts + models + providers status + warnings (lỗi SnackBar, giữ kết quả cũ), nút "Xoá truyện" → confirm dialog yêu cầu gõ/nhập đúng slug để xác nhận → `deleteStory(slug, slug)` → pop về Library (xóa nav stack tới Library: `Navigator.popUntil(first)`) + invalidate library; lỗi SnackBar.
- Fake API bổ sung methods chats/settings/doctor/runs.

**Steps:**
- [ ] 1. Viết `test/chat_test.dart`: tạo chat mới gọi `createChat`; gửi tin nhắn → bubble user + delta "Xin" " chào" hiện dần; done thay session (2 turn) đúng; huỷ stream → partial vẫn hiện với nhãn chưa lưu, không có turn mới được lưu/refresh, nút Gửi mở lại; error → SnackBar + text trả lại ô nhập; ghim ngữ cảnh chọn nhân vật/chương → `updateChat` payload `pinned` đúng refs; "Lưu đề xuất vào..." → chọn Ghi chú mới nhập tiêu đề → **không** gọi `createNote`, đặt `storyNavProvider` sang notes với prefillTitle/prefillBody; chọn Nháp chương → nav chapters extra chapter + prefillDraft; NotesScreen nhận prefill mở editor điền sẵn nhưng chưa lưu (test riêng trong file này).
- [ ] 2. Viết `test/story_settings_test.dart`: render tên/slug/thư mục/models/keys status/9 prompt; đổi tên → `updateStory` + refresh; bấm doctor → gọi `getDoctor` + hiện kết quả; mở thư mục gọi opener fake với path; xoá truyện: confirm yêu cầu đúng slug (sai không gọi), đúng → `deleteStory(slug, slug)` và về Library.
- [ ] 3. Chạy `flutter test` → FAIL.
- [ ] 4. Cài đặt các file + nối StoryShell + prefill ở Notes/Chapters/Events.
- [ ] 5. Chạy `flutter analyze` + `flutter test` → PASS.
- [ ] 6. Commit + push khối 5: `git add app && git commit -m "feat(app): add AI chat screen and story settings" && git push origin main`.

---

## Khối 6 — Tài liệu, kiểm tra toàn bộ, nghiệm thu

### Task 31: Cập nhật tài liệu + chạy toàn bộ kiểm thử tự động

**Files:**
- Modify: `README.md`, `docs/superpowers/specs/2026-12-30-flutter-ui-design.md` (dòng trạng thái: `Trạng thái: **đã duyệt và triển khai** (2026-12-30)`), `docs/superpowers/plans/2026-12-30-flutter-ui.md` (đánh dấu checkbox đã làm nếu thực thi tuần tự)
- Test: chạy toàn bộ pytest + flutter analyze/test/build

**Nội dung README cần thêm** (mục "Ứng dụng Flutter + server cục bộ"):
- Cài: `pip install -e ".[server]"` (hoặc `".[dev,server]"` cho test); `cd app && flutter pub get`.
- Chạy server thủ công: `novel serve --library D:\ThuVienTruyen [--port 8765] [--token ...]`; runtime file `%LOCALAPPDATA%\NovelHarness\runtime.json` (ghi đè bởi env `NOVEL_HARNESS_HOME`); thư viện mặc định `Documents\NovelHarness`; mỗi truyện là subdir có `config.toml`; xoá truyện vào `.trash/` của thư viện; xoá entity/event/note vào `.harness/trash/`.
- Chạy app dev: `cd app && flutter run -d windows`; build: `flutter build windows`; app tự đọc runtime file hoặc spawn `python -m novelharness serve` (đổi Python bằng env `NOVEL_PYTHON`), tắt child do app spawn khi đóng; Cài đặt app cho phép chọn thư mục thư viện / nhập URL+token server thủ công.
- Danh sách chức năng chính (Thư viện, Thế giới, Nhân vật + thực thể khác, Mốc sự kiện, Cốt truyện, Chương + viết/kiểm tra/viết lại/chốt hai pha, Mối dây & trạng thái, Ghi chú, Tìm kiếm, AI chat, Lịch sử, Cài đặt truyện) + lưu ý model free (Gemini/OpenRouter free + Ollama), prompt `chat.md` thứ 9 tự thêm cho truyện cũ, `chat` model fallback `writer`.
- Kiểm thử: `pytest -q` (server test tự skip nếu thiếu fastapi; full cần `pip install -e ".[dev,server]"`), `cd app && flutter analyze && flutter test`, nghiệm thu thủ công theo spec mục 11.3.

**Steps:**
- [ ] 1. Cập nhật `README.md` + trạng thái spec như trên.
- [ ] 2. Chạy `.venv\Scripts\python.exe -m pip install -e ".[dev,server]"` rồi `.venv\Scripts\python.exe -m pytest -q`; kỳ vọng toàn bộ xanh (94 test cũ + test mới). Ghi lại số test.
- [ ] 3. Trong `app\`: chạy `C:\flutter\bin\flutter.bat analyze` (0 issue), `C:\flutter\bin\flutter.bat test` (tất cả xanh), `C:\flutter\bin\flutter.bat build windows --debug` (nếu toolchain Visual Studio có sẵn; nếu thiếu toolchain ghi rõ lỗi môi trường vào báo cáo và không coi là lỗi mã nguồn).
- [ ] 4. Kiểm tra nhanh không còn ký tự lỗi encoding/tệp rác: `git status` sạch sau commit; các artifact build trong `.gitignore`.
- [ ] 5. Commit: `git add README.md docs/superpowers/specs/2026-12-30-flutter-ui-design.md docs/superpowers/plans/2026-12-30-flutter-ui.md && git commit -m "docs: document Flutter UI and local server usage"`.

### Task 32: Nghiệm thu thủ công trên Windows (spec 11.3) + push cuối

**Files:**
- Modify (nếu cần sửa lỗi phát hiện): mã nguồn liên quan + test tái hiện
- Test: checklist thủ công spec mục 11.3

**Các bước nghiệm thu (chạy khi máy có Ollama + ít nhất 1 API key free; nếu thiếu điều kiện thì ghi rõ "chưa chạy thủ công" + lý do vào báo cáo cuối, không bịa kết quả):**
- [ ] 1. `pip install -e ".[server]"`, `flutter pub get`, chạy `novel serve --library D:\ThuVienTruyen` + app Flutter; app tự nhận server (không cần nhập token tay).
- [ ] 2. Tạo truyện mới từ app → thấy đầy đủ `ThuVienTruyen\<slug>\{config.toml,prompts\chat.md,story\...}`.
- [ ] 3. Sửa premise/world/style/rules; tạo/sửa nhân vật có `tinh_cach`, `dac_diem`; thêm sự kiện gắn chương + 2 nhân vật khác mức quan trọng; thêm note liên kết; xem timeline có vạch "Vị trí hiện tại: chương N".
- [ ] 4. Gợi ý beat → dùng làm beat → lưu; viết chương 1 (thấy stream), kiểm tra (bật đọc như độc giả), xem báo cáo, viết lại; sửa nháp; chốt chương preview → từ chối 1 patch → commit; xác nhận file state, pending, index; chạy state-only; thử huỷ giữa stream viết → nháp cũ không đổi.
- [ ] 5. Tìm câu chỉ có trong thân nhân vật/ghi chú/sự kiện → ra kết quả; sửa 1 file → tìm lại thấy cập nhật nhanh (không dựng lại toàn bộ; kiểm tra log/ensure).
- [ ] 6. Chat AI theo ngữ cảnh (ghim nhân vật/chương), stream trả lời, lưu lịch sử, xem run log đã che key; tắt Ollama → lỗi thân thiện, không mất dữ liệu.
- [ ] 7. Ghi lại kết quả từng bước (đạt/không đạt/lý do bỏ qua). Nếu sửa lỗi: viết test tái hiện trước, sửa, chạy lại test liên quan + toàn bộ, commit fix.
- [ ] 8. Push cuối: `git push origin main`; xác nhận `git status` sạch, log có đủ commit 6 khối; tổng kết cho người dùng bằng tiếng Việt: những gì đã làm, cách chạy, kiểm thử đã chạy, phần chưa nghiệm thu thủ công (nếu có).

---

## Ghi chú thực thi

- Thứ tự bắt buộc giữa các task: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 (khối 1); 11 → 12 → 13 → 14 → 15 → 16 (khối 2); 17 → 18 → 19 → 20 (khối 3); 21 → 22 → 23 → 24 (khối 4); 25 → 26 → 27 → 28 → 29 → 30 (khối 5); 31 → 32 (khối 6).
- Sau mỗi khối: chạy lại toàn bộ test backend + `flutter analyze` + `flutter test` trước khi push; không push nếu còn test đỏ.
- Mọi thay đổi hành vi CLI cũ (finalize, search, beats, scaffold prompt) phải giữ 94 test cũ xanh; nếu test cũ mã hoá hành vi được spec cố ý đổi (vd đếm prompt scaffold), chỉ sửa đúng kỳ vọng đó và ghi rõ trong commit.
- Nếu phát hiện thiếu sót so với spec trong lúc làm: dừng, ghi vào mục Review Focus/báo cáo, bổ sung test + sửa, không lặng lẽ bỏ qua.

