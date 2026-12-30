# Thiết kế UI Flutter + server cục bộ cho `novel`

Trạng thái: **bản nháp chờ duyệt** (2026-12-30)

## 1. Mục đích

Bổ sung một ứng dụng **Flutter Windows desktop** cho phép tác giả quản lý nhiều truyện
trong một thư viện do app quản lý, xem/sửa thế giới truyện, nhân vật, mốc sự kiện,
ghi chú, dàn ý, chương và trò chuyện với AI — tất cả dựa trên cùng bộ dữ liệu
Markdown và các module `novelharness` đang có, qua một **server FastAPI cục bộ**.

Nguyên tắc xuyên suốt:

- **Markdown + YAML frontmatter trong `story/` vẫn là nguồn sự thật duy nhất.**
  `.harness/` chỉ là cache xoá được.
- **UI không viết lại logic pipeline.** Mọi thao tác gọi vào các module hiện có
  (`write_chapter`, `run_check`, `rewrite_chapter`, `finalize`, `suggest_beats`,
  `SearchIndex`, `apply_lookup`, ...) hoặc phần mở rộng nhỏ, tương thích ngược của chúng.
- **Tác giả là người quyết định canon.** AI chỉ đề xuất; mọi thay đổi state/chương
  chính thức vẫn đi qua bước xem diff/xác nhận như CLI.
- **Miễn phí 100%**, chỉ dùng model free (Gemini/OpenRouter) + Ollama local.

## 2. Người dùng & kịch bản chính

Một tác giả, một máy Windows, một truyện đang viết tại một thời điểm (nhưng thư viện
chứa nhiều truyện):

1. Mở app → thấy **danh sách toàn bộ truyện trong thư viện** (bìa thông tin ngắn,
   số chương đã chốt, chương gần nhất, cập nhật lần cuối). Tạo truyện mới → app tạo
   một thư mục dự án con hoàn chỉnh bằng `init_project`.
2. Mở một truyện → trang truyện với các mục:
   - **Thiết lập thế giới**: premise, world, style (`banned_words`), rules; timeline.
   - **Nhân vật**: danh sách + chi tiết (tên, bí danh, mô tả, tính cách, đặc điểm,
     thân bài Markdown, trạng thái hiện tại 6 trường, quan hệ).
   - **Mốc sự kiện**: dòng thời gian các sự kiện theo chương, đánh dấu vị trí chương
     mới nhất; bấm vào một mốc xem chi tiết, nhân vật tham gia và mức độ quan trọng.
   - **Cốt truyện**: premise/arc/beat theo chương, tiến độ chương đã chốt.
   - **Chương**: danh sách chương; xem/sửa nháp; viết, kiểm tra, viết lại, chốt
     (xem diff từng nhóm, chọn nhận/từ chối); xem báo cáo kiểm tra.
   - **Ghi chú**: ghi chú gắn với truyện/nhân vật/chương/sự kiện.
   - **Tìm kiếm**: tìm trong toàn bộ nội dung truyện, nhảy tới kết quả.
   - **AI**: trò chuyện theo ngữ cảnh truyện, gợi ý nhân vật/sự kiện/beat/chương,
     sinh nội dung rồi để tác giả quyết định áp dụng; xem lịch sử AI.
3. Mọi thao tác ghi dùng ghi file nguyên tử, sao lưu file cũ vào
   `.harness/history/`; thao tác AI dài chạy nền/streaming và không khoá UI.

## 3. Phạm vi

### 3.1. Goals (v1)

- Thư viện nhiều truyện, mỗi truyện là một project root độc lập theo **cách A** đã chốt.
- Server FastAPI cục bộ (phương án 1 đã chốt), phục vụ REST JSON + SSE cho luồng dài.
- CRUD cho: thế giới (4 file bible), nhân vật, mốc sự kiện (cấu trúc mới), ghi chú
  (cấu trúc mới), arc/beat, nháp chương, state files (có kiểm soát).
- Chạy được các luồng hiện có từ UI: `beats`, `write` (có/không lookup), `check`
  (tùy chọn `--reader`), `rewrite`, `finalize` hai pha + `--state-only`.
- Tìm kiếm toàn văn nhanh trên nội dung truyện kể cả phần thân, nháp, sự kiện,
  ghi chú; cập nhật chỉ mục theo từng file thay vì dựng lại toàn bộ.
- AI chat theo ngữ cảnh + các nút gợi ý/ sinh nội dung có kiểm soát; lịch sử AI.
- Test backend tự động bằng `pytest` (mock provider), test widget Flutter với
  `ApiClient` giả; chạy thủ công trên Windows với Ollama + API free thật.

### 3.2. Non-goals (v1)

- Mobile (Android/iOS), web browser, macOS/Linux.
- Đồng bộ đám mây, đăng nhập, nhiều người dùng, nhiều cửa sổ cùng sửa.
- Installer đóng gói trọn bộ Python + Flutter thành một file `.exe`; v1 chạy ở chế độ
  phát triển/desktop với server Python khởi động cùng app hoặc chạy tay.
- Trình soạn thảo WYSIWYG; v1 là editor Markdown thuần + xem trước cơ bản.
- Tự động viết cả quyển, agent đa bước, fine-tune, vector DB ngoài.
- Thay đổi định dạng bắt buộc của các file hiện có; xoá/đổi tên thư mục truyện khi
  đổi tên truyện.
- Sửa pipeline để tự động ghi đè thân file thực thể đã có.

### 3.3. Anti-goals (làm xong vẫn tính thất bại nếu phạm)

- UI hoặc AI ghi thẳng state/chương chính thức mà bỏ qua xác nhận của tác giả.
- Lưu API key, token provider hay nội dung `.env` vào thư viện/truyện/log server.
- Server bind ra ngoài loopback hoặc phục vụ file ngoài thư viện/truyện.
- Mất dữ liệu khi lưu/sửa/finalize lỗi giữa chừng.
- Mỗi lần gõ tìm kiếm lại quét/embed lại toàn bộ truyện gây khựng UI.

## 4. Ràng buộc

- Backend: Python ≥3.11, core chỉ `httpx` + `PyYAML`; deps server nằm trong
  `[project.optional-dependencies] server = ["fastapi", "uvicorn", ...]` để CLI
  không cần cài server vẫn chạy (94 test hiện có phải xanh tiếp).
- Không dùng DB/vector store làm nguồn sự thật; SQLite `.harness/search.sqlite`
  và index `.harness/index.json` vẫn xoá được và tự dựng lại.
- Trần 6 chat call/lệnh của CLI giữ nguyên; server áp dụng cùng giới hạn cho các
  thao tác AI (mỗi request người dùng coi như một "lệnh").
