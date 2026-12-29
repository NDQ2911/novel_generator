# Folder Harness viết tiểu thuyết — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Xây CLI Python `novel` biến bộ folder markdown (bible, outline, chapters, state) thành bộ nhớ của một trợ lý viết tiểu thuyết: dựng ngữ cảnh hybrid, gọi model viết 1 chương, kiểm tra rẻ, chốt chương và cập nhật trạng thái truyện sau khi tác giả duyệt.

**Architecture:** Package `novelharness` (src layout). File `.md` + frontmatter YAML là nguồn sự thật duy nhất; `.harness/` chỉ là cache (index.json, search.sqlite, runs, history). Mọi model đi qua một `LLMClient` OpenAI-compatible (httpx). Viết chương = chọn ngữ cảnh deterministic (beat, style, rules, premise, state, thực thể, BM25/embedding, đuôi chương trước) → 1 lượt lookup → gọi writer → lưu draft. `finalize` chạy 2 pha: đề xuất state (model local) → diff + xác nhận → ghi chương chính thức + áp patch.

**Tech Stack:** Python 3.11+, `httpx`, `PyYAML`, `sqlite3` (FTS5), `tomllib`, `pytest`, `argparse`.

**Spec:** `docs/superpowers/specs/2026-12-28-novel-writing-harness-design.md`

## Global Constraints

- Tiền = 0: chỉ API free tier (Gemini/OpenRouter qua env key) + Ollama local. Không hardcode tên model; mọi tên model/provider nằm trong `config.toml`.
- Python ≥ 3.11, Windows; thư viện runtime chỉ `httpx`, `PyYAML`. Toàn bộ file UTF-8, mọi đường dẫn dùng `pathlib`.
- API key chỉ đọc từ biến môi trường; không bao giờ ghi vào log/`.harness`/`story`.
- Trần `limits.max_api_calls_per_command = 6` **chat call** mỗi lệnh (embedding không tính); vượt → `BudgetExceededError`, không gửi HTTP.
- Token ước lượng = `ceil(len(text) / 3.3)`; ngân sách hiệu dụng = `int(budget * 0.9)`.
- Một sự thật một chỗ: state ở `state/`, canon bất biến ở `bible/`; pipeline **không bao giờ** sửa thân file thực thể đã có, chỉ tạo stub mới.
- Nháp (`ch-007.draft.md`) chưa phải canon; chỉ `finalize` mới ghi chương chính thức và state.
- Lookup tối đa 1 lượt, tối đa `lookup_max_files = 5`, lỗi → cảnh báo và bỏ qua, không chặn viết.
- Rewrite tối đa 1 lần mỗi lệnh; không vòng lặp tự động.
- `.harness/` xoá được bất cứ lúc nào; mọi thứ trong đó tự dựng lại, không có gì trong `story/` được phụ thuộc vào nó.
- Thông báo lỗi/CLI bằng tiếng Việt; comment/mã định danh trong code bằng tiếng Anh.

## Review Focus

Những trường hợp spec không nói rõ nhưng người dùng thật sẽ gặp; mỗi dòng có test ở task được nêu:

1. File `.md` lưu bởi Notepad Windows (UTF-8 BOM, CRLF) → `read_doc` phải đọc đúng frontmatter/thân bài (Task 1).
2. API trả HTTP 200 nhưng `content` rỗng/`null` (bị chặn) → `ProviderError` rõ ràng, **không** ghi đè draft cũ (Task 4, Task 7).
3. Chưa có chương trước (chương 1, hoặc nhảy cóc chương 3 khi chương 2 chưa xong) → vẫn dựng ngữ cảnh bình thường, khối `<doan_truoc>` vắng mặt (Task 6).
4. Frontmatter YAML hỏng do sửa tay → lỗi nêu rõ đường dẫn file (không traceback thô); CLI in `Lỗi: ...` (Task 1, Task 3, Task 13).
5. File beat rỗng hoặc chỉ có frontmatter → dừng với `HarnessError` nêu tên file trước khi gọi model (Task 6).

## Bản đồ file

```
pyproject.toml  .gitignore  README.md
src/novelharness/
  __init__.py __main__.py errors.py tokens.py textutil.py frontmatter.py jsonutil.py
  config.py story.py prompts.py default_prompts.py scaffold.py
  index.py matching.py
  runs.py providers.py
  retrieval.py
  context.py lookup.py writer.py
  checks.py rewrite.py
  state_files.py finalize.py beats.py
  cli.py
tests/
  conftest.py fakes.py test_tokens.py test_frontmatter.py test_jsonutil.py
  test_config.py test_index.py test_providers.py test_retrieval.py
  test_context.py test_lookup_write.py test_checks.py test_rewrite.py
  test_state_files.py test_finalize.py test_beats.py test_cli.py
```

---

### Task 1: Nền tảng dự án + tiện ích văn bản

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/novelharness/__init__.py`, `errors.py`, `tokens.py`, `textutil.py`, `frontmatter.py`, `jsonutil.py`
- Test: `tests/test_tokens.py`, `tests/test_frontmatter.py`, `tests/test_jsonutil.py`

**Interfaces:**
- Produces:
  - `errors.py`: `HarnessError(Exception)`; `ConfigError(HarnessError)`; `ProviderError(HarnessError)`; `BudgetExceededError(HarnessError)`; `ContextBudgetError(HarnessError)`; `JsonParseError(HarnessError, ValueError)`; `FrontmatterError(HarnessError, ValueError)`; `StateProposalError(HarnessError)` với thuộc tính `raw: str` (`__init__(self, message: str, raw: str)`).
  - `tokens.py`: `CHARS_PER_TOKEN = 3.3`; `estimate_tokens(text: str) -> int`; `effective_budget(tokens: int, safety: float = 0.9) -> int`.
  - `textutil.py`: `VI_STOPWORDS: frozenset[str]`; `words(text: str) -> list[str]` (normalize rồi tách `\w+`, lowercase).
  - `frontmatter.py`: `@dataclass Doc(meta: dict, body: str)`; `parse_text(text) -> Doc`; `dump_text(doc) -> str`; `read_doc(path: Path) -> Doc`; `write_text_atomic(path: Path, text: str) -> None` (tạo thư mục cha, ghi file tạm cùng thư mục rồi `os.replace`, newline `\n`, UTF-8); `write_doc(path, doc) -> None`; `slugify(name: str) -> str`; `normalize_text(text: str) -> str` (casefold, bỏ dấu tiếng Việt kể cả đ→d, gộp khoảng trắng, strip).
  - `jsonutil.py`: `extract_json(text: str) -> Any`.

- [ ] **Step 1: Khởi tạo repo và khung dự án**

```bash
cd D:\personal_project
git init
```

`pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "novelharness"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["httpx>=0.27", "PyYAML>=6.0"]

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[project.scripts]
novel = "novelharness.cli:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`.gitignore`: `.venv/`, `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.harness/`, `*.tmp`.

Tạo `.venv`: `python -m venv .venv`, `.venv\Scripts\pip install -e ".[dev]"` (chạy lại sau mỗi lần thêm dependency; không thêm dependency ngoài spec). `src/novelharness/__init__.py` chứa `__version__ = "0.1.0"`.

- [ ] **Step 2: Viết test thất bại cho tokens + frontmatter**

```python
# tests/test_tokens.py
from novelharness.tokens import estimate_tokens, effective_budget

def test_estimate_tokens_rounds_up():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 34) == 11          # 34 / 3.3 = 10.3
    assert effective_budget(12000) == 10800
```

```python
# tests/test_frontmatter.py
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
```

- [ ] **Step 3: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_tokens.py tests/test_frontmatter.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.tokens`).

- [ ] **Step 4: Cài đặt `errors`, `tokens`, `textutil`, `frontmatter`**

- `errors.py`: các lớp như Interfaces; `StateProposalError.__init__(self, message: str, raw: str)` lưu `self.raw = raw`.
- `tokens.py`: `estimate_tokens`: `0` nếu rỗng, else `math.ceil(len(text) / CHARS_PER_TOKEN)`; `effective_budget`: `int(tokens * safety)`.
- `textutil.py`: `VI_STOPWORDS` gồm hư từ (và, là, của, có, không, những, các, một, được, cho, trong, khi, đã, sẽ, đang, này, đó, với, để, thì, mà, như, từ, đến, về, ra, vào, lên, xuống, cũng, nhưng, hay, hoặc, nếu, vì, nên, lại, rồi, ở, tại, bằng, bị, do, theo, sau, trước, trên, dưới, giữa, rất, quá, lắm, thế, vậy, nhé, ạ, à, ơi); `words(text)` = `re.findall(r"\w+", normalize_text(text))`.
- `frontmatter.py`:
  - `parse_text`: nếu dòng đầu (sau khi chuẩn hoá `\r\n`→`\n`) là `---` thì tìm dòng `---` kế tiếp; `yaml.safe_load` khối giữa; lỗi YAML hoặc kết quả không phải `dict`/`None` → `FrontmatterError`; `meta = data or {}`; `body` = phần còn lại giữ nguyên (kể cả newline cuối). Không có frontmatter → `Doc({}, text)`.
  - `dump_text`: `"---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).rstrip("\n") + "\n---\n" + body` (meta rỗng → `---\n---\n` + body).
  - `read_doc`: `path.read_text(encoding="utf-8-sig")`; bọc `FrontmatterError` thành `FrontmatterError(f"{path}: {e}")`.
  - `slugify`: `normalize_text`, đổi mọi cụm ký tự không phải `[a-z0-9]` thành `-`, gộp `-`, strip `-`.

- [ ] **Step 5: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_tokens.py tests/test_frontmatter.py -q`
Expected: PASS.

- [ ] **Step 6: Viết test thất bại rồi cài đặt `jsonutil.extract_json`**

```python
# tests/test_jsonutil.py
import pytest
from novelharness.jsonutil import extract_json
from novelharness.errors import JsonParseError

def test_plain_fenced_and_noisy_json():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"files": ["bible/a.md"]}\n```') == {"files": ["bible/a.md"]}
    assert extract_json('Kết quả: {"ok": true} hết.') == {"ok": True}
    assert extract_json("[1, 2]") == [1, 2]

def test_invalid_raises():
    with pytest.raises(JsonParseError):
        extract_json("không có json")
```

Cài đặt: thử `json.loads` toàn chuỗi; nếu fail, bỏ code fence (regex ```` ```(?:json)?\s*(.*?)``` ````), rồi quét từng vị trí `{`/`[` và thử `json.JSONDecoder().raw_decode(text[i:])`; không được → `JsonParseError`. Chạy `pytest tests/test_jsonutil.py -q` → PASS.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml .gitignore src tests
git commit -m "feat: project skeleton and core text utilities"
```

---

### Task 2: Config, Story, scaffold và prompt

**Files:**
- Create: `src/novelharness/config.py`, `story.py`, `prompts.py`, `default_prompts.py`, `scaffold.py`
- Test: `tests/conftest.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `config.py`: `@dataclass ModelRef(provider: str, name: str, temperature: float = 0.7, top_p: float = 0.95, stream: bool = False)`; `ProviderCfg(base_url: str, api_key_env: str = "")`; `BudgetCfg(context_tokens=12000, index_tokens=1500, retrieval_tokens=2500, lookup_max_files=5, lookup_tokens=3000)`; `LimitsCfg(max_api_calls_per_command=6, timeout_seconds=180, max_retries=2)`; `@dataclass Config` với các trường `root: Path`, `story_dir: Path`, `cache_dir: Path` (`root/".harness"`), `language: str`, `budget: BudgetCfg`, `limits: LimitsCfg`, `providers: dict[str, ProviderCfg]`, `models: dict[str, ModelRef]`, `check_auto: bool`, `config_path: Path`; method `require_model(role: str) -> ModelRef`, `provider_for(model: ModelRef) -> ProviderCfg` (raise `ConfigError` nếu thiếu); hàm `load_config(root: Path | None = None) -> Config` (root mặc định `Path.cwd()`; thiếu `config.toml` → `ConfigError`; provider không khai báo → `ConfigError`).
  - `story.py`: `@dataclass(frozen=True) class Story(root: Path)` với `index_md` property; các method `beats(n) -> Path` (`root/outline/chapters/ch-{n:03d}.beats.md`), `chapter(n) -> Path` (`root/chapters/ch-{n:03d}.md`), `draft(n) -> Path` (`root/chapters/ch-{n:03d}.draft.md`), `report(n) -> Path` (`root/chapters/ch-{n:03d}.report.md`), `resolve(rel: str) -> Path`, `rel(path: Path) -> str` (posix, tương đối so với root).
  - `prompts.py`: `load_prompt(root: Path, name: str) -> str` (đọc `root/prompts/{name}.md`; thiếu → `ConfigError` gợi ý `novel init`).
  - `default_prompts.py`: hằng `DEFAULT_CONFIG_TOML: str`, `DEFAULT_PROMPTS: dict[str, str]` (7 khóa: `write`, `lookup`, `check`, `rewrite`, `summarize`, `state-update`, `beats`), `STORY_TEMPLATES: dict[str, str]` (các file mẫu trong `story/`, khóa là đường dẫn posix).
  - `scaffold.py`: `init_project(root: Path) -> list[str]` trả về danh sách đường dẫn posix đã tạo (file **chưa tồn tại**); không bao giờ ghi đè file đã có; không đụng tới thư mục ngoài `config.toml`, `prompts/`, `story/`.

- [ ] **Step 1: Tạo fixture dùng chung và test thất bại**

```python
# tests/conftest.py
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
```

```python
# tests/test_config.py
import pytest
from novelharness.config import load_config
from novelharness.story import Story
from novelharness.prompts import load_prompt
from novelharness.scaffold import init_project
from novelharness.errors import ConfigError

def test_init_is_idempotent_and_creates_layout(tmp_path):
    created = init_project(tmp_path)
    assert "config.toml" in created and "prompts/write.md" in created
    assert "story/state/threads.md" in created
    timeline = (tmp_path / "story/bible/timeline.md").read_text("utf-8")
    assert "<!-- harness:moc-thoi-gian -->" in timeline and "<!-- /harness -->" in timeline
    (tmp_path / "story/bible/premise.md").write_text("TÁC GIẢ SỬA", "utf-8")
    assert init_project(tmp_path) == []
    assert (tmp_path / "story/bible/premise.md").read_text("utf-8") == "TÁC GIẢ SỬA"

def test_load_config(project):
    cfg = load_config(project)
    assert cfg.story_dir == project / "story" and cfg.cache_dir == project / ".harness"
    assert cfg.language == "vi" and cfg.check_auto is True
    assert cfg.models["writer"].provider == "gemini" and cfg.models["writer"].name == "gemini-2.5-flash"
    assert cfg.models["embed"].name == "bge-m3"
    assert cfg.budget.lookup_max_files == 5 and cfg.limits.max_api_calls_per_command == 6
    assert cfg.provider_for(cfg.models["writer"]).api_key_env == "GEMINI_API_KEY"
    assert cfg.require_model("check").provider == "ollama"

def test_story_paths(project):
    s = Story(project / "story")
    assert s.beats(7).name == "ch-007.beats.md" and s.draft(7).name == "ch-007.draft.md"
    assert s.report(7).name == "ch-007.report.md"
    assert s.rel(s.chapter(7)) == "chapters/ch-007.md"
    assert s.resolve("bible/style.md") == project / "story/bible/style.md"

def test_config_errors(tmp_path, project):
    with pytest.raises(ConfigError):
        load_config(tmp_path)                     # chưa có config.toml
    text = (project / "config.toml").read_text("utf-8")
    (project / "config.toml").write_text(text.replace('provider = "gemini"', 'provider = "khongco"', 1), "utf-8")
    with pytest.raises(ConfigError):
        load_config(project)                      # provider lạ
    with pytest.raises(ConfigError):
        load_prompt(project, "khong-ton-tai")
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_config.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.config`).

- [ ] **Step 3: Cài đặt**