- CLI tiếng Việt, mã định danh tiếng Anh; file UTF-8; Windows path.
- Flutter 3.38.7 stable / Dart 3.10.7 trên máy; chỉ dùng package pub phổ biến,
  hạn chế phụ thuộc (v1: `http`, `flutter_riverpod`, `file_selector`; xem trước
  Markdown có thể dùng package nhẹ hoặc renderer tự viết).
- Config truyện: mỗi truyện mang `config.toml` + `prompts/` riêng (cách A), app
  sinh từ template khi tạo truyện; chưa làm cấu hình dùng chung thư viện.

## 5. Các phương án đã cân nhắc và chốt

### 5.1. Cấu trúc thư viện — chốt cách A

- **Cách A (chốt)**: `ThuVien/<slug-truyen>/{config.toml,prompts/,story/,.harness/}`.
  Mỗi truyện là một project root độc lập, tương thích 100% CLI `--root`; sao chép/
  sao lưu/tách truyện = copy một thư mục; config/prompts cô lập từng truyện.
  Đánh đổi: config/prompts lặp theo truyện (app sinh từ template, sau này có thể
  thêm "cấu hình mặc định thư viện" mà không đổi dữ liệu).
- **Cách B (loại)**: thư viện là một project dùng chung config/prompts, mỗi truyện
  chỉ có `story/` + `.harness/`; phải refactor tách config dùng chung và thêm cơ
  chế override; sửa config ảnh hưởng mọi truyện.

### 5.2. Tầng kết nối UI ↔ backend — chốt phương án 1

- **Phương án 1 (chốt)**: Flutter Windows desktop + **FastAPI local server**.
  FastAPI + Uvicorn + Pydantic cho routing, validate, tài liệu tự động, SSE
  streaming; đặt trong optional dependency `server`. Đánh đổi: thêm dependency
  Python, quản lý vòng đời process/port.
- **Phương án 2 (loại)**: Flutter + `http.server.ThreadingHTTPServer` thuần stdlib,
  không thêm dependency nhưng phải tự viết routing/validate/SSE/xử lý lỗi/threading,
  khó mở rộng khi nhiều endpoint và job dài.

### 5.3. Các quyết định thiết kế khác (đề xuất của người thiết kế)

- UI v1 là **desktop layout** một cửa sổ, sidebar truyện + mục nội dung; không làm
  responsive mobile.
- Tên truyện hiển thị lấy từ frontmatter `name` của `story/bible/premise.md`
  (fallback tên thư mục); `slug` thư mục là ID ổn định, đổi tên truyện không đổi
  thư mục. `slugify` sẵn có + hậu tố `-2`, `-3` khi trùng.
- Server mặc định bind `127.0.0.1:8765`, tự sinh token ngắn hạn mỗi lần chạy và
  ghi file runtime trong thư mục app-local của người dùng để Flutter tự đọc; có
  `--port`, `--library`, `--token`; mọi request (trừ `/health`) cần header
  `X-Novel-Token`. Token chỉ để chặn tiến trình lạ trên cùng máy, không phải bảo mật
  nhiều người dùng.
- Các endpoint có gọi model (write, rewrite, check, finalize preview/state-only,
  AI chat, ai/suggest, beats/suggest) trả **SSE** (`text/event-stream`) khi header
  `Accept: text/event-stream` (UI luôn dùng SSE); không có header đó thì trả JSON
  như thường để test/script dễ gọi. Sự kiện gồm `progress`, `delta`, `done`/`result`,
  `error`; lỗi giữa stream phát event `error` rồi đóng.
- Huỷ giữa chừng = đóng kết nối SSE: server báo huỷ vào callback `on_delta` (core
  ném lỗi huỷ), dừng gọi model, **không ghi file nào** (nháp/cũ giữ nguyên), đóng
  phiên chat chỉ lưu tin nhắn đã hoàn tất (bỏ phần trả lời dở), nhả khoá truyện.
  Flutter hiện phần text đã stream trong editor nhưng đánh dấu chưa lưu.
- Mỗi truyện có **khoá tuần tự** phía server cho thao tác ghi/AI; không chạy song
  song hai lệnh ghi trên cùng truyện. Đọc được song song.
- Thư mục thư viện chỉ cấu hình phía app (client lưu); khi đổi, app khởi động lại
  server con với `--library` mới (token mới). Server không nhận đường dẫn thư viện
  theo từng request và không phục vụ file ngoài `--library`.

## 6. Kiến trúc tổng thể

```
┌─────────────────────────────┐        HTTP 127.0.0.1 + token
│ Flutter Windows desktop app │ ─────────────────────────────────┐
│  (lib/, Riverpod, http)     │   JSON REST + SSE                │
└─────────────────────────────┘                                  ▼
                                              ┌─────────────────────────────────┐
                                              │ novelharness.server (FastAPI)   │
                                              │  /api/library /api/stories/...  │
                                              │  Library · per-story lock       │
                                              └───────────────┬─────────────────┘
                                                              │ gọi trực tiếp
                                                              ▼
                              ┌──────────────────────────────────────────────────┐
                              │ novelharness core (đã có + mở rộng nhỏ)         │
                              │ write/check/rewrite/finalize/beats/context/      │
                              │ retrieval/index/state_files/scaffold/...         │
                              └───────────────────────┬──────────────────────────┘
                                                      ▼
        ThuVien/<slug>/{config.toml, prompts/, story/**/*.md, .harness/*}
```

- Server không chứa logic nghiệp vụ riêng ngoài: quản lý thư viện, chuyển request
  thành lời gọi module core + dịch lỗi; các module mới (`library.py`, `events.py`,
  `notes.py`, `entities.py`) được viết để CLI/test dùng lại được.
- Flutter chỉ nói chuyện với server; không đọc/ghi file trực tiếp (trừ đọc file
  runtime để biết port/token, và chọn thư mục thư viện qua dialog).

### 6.1. Vòng đời server & thư viện

- Thư viện mặc định: `Documents/NovelHarness` (cấu hình trong màn Cài đặt app;
  server chạy với `--library <path>`).
- Quét thư viện: mọi thư mục con trực tiếp có `config.toml` là một truyện; bỏ qua
  thư mục ẩn/không hợp lệ (ghi cảnh báo, không crash).
- Flutter ở màn đầu:
  1. Thử đọc file runtime server cục bộ; nếu server sống (`GET /health`) → dùng.
  2. Nếu chưa có, Flutter spawn process server (cấu hình `python` + repo path,
     mặc định `.venv\Scripts\python.exe -m novelharness serve --library ...`) và
     chờ `/health` tối đa vài giây; nếu thất bại hiển thị hướng dẫn chạy tay
     `novel serve` + ô nhập URL/token.
- Đóng app do app spawn server thì gửi tín hiệu dừng process con; server chạy tay
  thì giữ nguyên.

### 6.2. Mở rộng dữ liệu tương thích ngược

Tất cả phần thêm dưới đây là **tùy chọn**; file cũ không có vẫn đọc/ghi bình thường.

#### a. Hồ sơ nhân vật

Mở rộng frontmatter thực thể `character` (các field mới đều optional):

```yaml
type: character
name: Lâm Thanh
aliases: [Thanh]
status: alive                # hoặc draft/archived như hiện có
description: ...
tinh_cach: "Điềm tĩnh, đa nghi"      # tính cách (chuỗi ngắn)
dac_diem: ["nhớ dai", "sợ nước"]      # đặc điểm (danh sách chuỗi)
```

- Giữ nguyên mọi key lạ khác khi UI sửa qua `Doc`.
- `entity` UI CRUD áp dụng cho cả 4 loại (`character`, `location`, `item`, `faction`);
  form chi tiết khác nhau: nhân vật có thêm `tinh_cach`, `dac_diem`, trạng thái
  hiện tại; các loại khác chỉ các field chung + thân.
- Thân Markdown tự do như hiện tại; UI sửa thân khi người dùng chủ động lưu.
- Quan hệ & trạng thái hiện tại: đọc từ `state/character-states.md`
  (`Quan hệ` nằm trong 6 trường). UI hiển thị cạnh nhân vật; sửa trường đi qua
  `apply_character_state_patch` (chỉ thay giá trị trường có tên) hoặc editor
  chuyên biệt; v1 chưa làm đồ thị quan hệ.
- Vòng đời mục state nhân vật:
  - Tạo entity `character` → tự thêm mục `### <Tên>` vào `character-states.md` với
    6 trường `—` và `- Cập nhật đến chương: <số chương chính thức lớn nhất, 0 nếu chưa có>`.
  - `PUT /states/{name}` là upsert: chưa có mục thì tạo mới; sửa tay đặt marker
    `Cập nhật đến chương` = số chương chính thức lớn nhất hiện tại (không giảm marker cũ).
  - Đổi tên hiển thị entity `character` → cập nhật heading tương ứng trong
    `character-states.md` (backup trước). Xoá entity `character` → chuyển file entity
    vào trash **và** xoá mục state của nhân vật (có backup trong `.harness/history/`).
  - Đổi tên/xoá chỉ cập nhật tham chiếu dạng tên trong `character-states.md`; text
    trong beats/events/notes giữ nguyên (hiển thị cảnh báo "chưa có hồ sơ" nếu tên
    không còn khớp entity).

#### b. Mốc sự kiện có cấu trúc — `story/events/`

Trước đây timeline/changelog chỉ là dòng ngắn, không có nhân vật tham gia và mức
độ quan trọng. Thêm thư mục mới:

```
story/events/evt-<slug>.md
```

```markdown
---
id: bat-coc-than-bi          # slug ổn định, không dấu; trùng tên file
title: Bắt cóc thần bí
chapter: 3                   # tuỳ chọn; None = chưa gắn chương
order: 10                    # tuỳ chọn, sắp trong cùng chương
time_label: "Đêm mưa"        # tuỳ chọn, nhãn thời gian trong truyện
participants:
  - name: Lâm Thanh
    importance: main          # main | supporting | mentioned
  - name: Trần Minh
    importance: supporting
  - name: Bến Cảng
    importance: mentioned
status: canon                # canon | draft (mặc định canon khi tạo tay)
---

Mô tả chi tiết sự kiện bằng Markdown (diễn biến, nguyên nhân, hệ quả, ...).
```

- Liên kết nhân vật bằng **tên/biệt danh hiển thị** giống cách beats/context đang
  khớp tên; khi hiển thị, UI resolve sang entity nếu tìm thấy (báo "chưa có hồ sơ"
  nếu không). Không bắt buộc phải có entity trước khi tạo sự kiện.
- `importance` ánh xạ 3 mức: `main` = chính, `supporting` = phụ, `mentioned` = nhắc đến.
- Một sự kiện có thể có nhiều nhân vật, mỗi nhân vật một mức; không trùng `name`
  trong cùng sự kiện (validate, tự gộp/chọn mức cao hơn nếu trùng).
- `story/events/` không có file nào → màn Mốc sự kiện rỗng + nút "Thêm sự kiện".
- **Không tự động ghi events trong finalize** ở v1; nút AI "Đề xuất sự kiện từ
  chương" (mục 7) trả về bản nháp để tác giả xác nhận mới tạo file.
- Màn Mốc sự kiện:
  - Sắp theo `(chapter, order, file name)`; sự kiện chưa gắn chương xếp cuối.
  - Giữa các mốc có vạch "Vị trí hiện tại: chương N" với `N` = chương chính thức
    lớn nhất trong `story/chapters/ch-NNN.md` (0 nếu chưa có chương); nếu có nháp
    mới hơn thì chú thích thêm số nháp.
  - Bấm mốc → panel/màn chi tiết: tiêu đề, chương, nhãn thời gian, mô tả, danh
    sách nhân vật tham gia kèm mức quan trọng (chip màu/icon), liên kết mở hồ sơ
    nhân vật; nút sửa/xoá.
- Validation: `title` bắt buộc; `participants` mảng object `{name, importance}`;
  `importance` ngoài enum bị cảnh báo và chuẩn hoá; file hỏng không làm sập danh
  sách (báo lỗi cho riêng file đó).

#### c. Ghi chú — `story/notes/`

```
story/notes/<slug>.md
```

```markdown
---
title: Ý tưởng mở đầu
linked_characters: [Lâm Thanh]
linked_chapters: [1, 2]
linked_events: [bat-coc-than-bi]
updated: 2026-12-30
---

Nội dung ghi chú tự do (Markdown).
```

- CRUD đầy đủ; `linked_*` tùy chọn; UI hiển thị link hai chiều đơn giản (mở nhân
  vật/chương/sự kiện liên quan, và ở màn nhân vật/chương/sự kiện hiện các note liên
  quan).
- Ghi chú là văn bản tác giả, không phải canon; nằm ngoài pipeline viết/finalize.

#### d. Chỉ mục tìm kiếm mở rộng