- `default_prompts.DEFAULT_CONFIG_TOML`: chép đúng block `config.toml` trong spec mục 8, thêm `[check]\nauto = true`. `STORY_TEMPLATES` gồm: `bible/premise.md`, `world.md`, `style.md` (frontmatter `name: Văn phong`, `description`, `banned_words: []`), `rules.md`, `timeline.md` (có 2 marker harness), `state/summary.md` (đúng format ở `state_files.parse_summary`: headings `## Tóm tắt cô đọng (đến chương 0)` + `(chưa có)` + `## Các chương gần đây`), `state/threads.md` (`# Mối dây\n\n`), `state/character-states.md` (`# Trạng thái nhân vật\n\n`), `state/changelog.md` (`# Biên niên\n\n`), `outline/arcs/arc-01.md`, `index.md` (ghi chú chưa dựng). `DEFAULT_PROMPTS` viết tiếng Việt, mỗi prompt là system prompt:
  - `write`: vai tiểu thuyết gia; chỉ dùng thông tin trong hồ sơ, viết đúng các beat, không thêm sự kiện trọng đại ngoài beat, không tiêu đề/ghi chú ngoài truyện, viết liền mạch văn xuôi đúng POV; nếu hồ sơ thiếu dữ kiện thì viết trung tính.
  - `lookup`: chỉ trả JSON `{"files": [...]}` đường dẫn từ mục lục, tối đa theo yêu cầu; không giải thích.
  - `check`: chỉ trả JSON `{"ket_luan":"ok"|"can_sua","loi":[{"loai","trich_doan","van_de","goi_y"}]}`; `loai` ∈ `mau_thuan|ten|pov|thieu_beat|lap`; tối đa 8 lỗi nghiêm trọng, không nhận xét văn phong chung.
  - `rewrite`: giữ cốt truyện/beat, chỉ sửa các lỗi được liệt kê và các chỗ trái canon, không thêm sự kiện mới, trả về toàn bộ chương đã sửa.
  - `summarize`: tóm tắt 80–150 từ, chỉ sự kiện và thay đổi quan trọng, tiếng Việt. Khi nhận yêu cầu "nén", viết đoạn cô đọng mới gộp bản cũ + các tóm tắt mới, ≤150 từ.
  - `state-update`: trả **chỉ một JSON** với các khóa `tom_tat` (chuỗi), `su_kien` (mảng chuỗi sự kiện chốt), `day_moi` (mảng `{"mo_ta"}`), `day_dong` (mảng ID đang mở cần đóng, chép đúng ID từ `threads.md`), `trang_thai_thay_doi` (mảng `{"nhan_vat","truong","gia_tri_moi"}`, `truong` chỉ thuộc sáu trường ở mục 5.3 spec), `thuc_the_moi` (mảng `{"type":"character|location|item|faction","ten","bi_danh":[],"mo_ta"}`), `moc_thoi_gian` (mảng chuỗi). Chỉ ghi điều chương thực sự xác lập.
  - `beats`: đề xuất 5–10 beat, mỗi beat một dòng bắt đầu `1. `, chỉ danh sách, không tiêu đề/giải thích.
- `config.py`: parse `tomllib`; các bảng `[provider.X]` → `ProviderCfg`; `[model]` → mỗi khóa là `ModelRef` (bắt buộc `provider`, `name`; riêng `embed` chỉ cần hai trường, `stream` mặc định False); mặc định `temperature=0.7` cho model thiếu trường; thiếu `model.writer` → `ConfigError`; provider của mỗi model phải có trong `providers`; `check_auto = data.get("check", {}).get("auto", True)`.
- `scaffold.init_project`: tạo thư mục cần thiết, ghi file còn thiếu từ `STORY_TEMPLATES` (dưới `root/story`), `DEFAULT_PROMPTS` (dưới `root/prompts/{name}.md`), `config.toml`; trả về danh sách posix đã tạo (gồm `"config.toml"`).

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_config.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: config, story layout, prompts and project scaffold"
```

---

### Task 3: Mục lục và khớp tên/alias

**Files:**
- Create: `src/novelharness/index.py`, `matching.py`
- Test: `tests/test_index.py` (dùng `add_entity`, `add_chapter` từ conftest)

**Interfaces:**
- Produces:
  - `index.py`: `@dataclass IndexEntry(path: str, kind: str, title: str, aliases: list[str], description: str, chapter: int | None = None)`; `ENTITY_KINDS = {"character", "location", "item", "faction"}`; `collect_entries(story: Story) -> list[IndexEntry]`; `render_index(entries: list[IndexEntry], max_tokens: int) -> str`; `rebuild_index(story: Story, cfg: Config) -> str` (ghi `story.index_md` và `cfg.cache_dir/"index.json"`, trả text index).
  - `matching.py`: `find_mentions(text: str, entries: list[IndexEntry]) -> list[str]`; `find_by_name(name: str, entries: list[IndexEntry]) -> list[str]` (khớp chính xác sau `normalize_text` với title hoặc alias; chỉ xét entry thực thể).

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_index.py
from conftest import add_entity, add_chapter
from novelharness.story import Story
from novelharness.index import collect_entries, render_index, rebuild_index
from novelharness.matching import find_mentions, find_by_name

def _setup(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", ["Thanh", "Lâm ca"], "nữ phóng viên 27 tuổi")
    add_entity(project, "character", "an", "An", ["An"], "cậu bé đưa thư")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng cũ")
    add_chapter(project, 1, "Khởi đầu", "Trời mưa.", summary="Lâm Thanh nhận việc mới.")
    return Story(project / "story")

def test_collect_entries(project):
    entries = collect_entries(_setup(project))
    e = next(x for x in entries if x.path == "bible/characters/lam-thanh.md")
    assert (e.kind, e.title, e.aliases, e.description) == ("character", "Lâm Thanh", ["Thanh", "Lâm ca"], "nữ phóng viên 27 tuổi")
    ch = next(x for x in entries if x.kind == "chapter")
    assert ch.chapter == 1 and ch.path == "chapters/ch-001.md" and "Lâm Thanh nhận việc mới." in ch.description
    assert {x.path for x in entries if x.kind == "core"} >= {"bible/style.md", "bible/rules.md", "bible/premise.md"}

def test_render_index_compacts_over_budget(project):
    story = _setup(project)
    for n in range(2, 41):
        add_chapter(project, n, f"Chương {n}")
    entries = collect_entries(story)
    full = render_index(entries, 10_000)
    assert "nữ phóng viên 27 tuổi" in full and "chapters/ch-001.md" in full
    compact = render_index(entries, 50)
    assert "nữ phóng viên 27 tuổi" not in compact      # bỏ mô tả
    assert "chapters/ch-001.md" not in compact         # quá 30 chương → bỏ chương cũ
    assert "chapters/ch-040.md" in compact and "Lâm Thanh" in compact

def test_rebuild_index_writes_story_and_cache(project, cfg):
    story = _setup(project)
    text = rebuild_index(story, cfg)
    assert story.index_md.read_text("utf-8") == text
    assert (cfg.cache_dir / "index.json").exists()

def test_find_mentions_and_find_by_name(project):
    entries = collect_entries(_setup(project))
    assert find_mentions("LÂM THANH bước vào.", entries) == ["bible/characters/lam-thanh.md"]
    assert find_mentions("lam thanh đi tới", entries) == ["bible/characters/lam-thanh.md"]
    assert find_mentions("Một anh nọ đi qua.", entries) == []          # "An" không khớp giữa từ "anh"
    assert find_mentions("An gật đầu.", entries) == ["bible/characters/an.md"]
    assert find_by_name("lâm thanh", entries) == ["bible/characters/lam-thanh.md"]
    assert find_by_name("Thanh", entries) == ["bible/characters/lam-thanh.md"]
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_index.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.index`).

- [ ] **Step 3: Cài đặt**

- `collect_entries`: quét `story/bible/**/*.md` (bỏ qua file hỏng? không — để `read_doc` raise có đường dẫn), `outline/arcs/*.md`, `chapters/ch-[0-9][0-9][0-9].md` (không lấy `*.draft.md`, `*.report.md`). Thực thể: `kind = meta["type"]` phải thuộc `ENTITY_KINDS` (khác → bỏ qua); `title = meta["name"]`; `aliases = list(meta.get("aliases") or [])`; `description = meta.get("description", "")`. Core docs (`premise`, `world`, `style`, `rules`, `timeline` trong `bible/`): `kind = "core"`, title lấy từ `meta["name"]`, fallback tên tiếng Việt theo file; description từ meta hoặc "". Arc: `kind="arc"`, title từ `meta["title"]` hoặc stem, description từ meta hoặc dòng đầu. Chapter: `chapter = int(meta["chapter"])` (thiếu → số từ tên file), title từ meta hoặc `"Chương N"`, description = `meta.get("summary")` hoặc câu đầu (cắt 120 ký tự). Sắp xếp: entity theo path, core theo thứ tự cố định (premise, world, style, rules, timeline), arc theo path, chapter theo số.
- `render_index(entries, max_tokens)`: một danh sách phẳng có nhãn loại: mỗi dòng `- {path} — {title}{ (alias1, alias2)}{: description}`. Nếu `estimate_tokens(text) > max_tokens`: render lại bỏ description; nếu vẫn vượt: chỉ giữ 30 chương có số lớn nhất. Trả chuỗi (rỗng nếu không có entry).
- `rebuild_index`: `entries = collect_entries(story)`, `text = render_index(entries, cfg.budget.index_tokens)`, ghi `index.md` bằng `write_text_atomic`, ghi `index.json` (`json.dumps([asdict(e) ...], ensure_ascii=False, indent=2)`), trả `text`.
- `matching.py`: `_entity_entries(entries)` lọc `kind in ENTITY_KINDS`. `find_mentions`: với mỗi entry, với mỗi tên trong `[title] + aliases`: `norm = normalize_text(tên).strip()`; nếu rỗng bỏ; biên dịch `(?<!\w){re.escape(norm)}(?!\w)` (norm chỉ gồm chữ/số/khoảng trắng đơn sau normalize); so trên `normalize_text(text)`; khớp → thêm path. Trả list path duy nhất, giữ thứ tự entry. `find_by_name`: `norm = normalize_text(name).strip()`; trả path các entry thực thể có bất kỳ tên nào chuẩn hoá bằng `norm`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_index.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: generated index and alias matching"
```

---

### Task 4: LLM client (chat, stream, retry, budget, embed) và RunLog

**Files:**
- Create: `src/novelharness/runs.py`, `providers.py`
- Test: `tests/test_providers.py`

**Interfaces:**
- Produces:
  - `runs.py`: `class RunLog(cache_dir: Path, label: str)` với thuộc tính `dir: Path` (tạo `<cache_dir>/runs/<YYYYMMDD-HHMMSS>-<label>`, trùng tên thì thêm `-2`, `-3`…); `record_chat(role: str, request: dict, result: ChatResult) -> None`; `save(name: str, text: str) -> Path`.
  - `providers.py`: `@dataclass ChatResult(text: str, finish_reason: str | None = None, usage: dict = field(default_factory=dict))`; `class LLMClient(cfg: Config, *, runlog: RunLog | None = None, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep)` với thuộc tính `calls: int = 0` (số **chat** call đã thực hiện, kể cả retry không tính lại), và:
    - `chat(role: str, messages: list[dict[str, str]], *, max_tokens: int | None = None, stream: bool | None = None, on_delta: Callable[[str], None] | None = None) -> ChatResult`
    - `embed(role: str, texts: list[str]) -> list[list[float]]`

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_providers.py
import json, httpx, pytest
from novelharness.runs import RunLog
from novelharness.providers import LLMClient, ChatResult
from novelharness.errors import ProviderError, BudgetExceededError

MSG = [{"role": "user", "content": "Viết chương 1"}]

def _cfg(cfg):
    cfg.providers["gemini"].api_key_env = "GEMINI_API_KEY"
    return cfg

def _client(project, cfg, handler, monkeypatch, sleep=None, with_log=True):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    log = RunLog(project / ".harness", "unit") if with_log else None
    return LLMClient(_cfg(cfg), runlog=log, transport=httpx.MockTransport(handler), sleep=sleep or (lambda s: None))

def test_chat_request_payload_and_runlog_redaction(project, cfg, monkeypatch):
    seen = {}
    def handler(req):
        seen["url"] = str(req.url); seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Xin chào"}, "finish_reason": "stop"}], "usage": {"total_tokens": 5}})
    c = _client(project, cfg, handler, monkeypatch)
    r = c.chat("writer", MSG, max_tokens=100)
    assert r == ChatResult("Xin chào", "stop", {"total_tokens": 5})
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["auth"] == "Bearer test-key" and seen["body"]["model"] == "gemini-2.5-flash" and seen["body"]["max_tokens"] == 100
    assert c.calls == 1
    assert (c.runlog.dir / "writer.request.json").exists() and (c.runlog.dir / "writer.response.md").read_text("utf-8") == "Xin chào"
    assert "test-key" not in "".join(p.read_text("utf-8") for p in c.runlog.dir.iterdir())

def test_retry_honors_retry_after_then_succeeds(project, cfg, monkeypatch):
    sleeps, responses = [], iter([httpx.Response(429, headers={"Retry-After": "0.5"}), httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})])
    c = _client(project, cfg, lambda req: next(responses), monkeypatch, sleep=sleeps.append)
    assert c.chat("writer", MSG).text == "ok" and sleeps == [0.5] and c.calls == 1

def test_retry_exhausted_and_4xx_not_retried(project, cfg, monkeypatch):
    sleeps = []
    c = _client(project, cfg, lambda req: httpx.Response(500), monkeypatch, sleep=sleeps.append)
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)
    assert sleeps == [1, 2]
    def h401(req): raise AssertionError("không được retry 401")
    c2 = _client(project, cfg, lambda req: httpx.Response(401, json={"error": "bad key"}), monkeypatch, sleep=lambda s: h401(None))
    with pytest.raises(ProviderError):
        c2.chat("writer", MSG)

def test_budget_blocks_before_http(project, cfg, monkeypatch):
    hits = []
    def handler(req):
        hits.append(1); return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    cfg.limits.max_api_calls_per_command = 1
    c = _client(project, cfg, handler, monkeypatch)
    c.chat("writer", MSG)
    with pytest.raises(BudgetExceededError):
        c.chat("writer", MSG)
    assert len(hits) == 1

def test_empty_content_raises_and_missing_key_raises(project, cfg, monkeypatch):
    c = _client(project, cfg, lambda req: httpx.Response(200, json={"choices": [{"message": {"content": None}}]}), monkeypatch)
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError):
        c.chat("writer", MSG)

def test_streaming_calls_on_delta(project, cfg, monkeypatch):
    sse = b'data: {"choices":[{"delta":{"content":"Xin "}}]}\n\ndata: {"choices":[{"delta":{"content":"ch\u00e0o"},"finish_reason":"stop"}],"usage":{"total_tokens":3}}\n\ndata: [DONE]\n\n'
    c = _client(project, cfg, lambda req: httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"}), monkeypatch)
    deltas = []
    r = c.chat("writer", MSG, stream=True, on_delta=deltas.append)
    assert deltas == ["Xin ", "chào"] and r.text == "Xin chào" and r.finish_reason == "stop"

def test_embed(project, cfg, monkeypatch):
    seen = {}
    def handler(req):
        seen["url"] = str(req.url); seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})
    c = _client(project, cfg, handler, monkeypatch)
    assert c.embed("embed", ["xin chào"]) == [[0.1, 0.2]]
    assert seen["url"].endswith("/embeddings") and seen["body"]["model"] == "bge-m3"
    assert c.calls == 0
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_providers.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.providers`).

- [ ] **Step 3: Cài đặt**