- `retrieval.py` có hai phạm vi trên cùng một SQLite cache, mỗi chunk lưu thêm
  `kind` và `is_canon`:
  - **UI (`scope="all"`)**: mọi `story/**/*.md` trừ `index.md`, `*.report.md`:
    `bible/**` (trừ timeline), `bible/timeline.md`, `outline/arcs/*.md`,
    `outline/chapters/*.beats.md`, `chapters/ch-NNN.md`, `chapters/ch-NNN.draft.md`,
    `events/*.md`, `notes/*.md`, `state/*.md`, `ai/chats/*.md`.
  - **Pipeline viết (`scope="canon"`)**: giữ đúng tập cũ nhưng chỉ gồm nội dung
    canon — `bible/**/*.md` (trừ timeline), `outline/arcs/*.md`,
    `chapters/ch-NNN.md`. **Notes, chats, nháp chương, beats, state, sự kiện
    không bao giờ lọt vào prompt của writer/rewriter** dù cùng cache.
  - `is_canon = true` cho entity/bible, rules/style/premise/world, final chapters,
    arcs, sự kiện `status: canon` (và timeline); `false` cho nháp chương, sự kiện
    draft, notes, chats, beats, state. Toggle "Chỉ nội dung chính thức" của UI lọc
    `is_canon`; CLI `search` thêm `--all` (mặc định vẫn scope canon để giữ hành vi cũ).
  - Kết quả tìm kiếm trả `{path, title, kind, snippet, score, is_canon}`; UI mở
    đúng màn tương ứng với path/kind.
- **Chỉ mục tăng dần**: thay vì xoá sạch `chunks`/`chunks_fts`/`vectors` mỗi lần
  signature đổi, thêm bảng `files(path PRIMARY KEY, mtime_ns, size, hash)`:
  - `ensure(story)` so từng file; file mới/đổi → xoá chunk/FTS/vector của path đó
    rồi chunk + index lại; file bị xoá → xoá chunk của path đó.
  - Vector của chunk không đổi giữ nguyên; chunk mới/đổi sẽ được embed khi bật
    semantic (hoặc lazy khi search semantic).
  - Schema SQLite đổi được vì `.harness/search.sqlite` là cache xoá được; nếu
    schema cũ thì tự `rebuild` một lần.
- Server giữ một `SearchIndex` đã mở cho mỗi truyện đang xem (LRU vài truyện),
  gọi `ensure` sau khi ghi file (hoặc trì hoãn/debounce) để lần search sau nhanh;
  UI debounce ~200–300 ms mỗi lần gõ, huỷ request cũ.

#### e. Chỉnh sửa state có kiểm soát

- V1 có màn **"Mối dây & trạng thái"** trong sidebar truyện: xem `summary.md` và
  `changelog.md` (chỉ đọc; sửa qua finalize), danh sách `threads.md` kèm cảnh báo
  stale/quá hạn + đóng/mở/đổi hạn (có xác nhận, qua helper `state_files`), bảng
  `character-states.md` sửa qua form 6 trường.
- Mọi lần sửa tay state qua UI: `backup_file` trước khi ghi, ghi nguyên tử, và
  kiểm tra định dạng lại sau khi ghi (parse được) — nếu không giữ nguyên bản cũ.
- Nhắc `state-pending` hiển thị ở trang truyện và màn Chương; có nút chạy
  "Bổ sung state còn thiếu" (`--state-only`) với diff/xác nhận.
- "Cài đặt truyện" (sidebar) gồm: tên hiển thị/slug, model & key status **của
  truyện đó**, trạng thái 9 prompt của truyện, nút doctor truyện, link mở thư mục
  truyện, xoá truyện (đưa vào `.trash`).

## 7. API server (v1)

Tất cả JSON UTF-8; lỗi dạng
`{"error": {"code": "...", "message": "tiếng Việt", "detail": ...}}`; lỗi
`HarnessError` → 400/404/409/422/502 tuỳ loại, lỗi nội bộ → 500 (không lộ key).

| Nhóm | Endpoint | Mô tả |
|---|---|---|
| System | `GET /health` | `{status, version}` (không cần token) |
| Library | `GET /api/library` | danh sách truyện + metadata tóm tắt |
| Library | `POST /api/library/stories` | `{name, premise?}` → tạo project con (`init_project`) trong `--library` |
| Story | `GET /api/stories/{id}` | tổng quan: premise, tên, đếm chương/nhân vật/sự kiện, chương mới nhất, pending, cảnh báo |
| Story | `PATCH /api/stories/{id}` | đổi tên hiển thị (premise `name`), không đổi thư mục |
| Story | `DELETE /api/stories/{id}` | xoá truyện (yêu cầu `?confirm=<slug>`); chuyển vào `.trash` trong thư viện thay vì xoá vĩnh viễn |
| World | `GET /api/stories/{id}/world/{key}` | `key ∈ premise,world,style,rules` → `{meta, body, raw}` |
| World | `PUT /api/stories/{id}/world/{key}` | cập nhật body/meta an toàn; giữ key lạ |
| Entities | `GET /api/stories/{id}/entities?type=` | danh sách thực thể (meta + body, state nếu là character) |
| Entities | `POST /api/stories/{id}/entities` | tạo entity; sinh slug tránh trùng; nhân vật tự có mục state 6 trường |
| Entities | `GET /api/stories/{id}/entities/{slug}` | chi tiết + trạng thái hiện tại + note/event liên quan |
| Entities | `PUT /api/stories/{id}/entities/{slug}` | sửa (kể cả thân, khi tác giả lưu); đổi tên đồng bộ heading state |
| Entities | `DELETE /api/stories/{id}/entities/{slug}` | xoá (xác nhận); kiểm tra tham chiếu và cảnh báo; nhân vật xoá kèm mục state (backup) |
| States | `GET /api/stories/{id}/states` | `character-states.md` parse theo nhân vật |
| States | `PUT /api/stories/{id}/states/{name}` | upsert 1–6 trường; tạo mục nếu thiếu; set marker chương chính thức mới nhất (không giảm) |
| Threads | `GET /api/stories/{id}/threads` | danh sách mối dây + cảnh báo stale/quá hạn |
| Threads | `PATCH /api/stories/{id}/threads/{tid}` | đóng/mở/đổi hạn (có xác nhận) |
| Events | `GET /api/stories/{id}/events` | danh sách sự kiện + vị trí chương hiện tại |
| Events | `POST /api/stories/{id}/events` | tạo sự kiện |
| Events | `GET/PUT/DELETE /api/stories/{id}/events/{event_id}` | chi tiết/sửa/xoá |
| Notes | `GET /api/stories/{id}/notes` | danh sách ghi chú (lọc theo link) |
| Notes | `POST /api/stories/{id}/notes` | tạo ghi chú |
| Notes | `GET/PUT/DELETE /api/stories/{id}/notes/{note_id}` | chi tiết/sửa/xoá |
| Plot | `GET /api/stories/{id}/outline` | arcs + beats theo chương + tiến độ |
| Plot | `PUT /api/stories/{id}/outline/arcs/{slug}` | tạo/sửa arc |
| Plot | `GET/PUT /api/stories/{id}/outline/chapters/{n}/beats` | đọc/ghi beat chương N |
| Plot | `POST /api/stories/{id}/outline/chapters/{n}/beats/suggest` | SSE (hoặc JSON): gọi `suggest_beats`, trả gợi ý (không tự ghi) |
| Chapters | `GET /api/stories/{id}/chapters` | danh sách chương: có nháp/chính thức, từ, kết luận report, pending |
| Chapters | `GET /api/stories/{id}/chapters/{n}` | nội dung nháp/chính thức + meta + report |
| Chapters | `PUT /api/stories/{id}/chapters/{n}/draft` | lưu nháp thủ công (chỉ khi có nháp hoặc tạo mới từ editor; status draft) |
| Chapters | `POST /api/stories/{id}/chapters/{n}/write` | SSE (hoặc JSON): `{lookup: "auto"|"off", target_words?}` → `write_chapter`; **không tự chạy check** |
| Chapters | `POST /api/stories/{id}/chapters/{n}/check` | SSE (hoặc JSON): `{reader?: bool}` → `run_check`; trả kết quả + report |
| Chapters | `POST /api/stories/{id}/chapters/{n}/rewrite` | SSE (hoặc JSON): `{mode: "errors"|"force"}` → `rewrite_chapter` |
| Chapters | `GET /api/stories/{id}/chapters/{n}/report` | report đã parse |
| Finalize | `POST /api/stories/{id}/chapters/{n}/finalize/preview` | SSE (hoặc JSON) Phase A: trả từng patch kèm `patch_id` duy nhất (`group:index`), diff, `evidence`, cảnh báo (chưa ghi) |
| Finalize | `POST /api/stories/{id}/chapters/{n}/finalize/commit` | Phase B: `{accept_patch_ids: [...], skip_state?: bool}` (có thể truyền cả group) → ghi transaction, xoá nháp sau cùng |
| Finalize | `POST /api/stories/{id}/chapters/{n}/finalize/state-only` | SSE (hoặc JSON) Phase A cho chương đã chốt + diff; commit qua endpoint riêng hoặc cùng commit với `state_only` |
| Finalize | `GET /api/stories/{id}/chapters/{n}/pending` | các patch state còn pending |
| Search | `GET /api/stories/{id}/search` | `q, limit, include_noncanon?`; scope `all`, trả `is_canon`; dùng `SearchIndex` tăng dần |
| Search | `POST /api/stories/{id}/search/reindex` | dựng lại chỉ mục (nút thủ công) |
| AI Chat | `GET/POST/DELETE /api/stories/{id}/chats` | danh sách/tạo/xoá phiên chat |
| AI Chat | `GET/PUT /api/stories/{id}/chats/{chat_id}` | đọc/lưu phiên (Markdown/JSON) |
| AI Chat | `POST /api/stories/{id}/chats/{chat_id}/messages` | SSE (hoặc JSON): gửi tin nhắn, stream trả lời |
| AI Chat | `POST /api/stories/{id}/ai/suggest` | SSE (hoặc JSON): `{kind: "character"|"event"|"beat"|"note", context...}` → đề xuất có cấu trúc (không tự ghi) |
| History | `GET /api/stories/{id}/runs` | danh sách run trong `.harness/runs` + usage |
| History | `GET /api/stories/{id}/runs/{run_id}` | chi tiết request/response đã che key |
| Settings | `GET /api/settings` | đường dẫn thư viện, version (app-level, dùng chung) |
| Settings | `GET /api/stories/{id}/settings` | model/trạng thái key của truyện + 9 prompt (không trả key) |
| Settings | `GET /api/stories/{id}/doctor` | kiểm tra truyện: config, key, Ollama, prompt (9) |

Ghi chú API:

- Các thao tác AI dùng chung `client = LLMClient(cfg, runlog=RunLog(...))`; thiếu
  key/Ollama lỗi → trả lỗi rõ ràng; riêng `check` vẫn quyết định theo hành vi cũ
  (cảnh báo, không chặn).
- **Finalize refactor**: tách `finalize.py` thành `prepare_finalize(...)` (Pha A trả
  `proposal, patches, warns`) và `commit_finalize(...)` (Pha B nhận danh sách
  `accept_patch_ids`); `finalize_chapter` của CLI gọi hai hàm này để hành vi cũ
  không đổi. Preview gán `patch_id` duy nhất cho từng `FilePatch` (ví dụ
  `group:index`, nhiều stub `thuc_the_moi` tách riêng); commit nhận id lẻ hoặc tên
  group (cả group) và quy về tập `FilePatch` được chấp nhận. Bỏ trống
  `accept_patch_ids` = nhận tất cả; patch bị từ chối vào pending như cũ. Endpoint
  commit dùng đúng cơ chế snapshot/rollback; nếu file đổi giữa preview và commit
  thì trả 409 bắt preview lại.
- **`write` không tự check**: endpoint chỉ gọi `write_chapter`; Flutter tự gọi
  `POST .../check` riêng (CLI `write` vẫn giữ `[check] auto = true` như cũ).
- **Chat AI**: thêm prompt `prompts/chat.md` (prompt thứ 9, scaffold cập nhật;
  server story doctor kiểm tra 9 prompt, CLI doctor giữ 8) và model role `chat` tuỳ
  chọn fallback sang `writer` nếu config cũ chưa có (giống `reader` fallback từ
  `check`). Với truyện cũ thiếu `prompts/chat.md`, server tự ghi file từ
  `DEFAULT_PROMPTS` (không ghi đè nếu đã có) trước khi chat. Ngữ cảnh chat = tóm tắt
  truyện + trạng thái nhân vật liên quan + tệp được ghim (character/chapter/event/
  note) + lịch sử phiên (cắt theo ngân sách token hiện có). Chat **không** có quyền
  ghi file; câu trả lời muốn áp dụng thì tác giả bấm nút chèn (ví dụ chèn vào nháp/
  note) hoặc dùng endpoint đề xuất tạo đối tượng mới.
- **Lịch sử AI**: phiên chat lưu `story/ai/chats/<slug>.md` (frontmatter `title`,
  `created`, `updated`, `model`; thân là các khối `## Bạn` / `## Trợ lý` kèm ngày)
  để vẫn là Markdown và tìm kiếm được; run log chi tiết `.harness/runs` chỉ để xem.