- `RunLog`: `dir.mkdir(parents=True, exist_ok=True)`; tên file gọi trùng role → thêm `.2`, `.3`; `record_chat` ghi `<name>.request.json` (`json.dumps(request, ensure_ascii=False, indent=2)`), `<name>.response.md` (UTF-8, ghi đè), `<name>.usage.json` (`result.usage`, `finish_reason`).
- `LLMClient`: tạo `httpx.Client(transport=transport)` trong `__init__`; URL = `base_url.rstrip("/") + "/chat/completions"`. `chat`:
  1. `model = cfg.require_model(role)`; `provider = cfg.provider_for(model)`.
  2. Nếu `self.calls >= cfg.limits.max_api_calls_per_command` → `BudgetExceededError` (trước mọi HTTP). Tăng `self.calls`.
  3. Nếu `provider.api_key_env` khác rỗng mà `os.environ.get(...)` rỗng → `ProviderError("Thiếu biến môi trường {env} cho provider {provider}")`.
  4. Payload: `model.name`, `messages`, `temperature`, `top_p`, `max_tokens` (nếu có), `stream`: `model.stream if stream is None else stream`.
  5. Gửi request; retry tối đa `cfg.limits.max_retries` khi status 429/5xx hoặc `httpx.TimeoutException`/`httpx.TransportError`: chờ `Retry-After` (float giây) nếu có, không thì `2 ** lần_thử` (lần đầu = 1s), gọi `self._sleep`. Hết lượt → `ProviderError` kèm status/đoạn đầu body (tiếng Việt). 4xx khác không retry.
  6. Non-stream: `choices[0].message.content`; `None`/rỗng sau strip → `ProviderError("Phản hồi rỗng hoặc bị chặn")`. Stream: dùng `client.stream("POST", ...)`, đọc `iter_lines()`, bỏ qua dòng trống/không bắt đầu `data:`; `[DONE]` dừng; JSON từng dòng, nối `choices[0].delta.content` nếu khác None, gọi `on_delta(delta)`; lưu `finish_reason`, `usage` nếu có. Ghép xong rỗng → `ProviderError`.
  7. Ghi RunLog (request không có header/key) rồi trả `ChatResult`.
  `embed`: role `"embed"`; payload `{"model": model.name, "input": texts}` tới `/embeddings`; sắp xếp `data` theo `index`; lỗi/retry như chat (không tăng `calls`).

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_providers.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: OpenAI-compatible LLM client with retries, budget and run log"
```

---

### Task 5: Tìm kiếm (chunk + BM25 SQLite FTS5 + embedding tuỳ chọn + RRF)

**Files:**
- Create: `src/novelharness/retrieval.py`
- Test: `tests/test_retrieval.py`

**Interfaces:**
- Produces:
  - `@dataclass Chunk(id: str, path: str, heading: str, text: str, tokens: int)`; `@dataclass ChunkHit(chunk: Chunk, score: float)`.
  - `chunk_text(path: str, text: str, *, kind: str = "doc") -> list[Chunk]` (`kind` ∈ `{"doc", "chapter"}`).
  - `iter_indexable_files(story: Story) -> list[tuple[str, str]]` trả `(rel_path, kind)`: `bible/**/*.md` + `outline/arcs/*.md` (doc), `chapters/ch-[0-9][0-9][0-9].md` (chapter). Không lấy beats, state, draft, report, index.
  - `class SearchIndex(db_path: Path)` với `last_warning: str | None`; `ensure(story: Story) -> None`; `rebuild(story: Story) -> int` (trả số chunk); `search(query: str, *, exclude: set[str] | None = None, limit: int = 10, embedder: Callable[[list[str]], list[list[float]]] | None = None, embed_model: str = "") -> list[ChunkHit]`.

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_retrieval.py
from conftest import add_entity, add_chapter
from novelharness.retrieval import SearchIndex, chunk_text
from novelharness.story import Story
from novelharness.frontmatter import normalize_text

def test_chunk_doc_by_headings_and_cap_size():
    text = "# Lâm Thanh\n\n## Ngoại hình\nCao gầy.\n\n## Quá khứ\n" + ("cô nhớ ánh đèn bến cảng mỗi đêm. " * 120)
    chunks = chunk_text("bible/characters/lam-thanh.md", text)
    assert {c.heading for c in chunks} == {"", "Ngoại hình", "Quá khứ"}
    assert len([c for c in chunks if c.heading == "Quá khứ"]) > 1        # đoạn dài bị chẻ
    assert all(c.tokens <= 600 for c in chunks)
    assert chunks[0].id == "bible/characters/lam-thanh.md#0"

def test_chunk_chapter_paragraphs():
    text = "Đoạn một.\n\n" + ("Đoạn dài " * 150) + "\n\nĐoạn cuối."
    chunks = chunk_text("chapters/ch-002.md", text, kind="chapter")
    assert len(chunks) >= 2 and all(c.tokens <= 600 for c in chunks)
    assert chunks[0].id == "chapters/ch-002.md#p0"

def test_lexical_search_ensure_rebuild_and_exclude(project):
    add_entity(project, "character", "lam-thanh", "Lâm Thanh", [], "nữ phóng viên",
               body="# Lâm Thanh\n\nLâm Thanh tìm lá thư trong ngăn kéo.")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng",
               body="# Bến Cảng\n\nBến cảng về đêm rất vắng.")
    add_chapter(project, 1, "Mở đầu", "Rồng xuất hiện trên bầu trời.")
    story = Story(project / "story")
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    assert idx.rebuild(story) >= 4
    hits = idx.search("lam thanh", limit=5)
    assert hits and hits[0].chunk.path == "bible/characters/lam-thanh.md"
    hits2 = idx.search("ngăn kéo", exclude={"bible/characters/lam-thanh.md"}, limit=5)
    assert all(h.chunk.path != "bible/characters/lam-thanh.md" for h in hits2)
    add_entity(project, "item", "la-thu", "Lá thư", [], "thư cũ", body="# Lá thư\n\nPhong thư niêm sáp đỏ.")
    idx.ensure(story)                                   # tự rebuild khi file đổi
    hits3 = idx.search("niêm sáp", limit=3)
    assert hits3 and hits3[0].chunk.path == "bible/items/la-thu.md"
    assert idx.search("và là của", limit=3) == []       # toàn stopword

def test_semantic_rrf_and_fallback_warning(project):
    add_entity(project, "location", "nui-tuyet", "Núi Tuyết", [], "nơi lạnh", body="# Núi Tuyết\n\nBăng giá phủ kín.")
    add_entity(project, "location", "ben-cang", "Bến Cảng", [], "khu cảng", body="# Bến Cảng\n\nTàu thuyền neo đậu.")
    story = Story(project / "story")
    idx = SearchIndex(project / ".harness" / "search.sqlite")
    def emb(texts):
        out = []
        for t in texts:
            n = normalize_text(t)
            out.append([1.0, 0.0] if any(k in n for k in ("tuyet", "bang", "lanh")) else [0.0, 1.0])
        return out
    hits = idx.search("lạnh", limit=2, embedder=emb, embed_model="fake")  # BM25 không khớp, semantic khớp
    assert hits and hits[0].chunk.path == "bible/locations/nui-tuyet.md"
    def bad(texts):
        raise RuntimeError("ollama chết")
    hits2 = idx.search("Tàu thuyền", limit=2, embedder=bad, embed_model="fake")
    assert hits2 and hits2[0].chunk.path == "bible/locations/ben-cang.md"
    assert idx.last_warning                                 # fallback BM25 + cảnh báo
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_retrieval.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.retrieval`).

- [ ] **Step 3: Cài đặt**

- `chunk_text`:
  - `doc`: tách tại dòng khớp `^#{2,6}\s+(.+)$`; phần trước heading đầu → `heading=""`; mỗi section: `text = heading_line + "\n" + body.strip()`. Nếu `estimate_tokens(text) > 600`: gom đoạn (tách theo dòng trống) thành từng piece ≤ 500 token; piece đầu giữ heading gốc, piece sau mở đầu bằng `f"## {heading} (tiếp)\n"`; heading của chunk vẫn là tên section. Section rỗng bỏ. `id = f"{path}#{i}"`, `i` đếm từ 0.
  - `chapter`: gom đoạn theo dòng trống, thêm dần đến khi vượt 500 token thì chốt chunk (đoạn đơn lẻ > 500 token bị chẻ theo từ); `heading=""`; `id = f"{path}#p{i}"`.
  - `tokens = estimate_tokens(text)` cho mọi chunk.
- `SearchIndex`: mở sqlite3 (`db_path.parent.mkdir(parents=True, exist_ok=True)`), tạo bảng nếu thiếu: `meta(key TEXT PRIMARY KEY, value TEXT)`, `chunks(id TEXT PRIMARY KEY, path TEXT, heading TEXT, text TEXT, tokens INTEGER)`, `chunks_fts USING fts5(id UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')`, `vectors(id TEXT, model TEXT, vec BLOB, PRIMARY KEY(id, model))`.
  - `signature(story)` = `json.dumps([(rel, size, mtime_ns) ...])` của `iter_indexable_files` (sắp theo rel).
  - `rebuild`: xoá sạch 3 bảng chunks/fts/vectors, chunk mọi file (`read_doc(path).body` + toàn bộ file? dùng `read_doc(...).body`), insert chunks + fts, lưu signature, trả số chunk.
  - `ensure`: nếu signature khác meta → `rebuild`.
  - `search`: đặt `last_warning = None`. Query tokens = `[w for w in words(query) if w not in VI_STOPWORDS][:30]`; rỗng → `[]`. BM25: `SELECT c.*, bm25(chunks_fts) AS rank FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.id WHERE chunks_fts MATCH ? ORDER BY rank LIMIT ?`, match = `" OR ".join(f'"{w}"' for w in tokens)`, fetch `limit*3`; lọc `exclude`; score = `-rank`; list xếp theo score giảm dần, tie-break theo `chunk.id`.
  - Semantic (chỉ khi `embedder` khác None và `embed_model` khác rỗng): tìm chunk chưa có vector cho model → embed theo lô 32 với input `f"{heading}\n{text}"`, lưu `array('f', vec).tobytes()`; lỗi bất kỳ → `last_warning = f"Bỏ qua tìm kiếm ngữ nghĩa: {e}"`, không dùng semantic. Embed query → cosine với mọi vector của model (lọc exclude), lấy `limit*3` cao nhất.
  - Fusion: nếu có semantic: RRF `score = Σ 1/(60 + rank)` (rank bắt đầu 1) trên hai danh sách; nếu chỉ BM25: giữ score BM25. Trả `limit` `ChunkHit` (score giảm dần, tie-break `chunk.id`).

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_retrieval.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: chunking and hybrid lexical/semantic retrieval with SQLite FTS5"
```

---

### Task 6: Dựng ngữ cảnh nền (deterministic) + render prompt

**Files:**
- Create: `src/novelharness/context.py`
- Modify: `tests/conftest.py` (thêm `write_beat`, `setup_basic_story`)
- Test: `tests/test_context.py`

**Interfaces:**
- Produces (trong `context.py`):
  - `@dataclass ChunkRef(path: str, heading: str | None, text: str, tokens: int, reason: str)`; `@dataclass LookupOutcome(requested: list[str], added: list[ChunkRef], rejected: list[str], warning: str | None)` (đều có default rỗng/None); `@dataclass BeatInfo(chapter: int, title: str, pov: str, target_words: int, arc: int | None, entities: list[str], status: str, body: str)`.
  - `@dataclass WriteContext`: `chapter: int`, `beat: BeatInfo`, `style: str`, `rules: str`, `premise: str`, `state_summary: str`, `state_threads: str`, `character_states: str`, `entities: list[ChunkRef]`, `retrieved: list[ChunkRef]`, `lookup_files: list[ChunkRef]`, `previous_tail: str`, `previous_path: str | None`, `warnings: list[str]`, `all_sources: list[str]`, `lookup: LookupOutcome | None`, `total_tokens: int` (default cho các trường không bắt buộc như trong ngoặc).
  - `load_beat(story: Story, chapter: int) -> BeatInfo`: thiếu file → `HarnessError("Chưa có file beat cho chương {n}: {rel}")`; body rỗng sau strip → `HarnessError("Beat chương {n} đang rỗng: {rel}")`; `target_words = int(meta.get("target_words") or 2000)`.
  - `tail_text(text: str, max_tokens: int = 700) -> str`; `select_character_states(text: str, names: list[str], *, whole_threshold: int = 800) -> str`.
  - `trim_to_budget(text: str, max_tokens: int) -> tuple[str, int]`: cắt theo đoạn văn cho vừa `max_tokens`; nếu cắt thì nối thêm `"\n…(còn tiếp, chưa nạp hết)"`; không còn gì vừa → `("", 0)`. Trả `(text, estimate_tokens(text))`.
  - `append_lookup_ref(ctx: WriteContext, rel: str, body: str, *, max_total_tokens: int) -> WriteContext`: trả bản copy mới; nếu `sum(tokens of lookup_files) >= max_total_tokens` → trả nguyên; ngược lại `trim_to_budget(body, remaining)`, rỗng thì trả nguyên; thêm `ChunkRef(rel, None, text, tokens, "lookup")` vào `lookup_files`, thêm `rel` vào `all_sources` (nếu chưa có), cập nhật `total_tokens`.
  - `build_base_context(story: Story, cfg: Config, chapter: int, *, search: SearchIndex | None = None, embedder: Callable[[list[str]], list[list[float]]] | None = None) -> WriteContext`.
  - `render_user_message(ctx: WriteContext, language: str = "vi") -> str`; `render_lookup_message(ctx: WriteContext, index_text: str, max_files: int) -> str`; `render_context_summary(ctx: WriteContext, cfg: Config) -> str`.

- [ ] **Step 1: Thêm helper vào `tests/conftest.py`**

```python
from novelharness.frontmatter import write_doc
from novelharness.story import Story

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
```

- [ ] **Step 2: Viết test thất bại**

```python
# tests/test_context.py
import pytest
from conftest import add_entity, add_chapter, write_beat, setup_basic_story
from novelharness.context import (load_beat, select_character_states, build_base_context,
                                  render_user_message, render_lookup_message, render_context_summary)
from novelharness.retrieval import SearchIndex
from novelharness.tokens import estimate_tokens, effective_budget
from novelharness.errors import HarnessError, ContextBudgetError
from novelharness.frontmatter import Doc, write_doc

def test_load_beat_and_errors(project):
    story = setup_basic_story(project)
    b = load_beat(story, 2)
    assert (b.chapter, b.title, b.pov, b.target_words, b.entities, b.arc, b.status) == \
        (2, "Lá thư", "Lâm Thanh", 2200, ["Bến Cảng"], 1, "planned")
    with pytest.raises(HarnessError, match="ch-009.beats.md"):
        load_beat(story, 9)
    write_doc(story.beats(3), Doc({"chapter": 3}, "   "))
    with pytest.raises(HarnessError, match="rỗng"):
        load_beat(story, 3)

def test_select_character_states_threshold_and_filter():
    text = "# DS\n\n### Lâm Thanh\n- Vị trí: A\n\n### Người Khác\n- Vị trí: B\n"
    assert select_character_states(text, ["Lâm Thanh"], whole_threshold=1000) == text
    filtered = select_character_states(text, ["Lâm Thanh"], whole_threshold=0)
    assert "### Lâm Thanh" in filtered and "Người Khác" not in filtered

def test_build_context_blocks_entities_and_retrieval(project, cfg):
    story = setup_basic_story(project)
    idx = SearchIndex(cfg.cache_dir / "search.sqlite")
    ctx = build_base_context(story, cfg, 2, search=idx)
    assert [e.path for e in ctx.entities] == [
        "bible/characters/lam-thanh.md", "bible/locations/ben-cang.md", "bible/items/la-thu.md"]
    assert ctx.entities[0].reason == "pov" and ctx.entities[1].reason == "explicit"
    assert ctx.retrieved and all(r.path not in {e.path for e in ctx.entities} for r in ctx.retrieved)
    assert "bible/characters/tran-minh.md" in ctx.all_sources     # vào từ tìm kiếm
    msg = render_user_message(ctx, "vi")
    for tag in ["<van_phong>", "<quy_tac>", "<tien_de>", "<trang_thai>", "<nhan_vat>",
                "<beat>", "<tai_lieu_tim_duoc>", "<doan_truoc>", "<yeu_cau>"]:
        assert tag in msg
    assert "<!-- nguồn: bible/characters/lam-thanh.md -->" in msg
    assert "Vị trí: Bến Cảng" in msg and "### Người Khác" not in msg
    assert "POV: Lâm Thanh" in msg and "Khoảng 2200 từ" in msg
    summary = render_context_summary(ctx, cfg)
    assert "Chương 2" in summary and "bible/characters/lam-thanh.md" in summary and "pov" in summary

def test_missing_previous_chapter_is_fine(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 4, "Nhảy cóc", "Lâm Thanh", [], "1. Một cảnh mới.")
    ctx = build_base_context(story, cfg, 4)
    assert ctx.previous_tail == "" and "<doan_truoc>" not in render_user_message(ctx, "vi")

def test_budget_trim_retrieval_before_entities_and_error(project, cfg):
    story = setup_basic_story(project)
    add_entity(project, "character", "phu", "Người Phụ", [], "phụ", body="# Người Phụ\n\n" + ("bến cảng " * 200))
    idx = SearchIndex(cfg.cache_dir / "search.sqlite")
    full = build_base_context(story, cfg, 2, search=idx)
    assert full.retrieved
    cfg.budget.context_tokens = int(full.total_tokens / 0.9) - 30
    trimmed = build_base_context(story, cfg, 2, search=idx)
    assert trimmed.total_tokens <= effective_budget(cfg.budget.context_tokens)
    assert len(trimmed.retrieved) < len(full.retrieved)
    assert [e.path for e in trimmed.entities] == [e.path for e in full.entities]
    assert ctx_has(trimmed, "Vị trí: Bến Cảng")
    cfg.budget.context_tokens = 10
    with pytest.raises(ContextBudgetError):
        build_base_context(story, cfg, 2, search=idx)

def ctx_has(ctx, needle):
    return needle in render_user_message(ctx, "vi")

def test_render_lookup_message_lists_index_and_limit(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    msg = render_lookup_message(ctx, "- bible/characters/tran-minh.md — Trần Minh", 5)
    assert "<muc_luc>" in msg and "Trần Minh" in msg and "<da_nap>" in msg
    assert "bible/characters/lam-thanh.md" in msg and "tối đa 5" in msg
```

- [ ] **Step 3: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_context.py -q`
Expected: FAIL (`ImportError` / `ModuleNotFoundError: novelharness.context`).

- [ ] **Step 4: Cài đặt `context.py`**

- `tail_text`: tách đoạn theo dòng trống; lấy từ cuối lên đến khi đủ `max_tokens` (đoạn cuối cùng vượt → cắt bớt đầu đoạn đó theo từ); trả phần đã lấy (giữ thứ tự).
- `select_character_states`: nếu `text` rỗng → `""`; nếu `whole_threshold > 0` và `estimate_tokens(text) <= whole_threshold` → trả nguyên `text`; nếu không có `### ` → trả nguyên; ngược lại giữ phần mở đầu (trước `### ` đầu tiên) + các section `### <Tên>` có `normalize_text(Tên)` thuộc tập `normalize_text(n)` của `names`. `whole_threshold=0` ép lọc.
- `build_base_context`:
  1. `beat = load_beat(story, chapter)`; `entries = collect_entries(story)`; đọc `style` (thiếu → `HarnessError`), `rules`, `premise`, `state/summary.md`, `state/threads.md`, `state/character-states.md` (thiếu → `""`).
  2. Tên nhân vật liên quan: các entry thực thể khớp `find_mentions(beat.body, entries)`, `find_by_name(beat.pov, entries)`, `find_by_name(e, entries)` cho từng `e` trong `beat.entities` (giữ thứ tự: **pov → explicit entities → beat mentions**, dedupe). Với mỗi entry này lấy mọi `title + aliases` làm `state_names`; `character_states = select_character_states(raw_states, state_names)`.
  3. `entities`: `ChunkRef(path=rel, heading=None, text=read_doc(path).body, tokens, reason)` với reason `"pov" | "explicit" | "beat"`.
  4. `previous`: nếu `story.chapter(chapter - 1)` tồn tại → `tail_text(body, 700)`, `previous_path = rel`; không thì `""`/`None`.
  5. Retrieval (nếu `search`): `search.ensure(story)`; query = `beat.body + "\n" + " ".join(names) + "\n" + previous_tail`; `embed_model = cfg.models["embed"].name if "embed" in cfg.models and embedder else ""`; `hits = search.search(query, exclude={mọi path đã nạp + state + previous_path}, limit=30, embedder=embedder, embed_model=embed_model)`; thêm dần `ChunkRef(hit.chunk.path, hit.chunk.heading, hit.chunk.text, hit.chunk.tokens, "search")` khi tổng token ≤ `cfg.budget.retrieval_tokens`; nếu `search.last_warning` → thêm vào `warnings`.
  6. Sắp `all_sources` (unique, giữ thứ tự): style, rules, premise, state/summary.md, state/threads.md, state/character-states.md (chỉ file có nội dung dùng), entities, previous_path, retrieved paths. `total_tokens = estimate_tokens(render_user_message(ctx, cfg.language))`.
  7. Cắt cho vừa `effective_budget(cfg.budget.context_tokens)`; lặp: bỏ `retrieved` từ cuối → bỏ `entities` từ cuối (chỉ còn ít nhất 0; thứ tự ưu tiên giữ là đầu danh sách) → đổi `character_states` sang `select_character_states(raw_states, pov+explicit names, whole_threshold=0)` → `premise = ""` → `state_threads = ""` → `state_summary = ""`; mỗi lần tính lại nguồn + `total_tokens`. Nếu vẫn vượt (chỉ còn style, rules, beat, previous_tail) → `ContextBudgetError("Ngữ cảnh tối thiểu vượt ngân sách ...")`. Không bao giờ cắt style/rules/beat/previous_tail.
- `render_user_message(ctx, language)`: ghép đúng thứ tự các khối, bỏ khối rỗng (trừ `<yeu_cau>`):
  - `<van_phong>{style}</van_phong>`, `<quy_tac>{rules}</quy_tac>`, `<tien_de>{premise}</tien_de>`
  - `<trang_thai>` gồm các phần có nội dung, mỗi phần mở đầu bằng `<!-- nguồn: state/summary.md -->` (tương tự `state/threads.md`, `state/character-states.md`).
  - `<nhan_vat>` mỗi entity: `<!-- nguồn: {path} -->\n{text}`.
  - `<beat>\n{beat.body}\n</beat>`.
  - `<tai_lieu_tim_duoc>` (nếu có retrieved hoặc lookup_files): mỗi ref `<!-- nguồn: {path}{'#'+heading nếu có} -->\n{text}`; retrieved trước, lookup_files sau.
  - `<doan_truoc>` (nếu có).
  - `<yeu_cau>\nViết chương {chapter}{': '+title nếu có}. POV: {pov hoặc 'theo beat'}. Khoảng {target_words} từ. Ngôn ngữ: {language}. Chỉ viết đúng các beat đã cho; không thêm sự kiện trọng đại ngoài beat; chỉ dùng thông tin trong hồ sơ; không giải thích hay ghi chú ngoài truyện.\n</yeu_cau>`.
- `render_lookup_message`: `<da_nap>` (mỗi path trong `all_sources` một dòng), `<beat>`, `<muc_luc>{index_text}</muc_luc>`, dòng cuối: `Trả về đúng một JSON dạng {"files": ["đường_dẫn", ...]} gồm tối đa {max_files} đường dẫn có trong mục lục còn thiếu để viết chương; nếu đủ thông tin trả {"files": []}.`
- `render_context_summary`: dòng đầu `Chương {n} — {title} (POV: {pov}, ~{target_words} từ, beat: {status})`; dòng ngân sách `Ngân sách: {total_tokens}/{context_tokens} token (hiệu dụng {effective})`; sau đó mỗi nguồn một dòng dạng `- [{reason}] {path}: {tokens} token` cho style/rules/premise/state/entities/retrieved/lookup/previous.

- [ ] **Step 5: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_context.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src tests
git commit -m "feat: deterministic context builder with budget trimming and prompt rendering"
```

---

### Task 7: Lookup-pass và lệnh viết chương

**Files:**
- Create: `src/novelharness/lookup.py`, `writer.py`, `tests/fakes.py`
- Modify: `src/novelharness/runs.py` (thêm `backup_file`)
- Test: `tests/test_lookup_write.py`

**Interfaces:**
- Produces:
  - `runs.py`: `backup_file(cache_dir: Path, src: Path) -> Path | None`: nếu `src` không tồn tại → `None`; ngược lại copy sang `cache_dir/history/` với tên `<YYYYMMDD-HHMMSS-mmm>-<src.name>` (trùng thì thêm `-2`…), trả path mới. (Copy nhị phân, giữ nguyên nội dung.)
  - `tests/fakes.py`: `class FakeLLM`: `queue(role, text_or_exception, finish_reason="stop")`, `calls: list[dict]`, `chat(role, messages, *, max_tokens=None, stream=None, on_delta=None) -> ChatResult` (nếu mục kế tiếp là Exception → raise; gọi `on_delta(text)` nếu có), `embed(role, texts)` raise `ProviderError`.
  - `lookup.py`: `apply_lookup(ctx: WriteContext, story: Story, cfg: Config, client: LLMClient) -> WriteContext`.
  - `writer.py`: `@dataclass WriteResult(chapter: int, draft_path: Path, context: WriteContext, finish_reason: str | None, usage: dict, warnings: list[str], truncated: bool)`; `count_words(text: str) -> int` (`len(text.split())`); `write_chapter(story: Story, cfg: Config, chapter: int, *, client: LLMClient, lookup: str = "auto", search: SearchIndex | None = None, embedder=None, stream_out: Callable[[str], None] | None = None) -> WriteResult`.

- [ ] **Step 1: Viết `tests/fakes.py` và test thất bại**

```python
# tests/fakes.py
from novelharness.providers import ChatResult
from novelharness.errors import ProviderError

class FakeLLM:
    def __init__(self):
        self.replies = {}
        self.calls = []
    def queue(self, role, text, finish_reason="stop"):
        self.replies.setdefault(role, []).append((text, finish_reason))
    def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
        self.calls.append({"role": role, "messages": messages, "max_tokens": max_tokens, "stream": stream})
        if not self.replies.get(role):
            raise AssertionError(f"FakeLLM không có phản hồi cho {role}")
        item = self.replies[role].pop(0)
        if isinstance(item, Exception):
            raise item
        text, finish_reason = item
        if on_delta is not None:
            on_delta(text)
        return ChatResult(text=text, finish_reason=finish_reason, usage={"total_tokens": 1})
    def embed(self, role, texts):
        raise ProviderError("FakeLLM không hỗ trợ embed")
```

```python
# tests/test_lookup_write.py
import pytest
from pathlib import Path
from conftest import add_entity, setup_basic_story
from fakes import FakeLLM
from novelharness.context import build_base_context, render_user_message
from novelharness.lookup import apply_lookup
from novelharness.writer import write_chapter, count_words
from novelharness.frontmatter import read_doc, Doc, write_doc
from novelharness.errors import ProviderError

def test_lookup_adds_valid_files_and_rejects_bad(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM()
    fake.queue("lookup", '```json\n{"files": ["bible/characters/tran-minh.md", "bible/khong-co.md", "bible/characters/lam-thanh.md", "../config.toml"]}\n```')
    new = apply_lookup(ctx, story, cfg, fake)
    assert [r.path for r in new.lookup_files] == ["bible/characters/tran-minh.md"]
    assert set(new.lookup.rejected) == {"bible/khong-co.md", "bible/characters/lam-thanh.md", "../config.toml"}
    assert new.lookup.requested[0] == "bible/characters/tran-minh.md"
    msg = render_user_message(new, cfg.language)
    assert "<!-- nguồn: bible/characters/tran-minh.md -->" in msg
    assert "bible/characters/tran-minh.md" in new.all_sources
    assert new.lookup_files[0].reason == "lookup" and new.lookup_files[0].heading is None
    assert "bible/characters/tran-minh.md" not in fake.calls[0]["messages"][1]["content"].split("<muc_luc>")[1]

def test_lookup_bad_json_or_provider_error_never_blocks(project, cfg):
    story = setup_basic_story(project)
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM(); fake.queue("lookup", "xin lỗi tôi không biết")
    new = apply_lookup(ctx, story, cfg, fake)
    assert new.lookup.warning and new.lookup_files == [] and new.entities == ctx.entities
    assert new.warnings and "lookup" in new.warnings[-1].lower()
    fake.queue("lookup", ProviderError("hết quota"))
    new2 = apply_lookup(ctx, story, cfg, fake)
    assert new2.lookup.warning and "hết quota" in new2.lookup.warning and new2.lookup_files == []

def test_lookup_respects_max_files_and_token_budget(project, cfg):
    story = setup_basic_story(project)
    long_body = "# {n}\n\n" + ("một đoạn văn dài kể về quá khứ ở bến cảng. " * 60)
    for i in range(4):
        add_entity(project, "item", f"vat-{i}", f"Vật {i}", [], "đồ cũ", body=long_body.format(n=f"Vật {i}"))
    cfg.budget.lookup_max_files = 2
    cfg.budget.lookup_tokens = 120
    ctx = build_base_context(story, cfg, 2)
    fake = FakeLLM()
    fake.queue("lookup", '{"files": ["bible/items/vat-0.md", "bible/items/vat-1.md", "bible/items/vat-2.md"]}')
    new = apply_lookup(ctx, story, cfg, fake)
    assert len(new.lookup_files) == 2
    assert sum(r.tokens for r in new.lookup_files) <= 120
    assert new.lookup_files[0].text.endswith("…(còn tiếp, chưa nạp hết)")

def test_write_chapter_saves_draft_backup_and_sources(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM()
    fake.queue("lookup", '{"files": []}')
    fake.queue("writer", "Chương văn bản.\n\n" * 60)
    res = write_chapter(story, cfg, 2, client=fake, lookup="auto")
    assert res.draft_path == story.draft(2) and res.truncated is False
    doc = read_doc(story.draft(2))
    assert doc.meta["chapter"] == 2 and doc.meta["status"] == "draft"
    assert doc.meta["words"] == count_words(doc.body)
    assert "bible/characters/lam-thanh.md" in doc.meta["sources"] and "state/summary.md" in doc.meta["sources"]
    assert [c["role"] for c in fake.calls] == ["lookup", "writer"]
    old = doc.body
    fake.queue("writer", "Bản mới.")
    write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert read_doc(story.draft(2)).body.strip() == "Bản mới."
    backups = list((cfg.cache_dir / "history").glob("*ch-002.draft.md"))
    assert backups and backups[0].read_text("utf-8").strip() == old.strip()

def test_write_off_skips_lookup_and_length_warns(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM(); fake.queue("writer", "Đoạn bị cắt", finish_reason="length")
    res = write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert [c["role"] for c in fake.calls] == ["writer"]
    assert res.truncated and any("cắt" in w.lower() for w in res.warnings)

def test_write_provider_error_keeps_existing_draft(project, cfg):
    story = setup_basic_story(project)
    story.draft(2).write_text("BẢN CŨ", "utf-8")
    fake = FakeLLM(); fake.queue("writer", ProviderError("API chết"))
    with pytest.raises(ProviderError):
        write_chapter(story, cfg, 2, client=fake, lookup="off")
    assert story.draft(2).read_text("utf-8") == "BẢN CŨ"
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_lookup_write.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.lookup`).

- [ ] **Step 3: Cài đặt `backup_file`, `lookup.py`, `writer.py`**

- `backup_file`: dùng `datetime.now()` + `time.time_ns() % 1_000_000` cho phần mili giây; `shutil.copy2`; tạo `history/` nếu thiếu.
- `apply_lookup`:
  1. Lấy `entries = collect_entries(story)`; `loaded = set(ctx.all_sources) | {e.path for e in ctx.entities} | {r.path for r in ctx.retrieved}`; `remaining_entries = [e for e in entries if e.path not in loaded]`; `index_text = render_index(remaining_entries, cfg.budget.index_tokens)`.
  2. messages = `[{"role":"system","content":load_prompt(cfg.root,"lookup")}, {"role":"user","content":render_lookup_message(ctx, index_text, cfg.budget.lookup_max_files)}]`; gọi `client.chat("lookup", messages, max_tokens=300, stream=False)`.
  3. `data = extract_json(result.text)`; `files = data.get("files")` (không phải list → warning). Chuẩn hoá từng mục: `str.strip().replace("\\", "/")`, bỏ `./` đầu. Hợp lệ khi path thuộc `{e.path for e in entries}` và chưa nạp; còn lại ghi vào `rejected` (kể cả đã nạp, không tồn tại, đường dẫn ngoài). Duyệt theo thứ tự, tối đa `cfg.budget.lookup_max_files` mục hợp lệ; mỗi mục: `body = read_doc(story.resolve(rel)).body`; `new_ctx = append_lookup_ref(new_ctx, rel, body, max_total_tokens=cfg.budget.lookup_tokens)`; nếu `lookup_files` không tăng → ngừng (hết ngân sách).
  4. Gán `new_ctx.lookup = LookupOutcome(requested=raw_files_list, added=added_refs, rejected=rejected, warning=None)`; `total_tokens` cập nhật.
  5. Bắt `(JsonParseError, ProviderError, ConfigError)` → trả context copy với `lookup = LookupOutcome([], [], [], warning=str(e))` và nối vào `warnings`: `f"Bỏ qua lượt lookup: {e}"`. Không bắt `BudgetExceededError`.
- `write_chapter`:
  1. `ctx = build_base_context(story, cfg, chapter, search=search, embedder=embedder)`; nếu `lookup == "auto"` → `ctx = apply_lookup(ctx, story, cfg, client)`; nếu `lookup` khác `"auto"|"off"` → `ValueError`.
  2. system = `load_prompt(cfg.root, "write")`; user = `render_user_message(ctx, cfg.language)`; nếu `getattr(client, "runlog", None)` → `client.runlog.save("context.md", user)`.
  3. `max_tokens = ctx.beat.target_words * 3 + 200`; `result = client.chat("writer", [{"role":"system","content":system},{"role":"user","content":user}], max_tokens=max_tokens, stream=None, on_delta=stream_out)` — truyền `stream=None` để client dùng `cfg.models["writer"].stream`? Không: `stream` mặc định None đã lấy từ model config; truyền tường minh `stream=None` là đúng.
  4. `text = result.text.strip()`; nếu rỗng → `ProviderError`. `draft = story.draft(chapter)`; `backup_file(cfg.cache_dir, draft)`; meta draft = `{"chapter": chapter, "title": ctx.beat.title, "pov": ctx.beat.pov, "status": "draft", "words": count_words(text), "generated": date.today().isoformat(), "sources": list(ctx.all_sources)}`; `write_doc(draft, Doc(meta, text + "\n"))`.
  5. `truncated = result.finish_reason == "length"`; warnings copy từ `ctx.warnings`; thêm `"Chương có thể bị cắt vì chạm trần token đầu ra (finish_reason=length)."` nếu truncated. Trả `WriteResult`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_lookup_write.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: lookup pass and chapter writing pipeline"
```

---

### Task 8: Kiểm tra rẻ (code + model local) và báo cáo

**Files:**
- Create: `src/novelharness/checks.py`
- Test: `tests/test_checks.py`

**Interfaces:**
- Produces:
  - `@dataclass Issue(source: str, kind: str, excerpt: str, message: str, suggestion: str = "")` (`source` ∈ `{"code", "model"}`).
  - `@dataclass CheckResult(chapter: int, conclusion: str, issues: list[Issue], warnings: list[str], report_path: Path | None = None)` (`conclusion` ∈ `{"ok", "can_sua"}`).
  - `CODE_KINDS = ("do_dai", "lap", "ten", "banned_word")`; `MODEL_KINDS = ("mau_thuan", "ten", "pov", "thieu_beat", "lap")`.
  - `deterministic_checks(text: str, *, target_words: int, entries: list[IndexEntry], banned_words: Sequence[str] = ()) -> list[Issue]`.
  - `build_check_message(story: Story, chapter: int, draft_text: str, entries: list[IndexEntry]) -> str`.
  - `run_check(story: Story, cfg: Config, chapter: int, *, client=None, search=None) -> CheckResult` (ghi `chapters/ch-NNN.report.md`).
  - `render_report(result: CheckResult, context_sources: list[str]) -> str` (trả toàn bộ nội dung file báo cáo, có frontmatter); `read_report(path: Path) -> CheckResult` (`report_path=path`).

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_checks.py
import pytest
from conftest import setup_basic_story, write_beat
from fakes import FakeLLM
from novelharness.checks import deterministic_checks, run_check, read_report
from novelharness.index import collect_entries
from novelharness.frontmatter import Doc, write_doc, read_doc
from novelharness.errors import ProviderError

def test_deterministic_checks(project):
    story = setup_basic_story(project)
    entries = collect_entries(story)
    text = "Lâm Thành nhìn trời. " + "anh ấy bước đi rất chậm. " * 4 + "cô ấy cấm kỵ."
    issues = deterministic_checks(text, target_words=200, entries=entries, banned_words=["cấm kỵ"])
    kinds = {i.kind for i in issues}
    assert {"do_dai", "ten", "banned_word", "lap"} <= kinds
    name_issue = next(i for i in issues if i.kind == "ten")
    assert "Lâm Thành" in name_issue.excerpt and "Lâm Thanh" in name_issue.message
    rep = deterministic_checks("gió thổi qua hàng cây. " * 3, target_words=15, entries=[])
    assert any(i.kind == "lap" and "gió thổi qua" in i.message for i in rep)
    assert not any(i.kind == "ten" for i in deterministic_checks("Lâm Thanh đi. " * 10, target_words=30, entries=entries))

def test_run_check_model_report_roundtrip(project, cfg):
    story = setup_basic_story(project)
    write_beat(project, 2, "Lá thư", "Lâm Thanh", ["Bến Cảng"],
               "1. Lâm Thanh về phòng trọ.\n2. Cô phát hiện lá thư.", target=5)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": ["bible/style.md", "bible/characters/lam-thanh.md"]},
                                 "Lâm Thanh mở ngăn kéo.\n"))
    fake = FakeLLM()
    fake.queue("check", '```json\n{"ket_luan":"can_sua","loi":[{"loai":"mau_thuan","trich_doan":"mở ngăn kéo",'
                        '"van_de":"Ngăn kéo đã bị khoá ở chương 1","goi_y":"Đổi thành tủ quần áo"}]}\n```')
    res = run_check(story, cfg, 2, client=fake)
    assert res.conclusion == "can_sua"
    assert [(i.source, i.kind, i.excerpt, i.message, i.suggestion) for i in res.issues if i.source == "model"] == \
        [("model", "mau_thuan", "mở ngăn kéo", "Ngăn kéo đã bị khoá ở chương 1", "Đổi thành tủ quần áo")]
    assert res.report_path == story.report(2)
    back = read_report(story.report(2))
    assert back.issues == res.issues and back.conclusion == "can_sua" and back.warnings == res.warnings
    assert read_doc(story.report(2)).meta["context_sources"] == ["bible/style.md", "bible/characters/lam-thanh.md"]
    call = fake.calls[0]
    assert call["role"] == "check" and call["max_tokens"] == 800
    msg = call["messages"][1]["content"]
    for needle in ["<beat>", "<quy_tac>", "<trang_thai>", "<ho_so>", "Lâm Thanh mở ngăn kéo"]:
        assert needle in msg

def test_run_check_model_errors_are_warnings(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh mở ngăn kéo.\n"))
    for reply in (ProviderError("ollama chết"), "không phải json"):
        fake = FakeLLM(); fake.queue("check", reply)
        res = run_check(story, cfg, 2, client=fake)
        assert [i for i in res.issues if i.source == "model"] == []
        assert any("model" in w.lower() for w in res.warnings)
        assert story.report(2).exists()
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_checks.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.checks`).

- [ ] **Step 3: Cài đặt `checks.py`**

- `deterministic_checks`:
  - `do_dai`: `w = count_words(text)`; nếu `w < 0.75*target` hoặc `w > 1.25*target` → Issue(`code`, `do_dai`, excerpt = 80 ký tự đầu, message = `"Độ dài {w} từ, lệch mục tiêu {target} từ quá 25%."`).
  - `lap`: `toks = [t for t in words(text)]`; đếm mọi 3-gram và 4-gram có token đầu **và** token cuối không thuộc `VI_STOPWORDS`; bỏ 3-gram nằm trong một 4-gram cũng bị đếm; cụm đếm ≥ 3 → Issue(`code`, `lap`, excerpt = cụm từ, message = `f'Cụm "{cụm}" lặp {count} lần.'`); tối đa 5 issue, xếp count giảm dần.
  - `ten`: với entry thực thể, với từng tên trong `[title] + aliases`: `norm = normalize_text(tên)`; nếu số từ của `norm` là `n`, quét mọi cửa sổ `n` token của `words(text)` (cửa sổ liên tiếp trong token gốc, không cắt qua dấu câu — dùng `re.findall(r"\w+(?:\s+\w+){%d}" % (n-1), text)` trên văn bản gốc); với mỗi cửa sổ `cand`: `cand_norm = normalize_text(cand)`; nếu `cand_norm == norm` → bỏ qua; nếu `normalize_text` của `cand` khác `cand.casefold()` (có dấu) và bỏ dấu bằng nhau (tức `cand_norm == norm`, đã loại) — nói cách khác: điều kiện là **bỏ dấu bằng nhau nhưng chuỗi gốc khác nhau** (vd "Lâm Thành" vs "Lâm Thanh"), HOẶC `len(norm) >= 6` và khoảng cách Levenshtein giữa `cand_norm` và `norm` bằng 1. Candidate đã là tên gọi hợp lệ của bất kỳ entry nào khác → bỏ qua. Gom theo `cand_norm`, mỗi candidate 1 Issue(`code`, `ten`, excerpt=cand, message=`f'Có thể viết sai tên "{tên}" (gặp: "{cand}").'`).
  - `banned_word`: với mỗi từ/cụm trong `banned_words`: tìm không phân biệt hoa thường (biên từ `(?<!\w)…(?!\w)`) trên `text`; có → Issue(`code`, `banned_word`, excerpt = ±20 ký tự quanh vị trí, message = `f'Dùng từ/cụm bị cấm: "{cụm}".'`), mỗi cụm 1 issue.
- `build_check_message`: đọc `bible/rules.md` + `bible/style.md` → `<quy_tac>`; `<beat>` = beat body; `<trang_thai>` = `state/summary.md` + `select_character_states(character-states.md, state_names)` với `state_names` từ các thực thể `find_mentions(draft_text, entries)`; `<ho_so>` = mỗi thực thể được nhắc một dòng `title (aliases): description`; `<chuong_nhap>` = draft_text; dòng cuối: `Kiểm tra chương nháp theo quy tắc trên và trả về đúng JSON theo hệ thống.`
- `run_check`: draft thiếu → `HarnessError`; `beat = load_beat`; `entries = collect_entries`; `banned = read_doc(style).meta.get("banned_words", [])`; `issues = deterministic_checks(...)`; `warnings = []`. Nếu `client is None` → warning `"Bỏ qua kiểm tra bằng model: không có client."`. Ngược lại: `try`: `cfg.require_model("check")`; `client.chat("check", [system=load_prompt(cfg.root,"check"), user=build_check_message(...)], max_tokens=800, stream=False)`; `data = extract_json(text)`; kiểm tra `dict`, `data["ket_luan"] in {"ok","can_sua"}`, `isinstance(data.get("loi"), list)` (sai → `JsonParseError`); mỗi item dict (tối đa 8): `kind = loai nếu thuộc MODEL_KINDS else "khac"`; `Issue("model", kind, str(trich_doan)[:200], str(van_de), str(goi_y))`. Bắt `(JsonParseError, ProviderError, ConfigError)` → `warnings.append(f"Bỏ qua kiểm tra bằng model: {e}")`. Không bắt `BudgetExceededError`.
- `conclusion = "can_sua" if issues else "ok"`; `result = CheckResult(chapter, conclusion, issues, warnings)`; `sources = list(read_doc(draft).meta.get("sources", []))`; ghi `render_report(result, sources)` vào `story.report(chapter)` bằng `write_text_atomic`; gán `result.report_path = story.report(chapter)`; trả `result`.
- `render_report`: frontmatter `{chapter, checked: date.today().isoformat(), conclusion, context_sources, issues: [asdict(i) ...], warnings}`; thân Markdown: `# Báo cáo kiểm tra chương {n}`, `Kết luận: **CẦN SỬA**` hoặc `**ỔN**`, `## Lỗi ({len})` mỗi lỗi `### {i}. [{source}/{kind}] {message}` + `- Trích đoạn: …` + `- Gợi ý: …` (nếu có), `## Cảnh báo` các dòng `- {w}`. Dùng `dump_text(Doc(meta, body))`.
- `read_report`: `doc = read_doc(path)`; dựng lại `CheckResult` từ meta (`Issue(**d)`), `report_path=path`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_checks.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: deterministic and model-based chapter checks with report"
```

---

### Task 9: Hàm thuần cập nhật file state

**Files:**
- Create: `src/novelharness/state_files.py`
- Test: `tests/test_state_files.py`

**Interfaces:**
- Produces:
  - `STATE_FIELDS = ("Vị trí", "Tình trạng", "Đang giữ", "Quan hệ", "Mục tiêu", "Thông tin đã biết")`; `MAX_RECENT_CHAPTERS = 5`.
  - `apply_character_state_patch(text: str, updates: list[tuple[str, str, str]], chapter: int) -> tuple[str, list[str]]`.
  - `@dataclass ThreadItem(thread_id: str, text: str, opened_chapter: int, closed_chapter: int | None = None)`; `parse_threads(text) -> list[ThreadItem]`; `render_threads(items) -> str`; `next_thread_id(items) -> str`; `add_threads_and_close(text, chapter: int, new_texts: list[str], close_ids: list[str]) -> tuple[str, list[str], list[str]]` → `(text_mới, id_đã_mở, cảnh_báo)`.
  - `@dataclass SummaryDoc(condensed: str, condensed_through: int, recent: list[tuple[int, str]])`; `parse_summary(text) -> SummaryDoc`; `render_summary(doc) -> str`.
  - `add_timeline_milestones(text: str, chapter: int, milestones: list[str]) -> str`; `append_changelog(text: str, chapter: int, bullets: list[str]) -> str`.

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_state_files.py
from novelharness.state_files import (ThreadItem, SummaryDoc, apply_character_state_patch, parse_threads,
    render_threads, next_thread_id, add_threads_and_close, parse_summary, render_summary,
    add_timeline_milestones, append_changelog)
from novelharness.default_prompts import STORY_TEMPLATES

def test_character_state_patch_only_replaces_named_fields():
    base = ("# Trạng thái nhân vật\n\n### Lâm Thanh\n- Vị trí: Bến Cảng\n- Tình trạng: tỉnh\n"
            "- Đang giữ: bút\n- Quan hệ: —\n- Mục tiêu: tìm thư\n- Thông tin đã biết: —\n"
            "- Cập nhật đến chương: 1\n\n### Người Khác\n- Vị trí: Hà Nội\n- Cập nhật đến chương: 1\n")
    new, warns = apply_character_state_patch(base, [
        ("Lâm Thanh", "Vị trí", "Phòng trọ"), ("Lâm Thanh", "Mục tiêu", "Trốn"),
        ("Lâm Thanh", "Sở thích", "x"), ("Không Có", "Vị trí", "y")], chapter=2)
    assert "- Vị trí: Phòng trọ" in new and "- Mục tiêu: Trốn" in new and "- Vị trí: Hà Nội" in new
    assert "- Tình trạng: tỉnh" in new and new.count("- Cập nhật đến chương: 2") == 1
    assert "Sở thích" not in new and len(warns) == 2
    assert apply_character_state_patch(base, [], chapter=2) == (base, [])

def test_threads_parse_add_close_and_ids():
    text = ("# Mối dây\n\n- [ ] T1 | ai gửi thư | mở ở chương 1\n"
            "- [x] T2 | mất tích | mở ở chương 1 | đóng ở chương 2\n")
    items = parse_threads(text)
    assert [(t.thread_id, t.text, t.opened_chapter, t.closed_chapter) for t in items] == \
        [("T1", "ai gửi thư", 1, None), ("T2", "mất tích", 1, 2)]
    assert next_thread_id(items) == "T3" and render_threads(items)[0] == "- [ ] T1 | ai gửi thư | mở ở chương 1"
    new, opened, warns = add_threads_and_close(text, 3, ["gặp người lạ | ở cảng", "bức ảnh cũ"], ["T1", "T2", "T9"])
    assert opened == ["T3", "T4"]
    assert "- [x] T1 | ai gửi thư | mở ở chương 1 | đóng ở chương 3" in new
    assert "- [ ] T3 | gặp người lạ / ở cảng | mở ở chương 3" in new
    assert "- [ ] T4 | bức ảnh cũ | mở ở chương 3" in new
    assert len(warns) == 2 and "T9" in " ".join(warns) and "T2" in " ".join(warns)
    assert next_thread_id(parse_threads(new)) == "T5"

def test_summary_roundtrip_matches_template():
    doc = SummaryDoc(condensed="Ngày xưa...", condensed_through=2, recent=[(3, "Chương ba."), (4, "Chương bốn.")])
    assert parse_summary(render_summary(doc)) == doc
    empty = parse_summary(STORY_TEMPLATES["state/summary.md"])
    assert empty == SummaryDoc("", 0, [])
    assert render_summary(empty) == STORY_TEMPLATES["state/summary.md"]

def test_timeline_and_changelog():
    text = "# Dòng thời gian\n\n- Năm 1: x\n\n<!-- harness:moc-thoi-gian -->\n<!-- /harness -->\n"
    out = add_timeline_milestones(text, 2, ["Lâm Thanh nhận thư", "Đêm mưa"])
    assert out.index("<!-- harness:moc-thoi-gian -->") < out.index("- [Chương 2] Lâm Thanh nhận thư") \
        < out.index("- [Chương 2] Đêm mưa") < out.index("<!-- /harness -->")
    out2 = add_timeline_milestones("# Dòng thời gian\n", 3, ["Mốc mới"])
    assert "<!-- harness:moc-thoi-gian -->" in out2 and "- [Chương 3] Mốc mới" in out2 and "<!-- /harness -->" in out2
    assert add_timeline_milestones(text, 2, []) == text
    clog = append_changelog("# Biên niên\n\n", 2, ["Lâm Thanh tìm thấy thư", "Mở mối dây T1"])
    assert clog.endswith("## Chương 2\n- Lâm Thanh tìm thấy thư\n- Mở mối dây T1\n")
    assert append_changelog(clog, 2, []) == clog
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_state_files.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.state_files`).

- [ ] **Step 3: Cài đặt `state_files.py`**

- `apply_character_state_patch`: làm việc trên `lines = text.split("\n")` (giữ newline cuối qua phần tử `""`). Với mỗi update `(nv, truong, gia_tri)`: tìm dòng `### {nv}` (strip, so khớp chính xác sau khi strip); không có → cảnh báo `f"Nhân vật '{nv}' chưa có mục trong character-states.md"`; `truong` không thuộc `STATE_FIELDS` → cảnh báo `f"Trường không hợp lệ: {truong}"`; tìm trong section (đến `### ` kế tiếp/EOF) dòng khớp `^- {truong}:\s*` → thay bằng `- {truong}: {giá_trị 1 dòng}` (newline → space); không có dòng trường → cảnh báo `f"Thiếu trường '{truong}' của '{nv}'"`. Sau khi có ít nhất một trường được áp dụng cho `nv`: trong section đó thay dòng `- Cập nhật đến chương: ...` bằng `- Cập nhật đến chương: {chapter}`, không có thì chèn cuối section. Không update nào áp dụng → trả `(text, warns)` nguyên văn.
- `parse_threads`/`render_threads`: regex `^- \[( |x)\] (T\d+) \| (.+?) \| mở ở chương (\d+)(?: \| đóng ở chương (\d+))?$`; `render_threads` nối `"\n".join(...)` (mỗi item `- [x]` nếu có `closed_chapter` kèm `| đóng ở chương N`). `next_thread_id`: `f"T{max(số hiện có, default=0) + 1}"`.
- `add_threads_and_close`: duyệt `close_ids`: tìm dòng unchecked `[ ]` cùng ID → đổi thành `[x]` kèm `| đóng ở chương {chapter}`; ID đã `[x]` → cảnh báo `f"Mối dây {id} đã đóng."`; không có → cảnh báo `f"Không tìm thấy mối dây {id}."`. Với mỗi `new_texts`: `id = next_thread_id(parse_threads(text_hiện_tại))`; làm sạch `strip`, newline→space, `"|"`→`"/"`; chèn dòng `- [ ] {id} | {mô tả} | mở ở chương {chapter}` trước phần tử rỗng cuối (nếu có) để file vẫn kết thúc bằng newline.
- `parse_summary`: regex `^## Tóm tắt cô đọng \(đến chương (\d+)\)$` → `condensed_through`; body đến `## ` kế tiếp, strip; `"(chưa có)"` → `""`. Sau `## Các chương gần đây`, mỗi `^### Chương (\d+)$` → `(n, text strip)` đến heading kế tiếp.
- `render_summary` (canonical — `STORY_TEMPLATES["state/summary.md"]` sinh đúng từ hàm này với doc rỗng):
```
# Tóm tắt truyện

## Tóm tắt cô đọng (đến chương {K})
{condensed hoặc "(chưa có)"}

## Các chương gần đây
[blank line rồi với mỗi (n, text): "### Chương {n}\n{text}\n"]
```
- `add_timeline_milestones`: rỗng → trả `text`. Có đủ 2 marker (`<!-- harness:moc-thoi-gian -->` đứng trước `<!-- /harness -->`) → chèn các dòng `- [Chương {chapter}] {m}` ngay trước dòng chứa marker đóng. Thiếu → `text.rstrip("\n") + "\n\n<!-- harness:moc-thoi-gian -->\n" + lines + "<!-- /harness -->\n"`.
- `append_changelog`: rỗng → `text`; ngược lại `text.rstrip("\n") + f"\n\n## Chương {chapter}\n" + "".join(f"- {b}\n" for b in bullets)`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_state_files.py -q`
Expected: PASS. (Nếu test template fail: sửa `STORY_TEMPLATES["state/summary.md"]` trong `default_prompts.py` cho khớp đúng đầu ra `render_summary(SummaryDoc("", 0, []))`.)

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: pure state-file update helpers (threads, summary, states, timeline, changelog)"
```

---

### Task 10: Chốt chương hai pha + cập nhật state + pending

**Files:**
- Create: `src/novelharness/finalize.py`
- Test: `tests/test_finalize.py`

**Interfaces:**
- Produces:
  - `STATE_FILES = ["state/summary.md", "state/threads.md", "state/character-states.md", "state/changelog.md", "bible/timeline.md"]`.
  - `@dataclass NewEntity(type: str, ten: str, bi_danh: list[str], mo_ta: str)`; `@dataclass StateProposal(chapter: int, summary: str, events: list[str], new_threads: list[str], close_threads: list[str], state_updates: list[tuple[str, str, str]], new_entities: list[NewEntity], milestones: list[str])`; `@dataclass FilePatch(group: str, path: str, old_text: str | None, new_text: str, description: str)`; `@dataclass FinalizeResult(chapter: int, chapter_path: Path, applied: list[str], rejected: list[str], warnings: list[str])`.
  - `GROUPS = ("tom_tat", "threads", "trang_thai", "timeline", "changelog", "thuc_the_moi")`.
  - `parse_state_json(raw: str, chapter: int) -> StateProposal`; `generate_summary(story, cfg, chapter, chapter_text, *, client) -> str`; `generate_state_proposal(story, cfg, chapter, chapter_text, summary_text, *, client) -> StateProposal`; `build_patches(story, cfg, chapter, proposal, chapter_text, *, client=None, today=None) -> tuple[list[FilePatch], list[str]]`; `render_patch_diff(patch: FilePatch) -> str`.
  - `finalize_chapter(story, cfg, chapter, *, client=None, yes=False, skip_state=False, state_only=False, confirm: Callable[[FilePatch], bool] | None = None, out: Callable[[str], None] = print, today: str | None = None, search: SearchIndex | None = None) -> FinalizeResult`.
  - `load_pending(cache_dir: Path) -> dict[str, list[str]]`; `save_pending(cache_dir: Path, data: dict[str, list[str]]) -> None`; `pending_warning(cache_dir: Path) -> str | None`.

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_finalize.py
import json, pytest
from conftest import setup_basic_story
from fakes import FakeLLM
from novelharness.finalize import (StateProposal, NewEntity, generate_state_proposal, build_patches,
    finalize_chapter, load_pending, pending_warning, parse_state_json, STATE_FILES)
from novelharness.state_files import parse_summary, SummaryDoc, render_summary
from novelharness.frontmatter import Doc, read_doc, write_doc, write_text_atomic, parse_text
from novelharness.errors import StateProposalError, ProviderError, JsonParseError

STATE_OK = {
    "tom_tat": "Lâm Thanh tìm thấy lá thư trong ngăn kéo.",
    "su_kien": ["Lâm Thanh phát hiện lá thư không tem"],
    "day_moi": [{"mo_ta": "Ai gửi lá thư?"}],
    "day_dong": [],
    "trang_thai_thay_doi": [{"nhan_vat": "Lâm Thanh", "truong": "Vị trí", "gia_tri_moi": "Phòng trọ"}],
    "thuc_the_moi": [{"type": "item", "ten": "Chìa khóa cũ", "bi_danh": ["chìa khóa"], "mo_ta": "Chìa khóa đồng"}],
    "moc_thoi_gian": ["Đêm mưa, Lâm Thanh về phòng trọ"],
}
CHAPTER_TEXT = "Lâm Thanh mở ngăn kéo và thấy lá thư. Chìa khóa cũ rơi ra."

def prepare_draft(story, chapter=2, text=CHAPTER_TEXT):
    write_doc(story.draft(chapter), Doc({"chapter": chapter, "title": "Lá thư", "pov": "Lâm Thanh",
        "status": "draft", "words": len(text.split()), "generated": "2026-12-28",
        "sources": ["bible/style.md", "bible/characters/lam-thanh.md"]}, text + "\n"))

def read_text(story, rel):
    return story.resolve(rel).read_text("utf-8")

def test_parse_state_json():
    p = parse_state_json(json.dumps(STATE_OK, ensure_ascii=False), 2)
    assert p == StateProposal(2, STATE_OK["tom_tat"], ["Lâm Thanh phát hiện lá thư không tem"], ["Ai gửi lá thư?"], [],
        [("Lâm Thanh", "Vị trí", "Phòng trọ")], [NewEntity("item", "Chìa khóa cũ", ["chìa khóa"], "Chìa khóa đồng")],
        ["Đêm mưa, Lâm Thanh về phòng trọ"])
    p2 = parse_state_json(json.dumps({"tom_tat": "Có", "day_moi": ["day dạng chuỗi"],
        "trang_thai_thay_doi": [{"nhan_vat": "A"}], "thuc_the_moi": [{"type": "sai", "ten": "X"}],
        "moc_thoi_gian": [1, "ok"]}), 3)
    assert p2.new_threads == ["day dạng chuỗi"] and p2.state_updates == [] and p2.new_entities == [] and p2.milestones == ["ok"]
    with pytest.raises(JsonParseError):
        parse_state_json('{"su_kien": []}', 2)

def test_generate_state_proposal_retries_once_then_raises(project, cfg):
    story = setup_basic_story(project)
    fake = FakeLLM(); fake.queue("state", "không phải json"); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    p = generate_state_proposal(story, cfg, 2, chapter_text=CHAPTER_TEXT, summary_text="Tóm tắt.", client=fake)
    assert p.summary == STATE_OK["tom_tat"] and len(fake.calls) == 2
    assert "không đúng JSON" in fake.calls[1]["messages"][-1]["content"]
    first_user = fake.calls[0]["messages"][1]["content"]
    for needle in ["<tom_tat_chuong>", "<chuong>", "<beat>", "<threads_hien_tai>", "<trang_thai_nhan_vat_hien_tai>", "<tom_tat_truyen_hien_tai>"]:
        assert needle in first_user
    fake2 = FakeLLM(); fake2.queue("state", "sai"); fake2.queue("state", "sai nữa")
    with pytest.raises(StateProposalError) as ei:
        generate_state_proposal(story, cfg, 2, chapter_text="x", summary_text="y", client=fake2)
    assert ei.value.raw == "sai nữa"

def test_build_patches_groups(project, cfg):
    story = setup_basic_story(project)
    proposal = parse_state_json(json.dumps(STATE_OK, ensure_ascii=False), 2)
    patches, warns = build_patches(story, cfg, 2, proposal, CHAPTER_TEXT, client=None, today="2026-12-28")
    by_group = {}
    for p in patches:
        by_group.setdefault(p.group, []).append(p)
    assert set(by_group) == {"tom_tat", "threads", "trang_thai", "timeline", "changelog", "thuc_the_moi"}
    sd = parse_summary(by_group["tom_tat"][0].new_text)
    assert sd.recent == [(2, STATE_OK["tom_tat"])] and sd.condensed == ""
    assert "- [ ] T1 | Ai gửi lá thư? | mở ở chương 2" in by_group["threads"][0].new_text
    assert "- Vị trí: Phòng trọ" in by_group["trang_thai"][0].new_text
    assert "- [Chương 2] Đêm mưa, Lâm Thanh về phòng trọ" in by_group["timeline"][0].new_text
    clog = by_group["changelog"][0].new_text
    assert "## Chương 2" in clog and "Lâm Thanh phát hiện lá thư không tem" in clog and "T1" in clog
    stub = by_group["thuc_the_moi"][0]
    assert stub.path == "bible/items/chia-khoa-cu.md" and stub.old_text is None
    stub_doc = parse_text(stub.new_text)
    assert stub_doc.meta["name"] == "Chìa khóa cũ" and stub_doc.meta["type"] == "item" and stub_doc.meta["status"] == "draft"
    assert "Chìa khóa cũ" in stub_doc.body

def test_build_patches_summary_overflow_condense_and_fallback(project, cfg):
    story = setup_basic_story(project)
    old = SummaryDoc("Cũ", 0, [(i, f"Tóm tắt chương {i}.") for i in range(1, 6)])
    write_text_atomic(story.resolve("state/summary.md"), render_summary(old))
    proposal = parse_state_json(json.dumps({"tom_tat": "Tóm tắt chương 6."}), 6)
    fake = FakeLLM(); fake.queue("summary", "Bản cô đọng mới gộp 1–6.")
    patches, _ = build_patches(story, cfg, 6, proposal, "Nội dung chương 6.", client=fake, today="2026-12-28")
    ns = parse_summary(next(p for p in patches if p.group == "tom_tat").new_text)
    assert ns.condensed == "Bản cô đọng mới gộp 1–6." and ns.condensed_through == 1
    assert [n for n, _ in ns.recent] == [2, 3, 4, 5, 6]
    assert fake.calls[0]["role"] == "summary" and "nén" in fake.calls[0]["messages"][1]["content"].lower()
    fake2 = FakeLLM(); fake2.queue("summary", ProviderError("local chết"))
    patches2, warns2 = build_patches(story, cfg, 6, proposal, "Nội dung chương 6.", client=fake2, today="2026-12-28")
    ns2 = parse_summary(next(p for p in patches2 if p.group == "tom_tat").new_text)
    assert "Cũ" in ns2.condensed and "Tóm tắt chương 1." in ns2.condensed
    assert [n for n, _ in ns2.recent] == [2, 3, 4, 5, 6] and warns2

def test_finalize_happy_path(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    fake = FakeLLM(); fake.queue("summary", "Tóm tắt chương 2."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    out_lines = []
    res = finalize_chapter(story, cfg, 2, client=fake, yes=True, out=out_lines.append, today="2026-12-28")
    assert res.chapter_path == story.chapter(2) and not story.draft(2).exists() and story.chapter(2).exists()
    ch = read_doc(story.chapter(2))
    assert ch.meta["status"] == "final" and ch.meta["finalized"] == "2026-12-28" and ch.meta["words"] == len(ch.body.split())
    assert read_doc(story.beats(2)).meta["status"] == "final"
    assert parse_summary(read_text(story, "state/summary.md")).recent == [(2, STATE_OK["tom_tat"])]
    assert "T1 | Ai gửi lá thư?" in read_text(story, "state/threads.md")
    assert "- Vị trí: Phòng trọ" in read_text(story, "state/character-states.md")
    assert "- [Chương 2] Đêm mưa" in read_text(story, "bible/timeline.md")
    assert "## Chương 2" in read_text(story, "state/changelog.md")
    assert story.resolve("bible/items/chia-khoa-cu.md").exists()
    assert load_pending(cfg.cache_dir) == {} and pending_warning(cfg.cache_dir) is None
    assert "Chương 2" in story.index_md.read_text("utf-8")
    assert any("[tom_tat]" in line for line in out_lines)
    assert [c["role"] for c in fake.calls] == ["summary", "state"]

def test_finalize_reject_all_then_state_only_completes(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake, confirm=lambda p: False, out=lambda s: None, today="2026-12-28")
    assert story.chapter(2).exists() and not story.draft(2).exists() and not story.resolve("bible/items/chia-khoa-cu.md").exists()
    pending = load_pending(cfg.cache_dir)
    assert "bible/items/chia-khoa-cu.md" in pending["2"] and "state/threads.md" in pending["2"]
    assert "state/summary.md" in pending_warning(cfg.cache_dir)
    fake2 = FakeLLM(); fake2.queue("summary", "T."); fake2.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake2, yes=True, state_only=True, out=lambda s: None, today="2026-12-29")
    assert story.resolve("bible/items/chia-khoa-cu.md").exists() and load_pending(cfg.cache_dir) == {}
    assert read_doc(story.chapter(2)).meta["finalized"] == "2026-12-28"
    assert "T1 | Ai gửi lá thư?" in read_text(story, "state/threads.md")

def test_finalize_proposal_failure_writes_nothing(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    before = {rel: read_text(story, rel) for rel in ["state/threads.md", "state/summary.md", "state/character-states.md"]}
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", "hỏng"); fake.queue("state", "hỏng nữa")
    with pytest.raises(StateProposalError):
        finalize_chapter(story, cfg, 2, client=fake, yes=True, out=lambda s: None)
    assert story.draft(2).exists() and not story.chapter(2).exists()
    assert read_doc(story.beats(2)).meta["status"] == "planned"
    for rel, text in before.items():
        assert read_text(story, rel) == text
    assert load_pending(cfg.cache_dir) == {}

def test_finalize_skip_state_marks_pending(project, cfg):
    story = setup_basic_story(project); prepare_draft(story)
    finalize_chapter(story, cfg, 2, skip_state=True, out=lambda s: None, today="2026-12-28")
    assert story.chapter(2).exists() and not story.draft(2).exists()
    assert load_pending(cfg.cache_dir)["2"] == list(STATE_FILES)
    assert "state/summary.md" in pending_warning(cfg.cache_dir)
    fake = FakeLLM(); fake.queue("summary", "T."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    finalize_chapter(story, cfg, 2, client=fake, yes=True, state_only=True, out=lambda s: None)
    assert load_pending(cfg.cache_dir) == {}
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_finalize.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.finalize`).

- [ ] **Step 3: Cài đặt `finalize.py`**

- `parse_state_json`: `data = extract_json(raw)`; phải là dict và `tom_tat` là chuỗi khác rỗng sau strip (sai → `JsonParseError`). `su_kien`/`moc_thoi_gian`: chỉ giữ phần tử `str` khác rỗng. `day_moi`: item `str` hoặc dict có `mo_ta` chuỗi → text. `day_dong`: chỉ `str`. `trang_thai_thay_doi`: chỉ dict có đủ 3 khóa chuỗi (`nhan_vat`, `truong`, `gia_tri_moi`). `thuc_the_moi`: chỉ dict có `type` ∈ `ENTITY_KINDS`, `ten` chuỗi khác rỗng; `bi_danh` list (lọc str), `mo_ta` str.
- `generate_summary`: system `load_prompt(cfg.root, "summarize")`; user = `f"<chuong so=\"{chapter}\">\n{chapter_text}\n</chuong>\nHãy tóm tắt chương này trong 80–150 từ."`; `client.chat("summary", [...], max_tokens=400, stream=False).text.strip()`; rỗng → `ProviderError`.
- `generate_state_proposal`: user message gồm `<tom_tat_chuong>{summary_text}</tom_tat_chuong>`, `<chuong so="{chapter}">{chapter_text}</chuong>`, `<beat>{beat.body}</beat>`, `<threads_hien_tai>{threads.md}</threads_hien_tai>`, `<trang_thai_nhan_vat_hien_tai>{character-states.md}</trang_thai_nhan_vat_hien_tai>`, `<tom_tat_truyen_hien_tai>{summary.md}</tom_tat_truyen_hien_tai>`. Gọi `client.chat("state", messages, max_tokens=1500, stream=False)`; `parse_state_json`; `JsonParseError` lần đầu → thêm message user `"Lần trước trả về không đúng JSON. Hãy trả lại đúng một JSON hợp lệ, không giải thích."` và gọi lại 1 lần; vẫn lỗi → `StateProposalError(f"Model state trả JSON không hợp lệ: {e}", raw=raw)`.
- `build_patches`:
  - `today = today or date.today().isoformat()`; `warns = []`; `patches = []`.
  - **tom_tat**: `doc = parse_summary(read state/summary.md)`; `doc.recent.append((chapter, proposal.summary))`; nếu `len(doc.recent) > MAX_RECENT_CHAPTERS`: `overflow = doc.recent[:-MAX_RECENT_CHAPTERS]`, `doc.recent = doc.recent[-MAX_RECENT_CHAPTERS:]`, `doc.condensed_through = max(doc.condensed_through, max(n for n, _ in overflow))`; thử nén bằng model: nếu `client` khác None → messages `[system summarize, user(thêm "<tom_tat_co_dong>…", "<cac_tom_tat_can_nen>" gồm các "### Chương {n}\n{text}", dòng "Hãy nén: viết một đoạn tóm tắt cô đọng mới (≤150 từ) gộp bản cũ và các tóm tắt trên. Chỉ trả về đoạn văn.")]`, `chat("summary", ..., max_tokens=300, stream=False)`; lỗi (`ProviderError`, text rỗng) → fallback `(doc.condensed + " " + " ".join(t for _, t in overflow)).strip()` + `warns.append("Không nén được tóm tắt cô đọng bằng model; đã nối thô: …")`. Không có client → cũng fallback + cùng cảnh báo. Patch group `tom_tat`, path `state/summary.md`, description `"Tóm tắt cuộn (thêm chương {chapter})"`.
  - **threads**: `open_before = {t.thread_id for t in parse_threads(cur) if t.closed_chapter is None}`; `new_text, opened_ids, tw = add_threads_and_close(cur, chapter, proposal.new_threads, proposal.close_threads)`; `warns += tw`; nếu khác `cur` → patch `threads`/`state/threads.md`/`"Mối dây (mở/đóng)"`. Ghi nhớ `opened_ids` (zip với `proposal.new_threads`) và `closed_ok = [i for i in proposal.close_threads if i in open_before]`.
  - **trang_thai**: `new_text, sw = apply_character_state_patch(cur, proposal.state_updates, chapter)`; `warns += sw`; khác → patch `trang_thai`/`state/character-states.md`.
  - **timeline**: `new_text = add_timeline_milestones(cur, chapter, proposal.milestones)`; khác → patch `timeline`/`bible/timeline.md`.
  - **thuc_the_moi**: với mỗi entity trong `proposal.new_entities`: `folder = {"character":"characters","location":"locations","item":"items","faction":"factions"}[e.type]`; `path = f"bible/{folder}/{slugify(e.ten)}.md"`; nếu `story.resolve(path).exists()` → `warns.append(f"Thực thể đã tồn tại, bỏ qua: {path}")`; ngược lại `excerpt = _find_excerpt(chapter_text, e.ten) or e.mo_ta`; `meta = {"type": e.type, "name": e.ten, "aliases": e.bi_danh, "status": "draft", "description": e.mo_ta, "updated": today, "chapter": chapter}`; `new_text = dump_text(Doc(meta, f"# {e.ten}\n\n(Trích chương {chapter}: …{excerpt[:300]}…)\n"))`; patch `thuc_the_moi`, `old_text=None`, description `f"Tạo thực thể mới: {e.ten}"`. `_find_excerpt(text, name)`: tìm `name` không phân biệt hoa thường (regex `re.escape`, IGNORECASE); không có → thử từ dài nhất của `name`; không có nữa → `None`; có → cắt cửa sổ ±120 ký tự quanh match, thay newline bằng space, strip. Thực thể đã tồn tại vẫn được liệt kê trong bullet changelog? Không — chỉ liệt kê entity thực sự tạo patch.
  - **changelog**: sau khi tính các nhóm trên, `bullets = list(proposal.events)` + với `opened_ids`/text tương ứng: `f"Mở mối dây {tid}: {text.strip()}"` + `f"Đóng mối dây {tid}"` cho `closed_ok` + `f"Cập nhật {nv}.{truong}: {gt}"` cho từng state update (chỉ những cái không bị cảnh báo? đơn giản: tất cả update hợp lệ theo `warns` không kiểm — chấp nhận) + `f"Thực thể mới: {ten}"` cho stub đã tạo + `f"Mốc thời gian: {m}"` cho milestones. Nếu bullets khác rỗng → patch `changelog`/`state/changelog.md`/`"Biên niên chương {chapter}"`.
  - Thứ tự patch trả về: `tom_tat`, `threads`, `trang_thai`, `timeline`, `changelog`, rồi các stub.
- `render_patch_diff`: `old = [] if patch.old_text is None else patch.old_text.splitlines()`; `new = patch.new_text.splitlines()`; header `f"[{patch.group}] {patch.description} — {patch.path}"`; nối `difflib.unified_diff(old, new, fromfile="/dev/null" if old_text is None else f"a/{path}", tofile=f"b/{path}", lineterm="")`.
- Pending: file `cache_dir/"state-pending.json"`, JSON dict `{str(chapter): [paths]}`; ghi atomic; thiếu file → `{}`.
- `finalize_chapter`:
  1. Nếu `skip_state and state_only` → `HarnessError`. `today = today or date.today().isoformat()`.
  2. `state_only`: `story.chapter(chapter)` phải tồn tại (không → `HarnessError`); `chapter_text = read_doc(...).body.strip()`; `draft_doc = None`. Ngược lại: `story.draft(chapter)` phải tồn tại; `draft_doc = read_doc(draft)`; `chapter_text = draft_doc.body.strip()`.
  3. `beat = load_beat(story, chapter)` (luôn cần cho state prompt và/hoặc cập nhật beat).
  4. **Pha A** (bỏ qua nếu `skip_state`): `client is None` → `ConfigError("Cần client model cho finalize (trừ --skip-state).")`; `summary_text = generate_summary(...)`; `proposal = generate_state_proposal(...)`; `patches, warns = build_patches(...)`; với mỗi patch: `out(render_patch_diff(patch))`, `ok = yes or (confirm is not None and confirm(patch))`; `ok` → `accepted`; không → `rejected`. `StateProposalError`/`ProviderError` propagate (chưa ghi gì).
  5. **Pha B**: helper `_write_patch(cfg, story, patch)` = nếu file đích tồn tại → `backup_file(cfg.cache_dir, target)` rồi `parent.mkdir` + `write_text_atomic(target, patch.new_text)`. 
     - Nếu `state_only`: chỉ `_write_patch` cho `accepted`; `pending = load_pending`; nếu `rejected` → `pending[str(chapter)] = [p.path for p in rejected]`; ngược lại `pending.pop(str(chapter), None)`; `save_pending`; `rebuild_index(story, cfg)`; `if search: search.rebuild(story)`; trả `FinalizeResult(chapter, story.chapter(chapter), [p.path for p in accepted], [p.path for p in rejected], warns)`.
     - Ngược lại (chốt chương): backup chương chính thức nếu đã có → `meta = {"chapter", "title": beat.title, "pov": beat.pov, "words": count_words(chapter_text), "status": "final", "finalized": today}` + `{"sources": draft_doc.meta["sources"]}` nếu có → `write_doc(story.chapter(chapter), Doc(meta, chapter_text + "\n"))`; xoá draft (`draft.unlink(missing_ok=True)`); beat: `bmeta = read_doc(story.beats(chapter)).meta; bmeta["status"] = "final"; write_doc(story.beats(chapter), Doc(bmeta, beat.body))`; `_write_patch` cho `accepted`; cập nhật pending: `skip_state` → `pending[str(chapter)] = list(STATE_FILES)`; ngược lại `rejected` khác rỗng → `[p.path for p in rejected]`, rỗng → pop key; `save_pending`; `rebuild_index`; `if search: search.rebuild(story)`; trả `FinalizeResult`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_finalize.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: two-phase finalize with state proposals, diffs, pending marker"
```

---

### Task 11: Viết lại chương (rewrite)

**Files:**
- Create: `src/novelharness/rewrite.py`
- Test: `tests/test_rewrite.py`

**Interfaces:**
- Produces: `rewrite_chapter(story: Story, cfg: Config, chapter: int, *, client, issues: list[Issue] | None = None, force: bool = False, search: SearchIndex | None = None, embedder=None, stream_out: Callable[[str], None] | None = None) -> WriteResult | None`.
  - `issues is None`: có `chapters/ch-NNN.report.md` → dùng `read_report(...).issues`; không có → gọi `run_check(story, cfg, chapter, client=client, search=search).issues`.
  - `issues` rỗng và `force` False → trả `None` (không gọi model).
  - Gọi writer **đúng một lần**; trả `WriteResult`.

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_rewrite.py
import pytest
from conftest import setup_basic_story
from fakes import FakeLLM
from novelharness.rewrite import rewrite_chapter
from novelharness.frontmatter import Doc, read_doc, write_doc, write_text_atomic
from novelharness.errors import HarnessError

def test_rewrite_none_when_no_issues(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Lâm Thanh đi."))
    fake = FakeLLM()
    assert rewrite_chapter(story, cfg, 2, client=fake, issues=[]) is None
    assert fake.calls == []

def test_rewrite_uses_current_canon_from_report_sources(project, cfg):
    story = setup_basic_story(project)
    sources = ["bible/characters/tran-minh.md", "bible/characters/da-xoa.md", "chapters/ch-001.md", "config.toml"]
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": sources}, "Bản nháp cũ."))
    write_doc(story.report(2), Doc({"chapter": 2, "checked": "2026-12-28", "conclusion": "can_sua",
        "context_sources": sources,
        "issues": [{"source": "model", "kind": "mau_thuan", "excerpt": "Bản nháp cũ", "message": "Sai canon", "suggestion": "Sửa lại"}],
        "warnings": []}, "Báo cáo cũ"))
    write_text_atomic(story.resolve("bible/characters/tran-minh.md"), "# Trần Minh\n\nCANON MỚI: Trần Minh không ở tù.\n")
    fake = FakeLLM(); fake.queue("writer", "Bản viết lại.")
    res = rewrite_chapter(story, cfg, 2, client=fake)
    assert res is not None and read_doc(story.draft(2)).body.strip() == "Bản viết lại."
    user = fake.calls[0]["messages"][1]["content"]
    for needle in ["CANON MỚI: Trần Minh không ở tù.", "<ban_nhap>", "Bản nháp cũ.", "<loi_can_sua>", "Sai canon", "gợi ý: Sửa lại"]:
        assert needle in user
    assert [c["role"] for c in fake.calls] == ["writer"]
    assert [r.path for r in res.context.lookup_files] == ["bible/characters/tran-minh.md"]
    new_sources = read_doc(story.draft(2)).meta["sources"]
    assert "bible/characters/tran-minh.md" in new_sources and "config.toml" not in new_sources and "bible/characters/da-xoa.md" not in new_sources
    assert any("da-xoa.md" in w for w in res.warnings)
    assert list((cfg.cache_dir / "history").glob("*ch-002.draft.md"))

def test_rewrite_without_report_runs_check_first(project, cfg):
    story = setup_basic_story(project)
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": ["bible/characters/lam-thanh.md"]}, "Lâm Thanh mở ngăn kéo."))
    fake = FakeLLM()
    fake.queue("check", '{"ket_luan":"can_sua","loi":[{"loai":"pov","trich_doan":"mở ngăn kéo","van_de":"Lệch POV","goi_y":"Sửa"}]}')
    fake.queue("writer", "Bản sửa.")
    res = rewrite_chapter(story, cfg, 2, client=fake)
    assert [c["role"] for c in fake.calls] == ["check", "writer"]
    assert res is not None and story.report(2).exists() and read_doc(story.draft(2)).body.strip() == "Bản sửa."

def test_rewrite_force_and_missing_draft(project, cfg):
    story = setup_basic_story(project)
    with pytest.raises(HarnessError):
        rewrite_chapter(story, cfg, 2, client=FakeLLM(), issues=[])
    write_doc(story.draft(2), Doc({"chapter": 2, "sources": []}, "Nháp."))
    fake = FakeLLM(); fake.queue("writer", "Nháp mới.")
    assert rewrite_chapter(story, cfg, 2, client=fake, issues=[], force=True) is not None
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_rewrite.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.rewrite`).

- [ ] **Step 3: Cài đặt `rewrite.py`**

1. Draft thiếu → `HarnessError(f"Chưa có bản nháp chương {chapter}: {story.rel(story.draft(chapter))}")`.
2. Xác định `issues` như Interfaces.
3. `ctx = build_base_context(story, cfg, chapter, search=search, embedder=embedder)`; `report = read_report(story.report(chapter))` nếu tồn tại; `sources = report_meta_context_sources` (đọc lại `read_doc(report).meta.get("context_sources", [])`) hoặc `draft_meta.get("sources", [])` nếu không có báo cáo.
4. Với từng `rel` trong `sources` (chuỗi): đã có trong `ctx.all_sources` → bỏ qua; không bắt đầu bằng `"bible/"` hay `"outline/"` → bỏ qua; `story.resolve(rel)` không tồn tại → `ctx.warnings.append(f"Không tìm thấy file nguồn cũ: {rel}")`; ngược lại `ctx = append_lookup_ref(ctx, rel, read_doc(path).body, max_total_tokens=cfg.budget.lookup_tokens)`.
5. `system = load_prompt(cfg.root, "rewrite")`; `_format_issues`: mỗi issue một dòng `- [{source}/{kind}] {message} | trích: "{excerpt}"` + ` | gợi ý: {suggestion}` nếu có; `user = render_user_message(ctx, cfg.language) + f"\n<ban_nhap>\n{draft_body.strip()}\n</ban_nhap>\n<loi_can_sua>\n{formatted}\n</loi_can_sua>"`.
6. Gọi `client.chat("writer", [{"role":"system","content":system},{"role":"user","content":user}], max_tokens=ctx.beat.target_words*3+200, stream=None, on_delta=stream_out)`; rỗng → `ProviderError`; `backup_file(cfg.cache_dir, story.draft(chapter))`; ghi draft mới (`status: draft`, `words`, `generated`, `sources: ctx.all_sources`, title/pov từ beat, body = text + "\n") và trả `WriteResult` (warnings = `ctx.warnings` + cảnh báo cắt nếu `finish_reason == "length"`).

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_rewrite.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: one-shot chapter rewrite using current canon files"
```

---

### Task 12: Đề xuất beat (lệnh phụ)

**Files:**
- Create: `src/novelharness/beats.py`
- Test: `tests/test_beats.py`

**Interfaces:**
- Produces: `suggest_beats(story: Story, cfg: Config, chapter: int, *, client, arc: int | None = None, stream_out=None) -> Path`.

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_beats.py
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
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_beats.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.beats`).

- [ ] **Step 3: Cài đặt `beats.py`**

- `story.beats(chapter)` đã tồn tại → `HarnessError("File beat đã tồn tại, không ghi đè: …")`.
- Arc: các file `story.root/outline/arcs/*.md` (nếu `arc` khác None → chỉ file `arc-{arc:02d}.md`); không có → `HarnessError("Chưa có outline arc trong outline/arcs/…")`; ghép `read_doc(f).body`.
- `summary_text = state/summary.md` (nếu có); `prev = tail_text(read_doc(story.chapter(chapter - 1)).body, 500)` nếu chương trước tồn tại.
- user = `<outline_arc>…</outline_arc>`, `<tom_tat_truyen>…</tom_tat_truyen>`, `<doan_truoc>…</doan_truoc>` (bỏ khối rỗng), `<yeu_cau>Đề xuất 5–10 beat cho chương {chapter}. Mỗi beat một dòng bắt đầu bằng "1. ", "2. ", … Chỉ trả về danh sách beat, không tiêu đề, không giải thích.</yeu_cau>`.
- Gọi `client.chat("writer", [{"role":"system","content":load_prompt(cfg.root,"beats")},{"role":"user","content":user}], max_tokens=800, stream=None, on_delta=stream_out)`; rỗng → `ProviderError`.
- Ghi beat: `meta = {"chapter": chapter, "title": "", "pov": "", "target_words": 2000, "status": "planned"}` (+ `"arc": arc` nếu có); body = text + "\n"; `write_doc(path, Doc(meta, body))`; trả `path`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_beats.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: optional beat suggestion command"
```

---

### Task 13: CLI `novel` (nối mọi lệnh) + `doctor` + test end-to-end

**Files:**
- Create: `src/novelharness/cli.py`, `__main__.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `build_parser() -> argparse.ArgumentParser`; `main(argv: list[str] | None = None) -> int` (0 thành công, 1 lỗi `HarnessError`, 130 `KeyboardInterrupt`); `_check_ollama(base_url: str) -> str` (GET `{base_url}/models`, timeout 3s → `"ok"` hoặc `"không kết nối được ({e})"`).
- Cú pháp: `novel [--root PATH] <lệnh>`; lệnh: `init`; `doctor`; `index`; `context --chapter N`; `write --chapter N [--lookup auto|off] [--dry-run]`; `check --chapter N [--rewrite]`; `rewrite --chapter N [--force]`; `finalize --chapter N [--yes] [--skip-state] [--state-only]`; `beats --chapter N [--arc N]`; `search QUERY [--limit N]` (mặc định 10).

- [ ] **Step 1: Viết test thất bại**

```python
# tests/test_cli.py
import json
from novelharness import cli
from fakes import FakeLLM
from conftest import setup_basic_story

STATE_OK = {"tom_tat": "Lâm Thanh đọc thư.", "su_kien": ["Đọc thư"], "day_moi": [{"mo_ta": "Thư của ai?"}],
            "day_dong": [], "trang_thai_thay_doi": [], "thuc_the_moi": [], "moc_thoi_gian": []}

def test_cli_missing_config_is_clean_error(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "index"]) == 1
    _, err = capsys.readouterr()
    assert err.startswith("Lỗi:") and "config.toml" in err

def test_cli_init_doctor_index_context(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok (giả lập)")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    assert (tmp_path / "story/index.md").exists() and (tmp_path / "prompts/write.md").exists()
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "config: OK" in out and "writer" in out
    setup_basic_story(tmp_path)
    assert cli.main(["--root", str(tmp_path), "index"]) == 0
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "context", "--chapter", "2"]) == 0
    out = capsys.readouterr().out
    assert "Chương 2" in out and "bible/characters/lam-thanh.md" in out and "lookup" in out.lower()

def test_cli_write_dry_run_makes_no_calls(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    story = setup_basic_story(tmp_path)
    fake = FakeLLM()
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: fake)
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "write", "--chapter", "2", "--dry-run", "--lookup", "off"]) == 0
    assert fake.calls == [] and not story.draft(2).exists()
    assert "Chương 2" in capsys.readouterr().out

def test_cli_end_to_end_with_fake_client(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(cli, "_check_ollama", lambda url: "ok")
    assert cli.main(["--root", str(tmp_path), "init"]) == 0
    story = setup_basic_story(tmp_path)
    fake = FakeLLM()
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: fake)
    capsys.readouterr()
    fake.queue("writer", "1. Lâm Thanh tìm chìa khóa.\n2. Cô mở cửa.")
    assert cli.main(["--root", str(tmp_path), "beats", "--chapter", "3"]) == 0 and story.beats(3).exists()
    fake.queue("lookup", '{"files": []}'); fake.queue("writer", "Lâm Thanh mở ngăn kéo. Cô thấy lá thư.")
    fake.queue("check", '{"ket_luan":"ok","loi":[]}')
    assert cli.main(["--root", str(tmp_path), "write", "--chapter", "2"]) == 0
    assert story.draft(2).exists() and story.report(2).exists()
    fake.queue("writer", "Lâm Thanh mở ngăn kéo và đọc lá thư rất lâu.")
    assert cli.main(["--root", str(tmp_path), "rewrite", "--chapter", "2"]) == 0
    assert "đọc lá thư" in story.draft(2).read_text("utf-8")
    fake.queue("summary", "Tóm tắt chương 2."); fake.queue("state", json.dumps(STATE_OK, ensure_ascii=False))
    assert cli.main(["--root", str(tmp_path), "finalize", "--chapter", "2", "--yes"]) == 0
    assert story.chapter(2).exists() and not story.draft(2).exists()
    assert "T1 | Thư của ai?" in story.resolve("state/threads.md").read_text("utf-8")
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "search", "Lâm Thanh"]) == 0
    assert "bible/characters/lam-thanh.md" in capsys.readouterr().out
```

- [ ] **Step 2: Chạy test để xác nhận FAIL**

Run: `.venv\Scripts\pytest tests/test_cli.py -q`
Expected: FAIL (`ModuleNotFoundError: novelharness.cli`).

- [ ] **Step 3: Cài đặt `cli.py`, `__main__.py`**

- `build_parser`: `argparse.ArgumentParser(prog="novel")`; `--root` toàn cục; `add_subparsers(dest="command", required=True)` với các tham số như Interfaces.
- `main`: `args = build_parser().parse_args(argv)`; `root = Path(args.root).resolve() if args.root else Path.cwd()`; dispatch bảng tên lệnh → hàm `_cmd_<name>(root, args)` trong `try`:
  - `except StateProposalError as e`: in `Lỗi: {e}` + `Phản hồi thô của model:\n{e.raw}` + gợi ý sửa tay; return 1.
  - `except HarnessError as e`: `print(f"Lỗi: {e}", file=sys.stderr)`; return 1.
  - `except KeyboardInterrupt`: return 130.
- Mỗi lệnh tự `cfg = load_config(root)`; `story = Story(cfg.story_dir)`; `_search(cfg) = SearchIndex(cfg.cache_dir / "search.sqlite")`; `_print_pending(cfg)`: nếu `pending_warning(cfg.cache_dir)` → in ra.
- `_cmd_init`: `created = init_project(root)`; `cfg = load_config(root)`; `rebuild_index(Story(cfg.story_dir), cfg)`; in số file đã tạo.
- `_cmd_doctor`: in `"config: OK"`; kiểm tra đủ 7 prompt tồn tại (thiếu → đánh dấu); với mỗi `role, model` trong `cfg.models`: in `f"{role}: {provider} / {model.name} — key {env}: đã đặt|THIẾU"` (provider có `api_key_env`); với provider có `api_key_env == ""` in `f"provider {name}: {_check_ollama(base_url)}"`; trả 0 nếu config OK, đủ prompt và các provider có `api_key_env` của `writer` đã đặt, ngược lại 1.
- `_cmd_index`: `text = rebuild_index(story, cfg)`; in số dòng + đường dẫn `story/index.md`.
- `_cmd_context`: `_print_pending`; `ctx = build_base_context(story, cfg, args.chapter, search=_search(cfg))`; in `render_context_summary(ctx, cfg)`; in `"(Lượt lookup chưa chạy trong lệnh context.)"`.
- `_cmd_write`: `_print_pending`; `search = _search(cfg)`; nếu `--dry-run`: `ctx = build_base_context(story, cfg, n, search=search)`; in `render_context_summary(ctx, cfg)`; return 0. Ngược lại: `runlog = RunLog(cfg.cache_dir, f"write-ch{n:03d}")`; `client = LLMClient(cfg, runlog=runlog)`; `embedder = (lambda texts: client.embed("embed", texts)) if "embed" in cfg.models else None`; `stream_out = (lambda d: print(d, end="", flush=True)) if cfg.models["writer"].stream else None`; `res = write_chapter(story, cfg, n, client=client, lookup=args.lookup, search=search, embedder=embedder, stream_out=stream_out)`; in xuống dòng + `Đã lưu nháp: {res.draft_path}` + warnings; nếu `cfg.check_auto`: thử `chk = run_check(story, cfg, n, client=client)` → in `f"Kiểm tra: {chk.conclusion} ({len(chk.issues)} lỗi) — {chk.report_path}"`; bắt `HarnessError as e` → in cảnh báo `Bỏ qua kiểm tra: {e}`.
- `_cmd_check`: `client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"check-ch{n:03d}"))`; `res = run_check(story, cfg, n, client=client)`; in kết luận, từng lỗi `- [source/kind] message`, cảnh báo, `report_path`; nếu `--rewrite` và `res.issues`: `rr = rewrite_chapter(story, cfg, n, client=client, issues=res.issues, search=_search(cfg))`; in `Đã viết lại: {rr.draft_path}`.
- `_cmd_rewrite`: `client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"rewrite-ch{n:03d}"))`; `rr = rewrite_chapter(story, cfg, n, client=client, force=args.force, search=_search(cfg))`; `None` → in `"Không có lỗi nào cần sửa; không viết lại (dùng --force để viết lại)."`; khác → in đường dẫn draft + warnings.
- `_cmd_finalize`: `search = _search(cfg)`; `client = None if args.skip_state else LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"finalize-ch{n:03d}"))`; `confirm = None` nếu `args.yes`, ngược lại hàm `_ask(patch)` đọc `input(f"Áp dụng [{patch.group}] {patch.path}? [y/N] ")` (bắt `EOFError` → `False`; trả True nếu câu trả lời sau strip.lower() thuộc `{"y", "yes", "có"}`); `res = finalize_chapter(story, cfg, n, client=client, yes=args.yes, skip_state=args.skip_state, state_only=args.state_only, confirm=confirm, search=search)`; in `Đã chốt chương {n}: {res.chapter_path}` + số patch đã áp + nếu `res.rejected` in danh sách + `pending_warning(cfg.cache_dir)`.
- `_cmd_beats`: `client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"beats-ch{n:03d}"))`; `path = suggest_beats(story, cfg, n, client=client, arc=args.arc, stream_out=lambda d: print(d, end="", flush=True) if cfg.models["writer"].stream else None)`; in `Đã ghi beat: {path}`.
- `_cmd_search`: `idx = _search(cfg)`; `idx.ensure(story)`; `hits = idx.search(args.query, limit=args.limit)`; mỗi hit in `f"{i}. [{hit.score:.3f}] {hit.chunk.path}{'#'+hit.chunk.heading if hit.chunk.heading else ''}"`; rỗng → `"Không tìm thấy."`; nếu `idx.last_warning` in cảnh báo.
- `__main__.py`: `from .cli import main; import sys; sys.exit(main())`.

- [ ] **Step 4: Chạy test để xác nhận PASS**

Run: `.venv\Scripts\pytest tests/test_cli.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: novel CLI wiring all commands with doctor and e2e test"
```

---

### Task 14: README, cập nhật trạng thái spec, chạy toàn bộ kiểm thử

**Files:**
- Create: `README.md`
- Modify: `docs/superpowers/specs/2026-12-28-novel-writing-harness-design.md` (dòng `Trạng thái: chờ duyệt` → `Trạng thái: đã duyệt`)

- [ ] **Step 1: Viết `README.md` (tiếng Việt)** gồm các mục:
  - Giới thiệu ngắn (bộ nhớ folder + hybrid lookup, chi phí 0đ).
  - Cài đặt: `python -m venv .venv`, `.venv\Scripts\pip install -e ".[dev]"`, `ollama pull qwen2.5:3b-instruct`, `ollama pull bge-m3`, đặt `GEMINI_API_KEY` (hoặc `OPENROUTER_API_KEY` và sửa `config.toml`), `novel doctor`.
  - Bắt đầu nhanh: `novel init` → sửa `story/bible/*`, viết `story/outline/arcs/arc-01.md` → `novel beats --chapter 1` hoặc tự viết `story/outline/chapters/ch-001.beats.md` → `novel context --chapter 1` → `novel write --chapter 1` → `novel check --chapter 1 [--rewrite]` / `novel rewrite --chapter 1` → đọc/sửa `story/chapters/ch-001.draft.md` → `novel finalize --chapter 1 [--yes]`.
  - Quy ước file: bảng frontmatter thực thể/beat/chương; 6 trường `character-states.md`; định dạng `threads.md` (`T<n>` tự cấp); khối `<!-- harness:moc-thoi-gian -->…<!-- /harness -->` trong `timeline.md`; thư mục `.harness/` là cache xoá được; `index.md` tự sinh đừng sửa tay.
  - Chi phí & giới hạn: 2–3 chat call/chương (lookup, viết, kiểm tra local); trần 6/lệnh; tên model & free tier đổi theo thời gian → sửa `config.toml`; không hardcode key.
  - Kiểm tra thủ công (theo spec mục 9): viết liền 2 chương với API free + Ollama thật; `context` in lý do chọn file; lookup chọn hợp lý hoặc rỗng; `finalize` hiện diff và cập nhật đúng; không vượt trần request; chạy trên Windows; dựng context < 5 giây.
  - Khắc phục: thiếu env key, Ollama chưa chạy (tự fallback BM25/bỏ check), JSON state hỏng (in raw + không ghi gì), state pending (chạy `novel finalize --chapter N --state-only`).
- [ ] **Step 2: Chạy toàn bộ test và kiểm tra import**

Run: `.venv\Scripts\pytest -q` → tất cả PASS. Run: `.venv\Scripts\novel --help` → in danh sách lệnh, exit 0.

- [ ] **Step 3: Commit**

```bash
git add README.md docs/superpowers/specs/2026-12-28-novel-writing-harness-design.md
git commit -m "docs: usage guide and approved spec status"
```

### Addendum Đợt 1 (sau khảo sát prior art)

- [x] `checks.py`: `check_ai_tells` (hard issues markdown/meta/placeholder + warnings heuristic),
  `MODEL_KINDS` thêm `nhan_thuc|thoi_gian|vat_pham`, `build_check_message` nạp threads/timeline/
  đuôi chương trước, `run_check` thêm cảnh báo style/stale thread.
- [x] `config.py` + `default_prompts.py`: `[check] style_tells = true`, `stale_thread_chapters = 15`;
  cập nhật prompt `check`, `state-update`.
- [x] `finalize.py`: snapshot/rollback Phase B và `--state-only`; xoá draft sau cùng.
- [x] `state_files.py` + `context.py`: `stale_thread_warnings`, cảnh báo mối dây mở quá ngưỡng.
- [x] Test: `tests/test_phase1.py` (9 test); full suite 87 passed.

### Addendum Đợt 2 (bằng chứng state, reader audit, hạn mối dây)

- [x] `finalize.py`: `StateProposal.evidence` / `FilePatch.evidence` từ `bang_chung`; kiểm tra
  trích đoạn có trong chương (cảnh báo nếu thiếu), in `Bằng chứng: "..."` trong diff, giữ
  trong snapshot pending.
- [x] `checks.py` + config + prompt: `--reader`, `build_reader_message`, `READER_KINDS`,
  `run_check(..., reader=False)`, `prompts/reader.md`, model `reader` (fallback từ `check`),
  `PROMPT_NAMES` 8 file, nguồn lỗi `reader`, lỗi reader chỉ thành cảnh báo.
- [x] `state_files.py`: `ThreadItem.han_chuong`, parse/render `hạn chương N` tương thích
  ngược, giữ hạn khi đóng, `stale_thread_warnings` báo quá hạn.
- [x] Test: `tests/test_phase2.py` (7 test); full suite 94 passed.