- **SSE**: mọi endpoint gọi model (`write`, `rewrite`, `check`, `finalize/preview`,
  `finalize/state-only`, chat messages, `ai/suggest`, `beats/suggest`) trả SSE khi
  request có `Accept: text/event-stream` (Flutter luôn gửi header này), ngược lại
  trả JSON thường (test/CLI dùng). Sự kiện dùng chung `progress`, `delta`, `done`
  (hoặc `result`), `error`; client Flutter dùng `http.Client.send` stream và parse
  event; timeout dài cho lệnh AI nhưng vẫn cho phép huỷ.
- **Huỷ SSE**: đóng kết nối giữa chừng ném tín hiệu huỷ từ `on_delta`, dừng lời gọi
  model ngay, **không ghi file nào** (nháp cũ giữ nguyên), chat chỉ giữ tin nhắn đã
  hoàn tất (bỏ câu trả lời dở), nhả khoá truyện; Flutter hiện phần đã stream với
  nhãn "chưa lưu".
- **Thư viện**: server chỉ nhận `--library <path>` lúc khởi động và phục vụ đúng
  thư viện đó; không nhận đường dẫn thư viện trong request. Đổi thư mục thư viện
  là thiết lập phía app Flutter: lưu cục bộ, khởi động lại tiến trình server con
  với `--library` mới và token mới.

## 8. Giao diện Flutter

### 8.1. Điều hướng

- **Cửa sổ chính** (desktop 1280×800 mặc định, min ~1024×640):
  - **Màn Thư viện** (mở đầu): header tên app + nút Cài đặt/Tạo truyện; lưới thẻ
    truyện (tên, premise 2–3 dòng, `Chương N` gần nhất, số nhân vật/sự kiện, cập
    nhật lần cuối). Tìm/lọc theo tên; menu chuột phải: mở, đổi tên, xoá.
  - **Trang truyện**: sidebar trái gồm tên truyện + điều hướng: Tổng quan/Thế
    giới, Nhân vật, Mốc sự kiện, Cốt truyện, Chương, **Mối dây & trạng thái**, Ghi
    chú, Tìm kiếm, AI, Lịch sử, Cài đặt truyện. Vùng nội dung thay đổi theo mục.
    Nút quay lại Thư viện.
- **Tổng quan**: thẻ tóm tắt (chương mới nhất, tiến độ, số nhân vật/sự kiện,
  pending), danh sách note gần đây, truy cập nhanh.

### 8.2. Các màn chính

1. **Thiết lập thế giới**: 4 tab Premise / Thế giới / Văn phong / Quy tắc; mỗi tab
   editor Markdown (ô lớn, lưu có nút "Lưu" + Ctrl+S, cảnh báo chưa lưu khi rời
   màn; tự lưu nháp UI 2 giây một lần cục bộ, chỉ gửi server khi bấm lưu). Văn
   phong có trường `banned_words` dạng chip thêm/xoá. Có nút "Xem trước".
2. **Nhân vật**:
   - Danh sách/tìm kiếm theo tên, lọc theo trạng thái (không có trường vai trò);
     nút "Thêm nhân vật" và "AI gợi ý nhân vật".
   - Chi tiết: form meta (tên, bí danh, trạng thái, mô tả, tính cách, đặc điểm),
     thân Markdown, panel "Trạng thái hiện tại" (6 trường, sửa qua PATCH states),
     panel "Quan hệ" (từ trường Quan hệ + ghi chú liên quan), danh sách sự kiện
     tham gia kèm mức quan trọng, ghi chú liên quan.
   - Entity loại khác có màn danh sách/chi tiết tương tự trong "Thế giới" (địa
     điểm/vật phẩm/phe phái).
3. **Mốc sự kiện**: timeline dọc; mỗi mốc hiển thị chương (badge), tiêu đề, nhãn
   thời gian, avatar/chip nhân vật chính; vạch "Vị trí hiện tại: chương N". Bấm
   mốc mở chi tiết: mô tả Markdown, danh sách nhân vật tham gia + mức độ quan
   trọng (3 mức, chỉnh trong form sửa), nút sửa/xoá, note liên quan. Nút "Thêm sự
   kiện" và "AI đề xuất từ chương". Form chọn chương/nhãn/chọn nhân vật từ danh
   sách (có thể gõ tên tự do) + chọn mức quan trọng.
4. **Cốt truyện**: cây arc → chương (beat); xem/sửa arc; chọn chương xem beat
   (editor Markdown + meta POV/target/entities/status), nút "Gợi ý beat" (SSE,
   hiện đề xuất, không tự ghi), tiến độ `planned/final`.
5. **Chương**:
   - Danh sách chương 1..N (N = max có beat/chương/nháp): trạng thái `Chưa có
     nháp` / `Nháp` / `Chính thức`, số từ, kết luận kiểm tra, badge pending.
   - Màn chương: tab `Nháp` (editor + lưu), `Chính thức` (chỉ xem, chế độ đọc),
     `Kiểm tra` (báo cáo: kết luận, lỗi theo nguồn code/model/reader, cảnh báo,
     nguồn ngữ cảnh; nút Chạy kiểm tra, checkbox "Đọc như độc giả", nút Viết lại
     theo lỗi / Viết lại cưỡng bức), nút **Viết chương** (chọn lookup auto/off;
     xem streaming vào editor khi viết xong, hiện nguồn đã dùng + cảnh báo).
   - **Chốt chương**: bấm Finalize → gọi preview (hiện loading/stream) → màn duyệt
     gồm từng **patch** với diff tô màu, checkbox nhận/từ chối từng patch (`patch_id`,
     nhiều stub thực thể mới tách riêng được), dòng `Bằng chứng:` (nếu có) và cảnh
     báo; nút "Chốt" gọi commit `{accept_patch_ids}` → hiện kết quả, chuyển trạng
     thái chương; nút huỷ không ghi gì. Có `--skip-state` (chốt nhanh, mọi state
     vào pending) và `state-only` cho pending.
6. **Mối dây & trạng thái**: `summary.md` và `changelog.md` chỉ đọc; danh sách
   thread với cảnh báo stale/quá hạn, đóng/mở/đổi hạn có xác nhận; bảng trạng thái
   nhân vật sửa qua form 6 trường (PUT upsert); nút "Bổ sung state còn thiếu" cho
   pending.
7. **Ghi chú**: danh sách (lọc theo liên kết), editor Markdown, chọn liên kết
   nhân vật/chương/sự kiện bằng chip.
8. **Tìm kiếm**: ô tìm kiếm debounce; toggle "Chỉ nội dung chính thức" (mặc định
   gồm tất cả, bỏ report/index; lọc `is_canon`); kết quả nhóm theo loại, highlight
   đoạn khớp (snippet từ server), bấm mở đúng màn/file tương ứng; chat AI cũng
   nằm trong chỉ mục UI (không tính canon).
9. **AI**:
   - Khung chat: chọn phiên, tạo phiên, chọn "ghim ngữ cảnh" (nhân vật/chương/sự
     kiện/note); tin nhắn stream chữ; nút "Lưu đề xuất vào ..." khi câu trả lời
     phù hợp (mở editor nháp trước khi lưu, không tự ghi).
   - Nút gợi ý theo ngữ cảnh ở các màn (tạo nhân vật/sự kiện/beat/note): gọi
     `/ai/suggest`, hiện form đề xuất có thể sửa rồi "Tạo" hoặc "Huỷ".
10. **Lịch sử**: danh sách phiên chat (mở lại) + danh sách run `.harness/runs`
    (thời gian, role/model, số token, thành công/lỗi); xem chi tiết request/
    response đã che key.
11. **Cài đặt (app)**: thư mục thư viện (lưu cục bộ, khởi động lại server con khi
    đổi), địa chỉ/token server, ngôn ngữ (vi). **Cài đặt truyện** (trong trang
    truyện): model + trạng thái key + doctor của riêng truyện, 9 prompt, mở thư
    mục, xoá truyện.

### 8.3. Trạng thái & xử lý lỗi UI

- Dùng `flutter_riverpod`; mỗi truyện có provider riêng; cache danh sách + chi
  tiết, invalidate sau khi ghi thành công (hoặc cập nhật lạc quan có rollback).
- Mọi nút gọi server có trạng thái `idle/loading/success/error`; lỗi hiện SnackBar
  kèm thông báo tiếng Việt từ server, không mất nội dung đang gõ.
- SSE stream hiển thị tiến độ/partial text; nút Huỷ đóng kết nối → server dừng
  model và không ghi file nào (nháp cũ giữ nguyên); Flutter giữ phần đã stream
  trong editor với nhãn "chưa lưu". Lỗi giữa stream hiện lỗi, không tự ghi; nếu
  server đã ghi xong trước khi lỗi thì tải lại trạng thái mới.
- Khi mất server: banner "Mất kết nối server" + nút thử lại/khởi động lại; các
  form vẫn giữ nội dung nháp trên UI.
- Phím tắt: Ctrl+S lưu, Ctrl+F tìm trong màn, Esc đóng dialog.

## 9. Luồng nghiệp vụ chính (tóm tắt)

### 9.1. Tạo truyện

`POST /api/library/stories {name, premise?}` → `Library.create_story`:
slug hoá tên (unique), tạo thư mục trong thư viện, gọi `init_project(root)`, ghi
`name` vào `story/bible/premise.md` (thay `description`/tên mặc định), nếu có
premise ghi thân; trả tổng quan. UI điều hướng vào trang truyện mới.

### 9.2. Sự kiện & nhân vật

- Tạo nhân vật: `POST /entities` ghi file `bible/characters/<slug>.md` qua
  `write_doc`; nếu trùng `name` báo lỗi 409. Tự thêm mục `### <Tên>` trong
  `character-states.md` với 6 trường `—` và `- Cập nhật đến chương: <chương chính
  thức mới nhất, 0 nếu chưa có>`. Sửa: `backup_file` → `write_doc` (giữ key lạ),
  đổi tên thì đổi heading state tương ứng; rebuild index. Xoá: chuyển file vào
  `.harness/trash/` (có thể khôi phục thủ công), xoá mục state của nhân vật
  (backup trong `.harness/history/`), cảnh báo nếu beats/events/states đang tham
  chiếu. Các thao tác state+nhiều file dùng snapshot/rollback.
- Tạo sự kiện: validate, sinh `id` slug unique, ghi `story/events/evt-<slug>.md`;
  sửa/xoá tương tự (xoá chuyển vào trash); rebuild index + search incremental.
- Nhân vật trong sự kiện: khi lưu, UI/server đối chiếu tên với entity hiện có để
  hiển thị link; không tự tạo entity mới.

### 9.3. Viết/kiểm tra/viết lại

- `POST .../write`: gọi `write_chapter(story, cfg, chapter, client, lookup=...)`;
  stream delta nếu writer stream (callback on_delta), cuối cùng trả metadata
  (sources, words, warnings, lookup). Draft ghi đè qua cơ chế backup hiện có.
  Endpoint **không tự gọi `run_check`** dù `[check] auto = true` (CLI vẫn tự
  check như cũ); Flutter gọi `POST .../check` riêng sau khi viết xong.
- `POST .../check`: gọi `run_check(..., reader=...)`, trả `CheckResult` (issues,
  warnings, conclusion) + nội dung report; UI cập nhật tab Kiểm tra.
- `POST .../rewrite`: đọc report hiện có (hoặc yêu cầu errors/force như CLI),
  gọi `rewrite_chapter`; stream; trả kết quả/cảnh báo.

### 9.4. Finalize hai pha qua UI

1. `preview`: server chạy `generate_summary` + `generate_state_proposal` +
   `build_patches` (Pha A) và trả về danh sách patch `{patch_id, group, path,
   description, diff, evidence, warnings}` — **chưa ghi file**. `patch_id` duy
   nhất cho từng `FilePatch` (group + thứ tự, ví dụ `thuc_the_moi:0`). Nếu
   proposal lỗi JSON → lỗi `StateProposalError` kèm raw; UI hiện lỗi, không ghi gì.
2. Người dùng chọn nhận/từ chối từng patch → `commit {accept_patch_ids}` (có thể
   truyền group để nhận/cả nhóm; payload này được lưu trong phiên preview). Server
   dựng lại đúng các patch đã preview; chống lệch nếu file thay đổi giữa hai bước:
   trả 409 yêu cầu preview lại (lưu preview trong bộ nhớ theo `(story, chapter)`
   hoặc kiểm tra hash file state).
3. Commit gọi `commit_finalize` với tập patch được chấp nhận → Pha B transaction
   như CLI (snapshot/rollback, xoá nháp sau cùng, pending cho patch bị từ chối,
   rebuild index/search).
4. `state-only`: dùng pending hoặc proposal mới cho chương đã chốt, cùng cơ chế
   diff/confirm/commit.

### 9.5. Tìm kiếm

`GET /search?q=...` → server lấy/mở `SearchIndex` của truyện (scope `all`), gọi
`ensure` (tăng dần), chạy BM25 (và semantic nếu `embed` dùng được) → trả top kết
quả kèm snippet + path + kind + chapter + `is_canon`; tham số
`include_noncanon=false` để lọc chỉ nội dung chính thức. UI debounce và hiển thị.
Sau mỗi mutation file, server đánh dấu `ensure` (hoặc chạy ngay nếu rẻ) để chỉ
mục luôn mới; pipeline writer vẫn chỉ dùng scope `canon`.

## 10. An toàn dữ liệu & bảo mật

- Mọi ghi file: `backup_file` vào `.harness/history/` (nếu file tồn tại) + ghi
  nguyên tử (`write_text_atomic`/`write_doc`); lỗi giữa chừng không để file dở.
- Ghi nhiều file (finalize, tạo/đổi tên/xoá entity kèm state) dùng
  snapshot/rollback như `finalize.py`; thao tác UI đơn file không cần transaction
  nhiều file.
- Validate mọi `story_id`, `slug`, `event_id`, `note_id` bằng regex slug an toàn;
  resolve path và kiểm tra `path.is_relative_to(story_root)` trước khi đọc/ghi;
  từ chối `..`, đường dẫn tuyệt đối.
- Server chỉ bind `127.0.0.1`; token header `X-Novel-Token`; không trả nội dung
  `.env`/key; `/runs` che key như `RunLog` hiện tại; CORS tắt (desktop không cần).
- Xoá truyện/entity/event/note: xác nhận rõ ràng; truyện xoá chuyển vào
  `<library>/.trash/<slug>-<timestamp>/` để có thể cứu.
- Không log nội dung nhạy cảm/không log API key; log server ra file app-local
  (không ghi vào `story/`).

## 11. Kiểm thử & nghiệm thu

### 11.1. Backend (`pytest`, không cần mạng)

- Unit/integration cho module mới: `library` (list/create/slug trùng, path
  traversal bị chặn), `events` (parse/render/validate/importance/link),
  `notes`, `entities` (giữ key lạ, backup khi sửa, state lifecycle khi tạo/đổi
  tên/xoá), `states` upsert qua API, `search` tăng dần (sửa 1 file chỉ đổi chunk
  file đó, giữ vector file khác; scope canon vs all), `finalize` refactor (CLI cũ
  94 test vẫn xanh + preview/commit chọn từng patch + rollback + 409 khi lệch).
- API test bằng `fastapi.testclient.TestClient` + FakeLLM cho các endpoint:
  library/story/world/entities/events/notes/outline/chapters/check/write/rewrite/
  finalize/search/chat/runs; auth token; lỗi provider → JSON lỗi; khoá truyện.
- Test SSE: viết helper đọc stream, kiểm tra event `delta` + `done`.
- `pip install -e ".[dev,server]"` chạy được toàn bộ test; bộ test CLI core
  không import fastapi thì vẫn chạy khi không cài server (dùng skip nếu thiếu).

### 11.2. Flutter (`flutter test`, không cần server thật)

- `ApiClient` abstraction + fake data; widget test cho: màn Thư viện (danh sách,
  tạo truyện), trang truyện/navigation, form nhân vật (lưu gọi API), timeline
  sự kiện (sắp theo chương, mở chi tiết, mức quan trọng), màn chương (hiện report,
  finalize preview chọn nhóm → commit payload), tìm kiếm debounce, chat stream
  giả.
- `flutter analyze` sạch.

### 11.3. Nghiệm thu thủ công trên Windows (có Ollama + API free thật)

1. `pip install -e ".[server]"` (hoặc `.venv`), `flutter pub get`, chạy server
   `novel serve --library D:\ThuVienTruyen` + app Flutter; app tự nhận server.
2. Tạo truyện mới → thấy thư mục `ThuVienTruyen\<slug>\...` đầy đủ.
3. Sửa premise/world/style/rules; tạo/sửa nhân vật (tính cách, đặc điểm); thêm
   sự kiện gắn chương + 2 nhân vật khác mức quan trọng; thêm note liên kết; xem
   timeline với vạch vị trí chương hiện tại.
4. Gợi ý beat, viết chương 1 (stream), kiểm tra (bật reader), xem báo cáo, viết
   lại; sửa nháp; finalize preview → từ chối 1 patch → commit; xác nhận file state,
   pending, index; chạy state-only. Thử huỷ giữa stream → nháp cũ không đổi.
5. Tìm kiếm một câu chỉ nằm trong thân nhân vật/ghi chú/sự kiện → ra kết quả; sửa
   1 file → tìm lại thấy cập nhật nhanh, không dựng lại toàn bộ.
6. Chat AI theo ngữ cảnh, stream trả lời, lưu lịch sử, xem run log; tắt Ollama →
   lỗi thân thiện, không mất dữ liệu.

## 12. Trình tự triển khai dự kiến & commit

Chia thành các khối chức năng lớn, commit + push GitHub (`origin main`) sau mỗi
khối:

1. **Server core**: optional deps FastAPI, `library.py`, `events.py`, `notes.py`,
   `entities.py`, mở rộng `finalize` preview/commit, `search` tăng dần, API chính
   (library/story/world/entities/events/notes/states/outline/chapters/search),
   test backend.
2. **Server AI**: write/check/rewrite/finalize qua API, SSE, chat + prompt/model
   `chat`, `/ai/suggest`, runs history, auth/token, test.
3. **Flutter app shell**: project `app/`, theme, kết nối server, Thư viện, tạo
   truyện, trang truyện, màn Thế giới.
4. **Flutter nhân vật + sự kiện + note + cốt truyện**.
5. **Flutter chương + kiểm tra + finalize + tìm kiếm + AI + lịch sử + cài đặt**.
6. **Tài liệu + nghiệm thu**: cập nhật README/spec/plan, test đầy đủ, chạy thủ
   công Windows.

## 13. Điều còn để người triển khai quyết định

- Chi tiết trình bày/thành phần UI cụ thể (màu, widget, bố cục trong từng màn)
  miễn đáp ứng các mục ở phần 8.
- Cách lưu trữ tạm preview finalize giữa hai request (bộ nhớ server hay file tạm
  `.harness/ui-preview.json`) miễn kiểm tra hash chống lệch dữ liệu.
- Cách phát hiện/diệt process server con trên Windows (Job Object hoặc theo dõi
  PID) miễn không treo process khi đóng app.
- Cấu trúc file test/widget chi tiết và lựa chọn package Markdown preview cụ thể.
- Việc giới hạn kích thước file khi UI gửi lên (ví dụ chặn > vài MB) và giới hạn
  số note/event hiển thị mỗi trang.
