# Folder Harness viết tiểu thuyết cá nhân

Một công cụ dòng lệnh (CLI) giúp tác giả viết tiểu thuyết dài theo từng chương.
Bộ nhớ truyện là các **folder tài liệu Markdown** do tác giả sở hữu trong `story/`;
harness chỉ là lớp quản lý, đọc/ghi và chọn tài liệu.

- **Hybrid context**: trước khi viết, chương trình tự chọn ngữ cảnh cần thiết
  (beat, văn phong, quy tắc, premise, trạng thái truyện, thực thể được nhắc,
  các đoạn tìm kiếm được bằng BM25 + embedding, đuôi chương trước). Sau đó model
  được hỏi **một lượt** xem còn thiếu file nào trong mục lục không; lỗi ở lượt này
  chỉ cảnh báo, không chặn việc viết.
- **Chi phí 0đ**: model viết dùng API free tier (Gemini hoặc OpenRouter — khai báo
  trong `config.toml`, key lấy từ biến môi trường); các bước tóm tắt / cập nhật
  trạng thái / kiểm tra chạy bằng model nhỏ qua Ollama local; embedding `bge-m3`
  (tuỳ chọn) cũng qua Ollama.
- **Nháp chưa phải canon**: mọi thứ sinh ra ban đầu chỉ là bản nháp
  (`chapters/ch-NNN.draft.md`). Chỉ lệnh `finalize` mới chuyển thành chương chính
  thức và cập nhật trạng thái truyện, sau khi tác giả xem diff và xác nhận.

## Cài đặt

Yêu cầu: Python ≥ 3.11, [Ollama](https://ollama.com) đang chạy (cho các bước local),
và một API key free tier.

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
ollama pull qwen2.5:3b-instruct
ollama pull bge-m3
Copy-Item .env.example .env        # rồi mở .env và điền API key
```

### Cấu hình API key bằng file `.env`

Tạo file `.env` ở thư mục gốc dự án (có thể sao chép từ `.env.example`):

```powershell
Copy-Item .env.example .env
```

Mở `.env` và điền key cần dùng:

```dotenv
GEMINI_API_KEY=...
OPENROUTER_API_KEY=...
```

- `.env` đã được thêm vào `.gitignore` nên **không bao giờ bị commit** lên Git.
- CLI `novel` tự động đọc `.env` ở thư mục gốc dự án (hoặc thư mục truyền qua
  `--root`) trước mỗi lệnh.
- Biến môi trường đã đặt sẵn trong shell (ví dụ `$env:GEMINI_API_KEY = "..."`)
  được ưu tiên hơn giá trị trong `.env`.
- Chỉ cần điền key của provider bạn dùng; mặc định là `GEMINI_API_KEY` (Gemini).
  Nếu chuyển `[model]` sang OpenRouter trong `config.toml` thì điền
  `OPENROUTER_API_KEY`.

Mặc định `config.toml` dùng:

- `writer`, `lookup`: Gemini (`gemini-2.5-flash`, `gemini-2.5-flash-lite`) qua
  `GEMINI_API_KEY`; đổi provider sang OpenRouter bằng cách sửa mục `[model]`.
- `check`, `summary`, `state`: `qwen2.5:3b-instruct` qua Ollama `http://localhost:11434/v1`.
- `embed`: `bge-m3` qua Ollama (tuỳ chọn — nếu không dùng, bỏ dòng `embed` hoặc tắt Ollama,
  tìm kiếm sẽ chỉ còn BM25 và có cảnh báo).

Kiểm tra cấu hình và kết nối:

```powershell
.venv\Scripts\novel init      # chỉ chạy một lần cho dự án mới
.venv\Scripts\novel doctor
```

`doctor` in trạng thái `config.toml`, đủ 8 prompt trong `prompts/`, trạng thái biến
môi trường của từng model, và kết nối tới Ollama. Nếu thiếu key của `writer`,
`doctor` trả mã lỗi 1.

> Mẹo: có thể gọi `python -m novelharness ...` thay cho `novel ...` nếu không muốn
> dùng entry point. Lệnh luôn nhận `--root <thư mục dự án>` để chạy ở nơi khác.

## Bắt đầu nhanh

Tất cả lệnh chạy tại thư mục gốc dự án (hoặc thêm `--root`).

1. **Khởi tạo dự án**

   ```powershell
   novel init
   ```

   Tạo `config.toml`, `prompts/*.md`, `story/` (premise, world, style, rules,
   timeline, state, outline, index...). Chạy lại `novel init` không ghi đè file đã có.

2. **Nhập thế giới của bạn** — sửa tay các file trong `story/`:
   - `story/bible/premise.md`, `world.md`, `style.md` (có `banned_words: [...]`),
     `rules.md`, `timeline.md`.
   - Nhân vật / địa điểm / đồ vật / phe phái: thêm file vào
     `story/bible/characters|locations|items|factions/` với frontmatter
     `type`, `name`, `aliases`, `status`, `description`.
   - `story/outline/arcs/arc-01.md`: outline các arc.

3. **Tạo beat cho chương**

   ```powershell
   novel beats --chapter 1            # gợi ý 5–10 beat từ outline arc, ghi file planned
   # hoặc tự viết story/outline/chapters/ch-001.beats.md
   ```

   Beat là các sự kiện nhỏ của chương, mỗi beat một dòng. Sửa lại beat cho đúng ý
   trước khi viết.

4. **Xem trước ngữ cảnh** (không gọi API, không tốn quota)

   ```powershell
   novel context --chapter 1
   ```

   In tóm tắt các nguồn được nạp, lý do chọn từng file (`pov`, `explicit`, `beat`,
   `search`, `lookup`), số token và ngân sách.

5. **Viết nháp**

   ```powershell
   novel write --chapter 1            # lookup + viết + (mặc định) kiểm tra rẻ
   novel write --chapter 1 --lookup off
   novel write --chapter 1 --dry-run  # chỉ in tóm tắt ngữ cảnh
   ```

   Bản nháp lưu ở `story/chapters/ch-001.draft.md`; bản cũ (nếu có) được sao vào
   `.harness/history/`. Mặc định sau khi viết sẽ tự chạy kiểm tra (`[check] auto = true`).

6. **Kiểm tra / viết lại**

   ```powershell
   novel check --chapter 1            # kiểm tra rẻ bằng code + model local
   novel check --chapter 1 --reader   # thêm một lượt đọc như độc giả (tuỳ chọn)
   novel check --chapter 1 --rewrite  # kiểm tra rồi viết lại nếu có lỗi
   novel rewrite --chapter 1          # chỉ viết lại theo lỗi trong báo cáo
   novel rewrite --chapter 1 --force  # viết lại dù không có lỗi
   ```

   Kết quả ghi ở `story/chapters/ch-001.report.md` (kết luận, lỗi, cảnh báo,
   nguồn ngữ cảnh đã dùng). Mỗi lệnh viết lại tối đa **một lần**; sửa tay trực tiếp
   `ch-001.draft.md` bất cứ lúc nào rồi `novel check` lại.

   Kiểm tra gồm: code deterministic (độ dài, cụm lặp, tên sai, từ cấm, markdown/meta/
   placeholder lọt văn xuôi và cảnh báo văn phong máy — tắt bằng `[check] style_tells = false`),
   model local (mâu thuẫn canon, nhận thức nhân vật, thời gian, vật phẩm, mối dây), và
   cảnh báo mối dây mở quá lâu (`[check] stale_thread_chapters`, mặc định 15 chương).
   Cảnh báo không làm kết luận thành `can_sua` và không tự kích hoạt viết lại.

   `--reader` gọi thêm model role `reader` (mặc định trỏ cùng model Ollama với
   `check`; config cũ thiếu role này tự fallback sang `check`). Lượt đọc chỉ thấy
   tóm tắt truyện, đuôi chương trước và bản nháp (không thấy rules/beat/outline)
   để báo các lỗi `kho_hieu`, `roi_ram`, `lac_nhip` như một độc giả thật. Lỗi của
   lượt đọc được ghi vào báo cáo với nguồn `reader`; nếu model lỗi/trả JSON hỏng
   thì chỉ thành cảnh báo và không chặn kết quả kiểm tra chính.

7. **Đọc, sửa nháp, rồi chốt**

   ```powershell
   novel finalize --chapter 1         # xem diff từng nhóm patch và xác nhận y/N
   novel finalize --chapter 1 --yes   # chấp nhận tất cả (không hỏi)
   ```

   `finalize` gồm 2 pha:
   - **Pha A** (chưa ghi file nào): model local tóm tắt chương (80–150 từ), rồi đề
     xuất JSON cập nhật trạng thái (tóm tắt, sự kiện, mối dây mở/đóng, thay đổi
     trạng thái nhân vật, thực thể mới, mốc thời gian, và tuỳ chọn `bang_chung`
     trích nguyên văn câu trong chương làm bằng chứng). Harness dựng diff cho từng
     nhóm, in kèm dòng `Bằng chứng: "..."` nếu có, và hỏi bạn từng nhóm. Câu bằng
     chứng không tìm thấy trong chương sẽ có cảnh báo (không chặn). Nếu model trả
     JSON hỏng, in phản hồi thô và dừng — chưa có gì bị ghi.
   - **Pha B**: chuyển nháp thành `ch-001.md` (`status: final`), đánh dấu beat
     `final`, áp các nhóm patch bạn đã nhận, dựng lại `story/index.md` và chỉ mục
     tìm kiếm. Nhóm bị từ chối không được ghi; đường dẫn của nó nằm trong
     `.harness/state-pending.json` để nhắc bạn sau.

   Các cờ khác: `--skip-state` (chỉ chuyển nháp thành chương, bỏ qua Pha A, mọi
   file state ghi vào pending) và `--state-only` (chỉ chạy Pha A cho chương đã chốt,
   dùng để dọn pending).

8. **Các lệnh phụ**

   ```powershell
   novel index                        # dựng lại story/index.md + cache mục lục
   novel search "Lâm Thanh"           # tìm trong hồ sơ (BM25, + ngữ nghĩa nếu có embed)
   ```

## Quy ước file

| Loại | Nơi lưu | Frontmatter bắt buộc |
|---|---|---|
| Thực thể | `story/bible/characters|locations|items|factions/<slug>.md` | `type` (`character`, `location`, `item`, `faction`), `name`, `aliases`, `status`, `description` |
| Beat | `story/outline/chapters/ch-NNN.beats.md` | `chapter`, `arc`, `title`, `pov`, `target_words`, `entities`, `status` (`planned` → `final`) |
| Chương chính thức | `story/chapters/ch-NNN.md` | `chapter`, `title`, `pov`, `words`, `status: final`, `finalized` |
| Nháp | `story/chapters/ch-NNN.draft.md` | `chapter`, `title`, `pov`, `status: draft`, `words`, `generated`, `sources` |
| Báo cáo kiểm tra | `story/chapters/ch-NNN.report.md` | `chapter`, `checked`, `conclusion`, `context_sources`, `issues`, `warnings` |

Thân file thực thể viết tự do bằng Markdown (heading, đoạn, ghi chú). Harness không
bao giờ sửa thân file thực thể đã có — khi phát hiện thực thể mới trong lúc finalize,
nó chỉ tạo **stub** mới với `status: draft` để bạn tự bổ sung.

### `story/state/`

- **`summary.md`** — gồm `## Tóm tắt cô đọng (đến chương K)` và
  `## Các chương gần đây` (5 chương gần nhất, mỗi chương 80–150 từ). Khi có hơn 5
  chương, các chương cũ được nén dần vào phần cô đọng (gọi model `summary`; nếu
  model lỗi thì nối thô và cảnh báo).
- **`threads.md`** — mỗi mối dây một dòng:

  ```markdown
  - [ ] T1 | Ai gửi lá thư? | mở ở chương 2
  - [ ] T2 | Bức ảnh cũ | mở ở chương 1 | hạn chương 6
  - [x] T3 | Mất tích ở bến cảng | mở ở chương 1 | đóng ở chương 4
  ```

  ID `T<n>` do harness cấp (max + 1). Khi finalize, `day_dong` phải chép đúng ID;
  ID không tồn tại hoặc đã đóng bị loại kèm cảnh báo. Hạn chót là tuỳ chọn: thêm
  `| hạn chương N` (parser cũng nhận `han_chuong N` / `han chuong N`); dòng cũ
  không có hạn vẫn đọc/ghi y hệt. Mối dây còn mở quá `N` sẽ được cảnh báo
  `đã quá hạn chương ...` trong `context`/`write`/`check`, giữ nguyên khi đóng.
- **`character-states.md`** — mỗi nhân vật một mục `### <Tên>` với đúng 6 trường:

  ```markdown
  ### Lâm Thanh
  - Vị trí: Bến Cảng
  - Tình trạng: tỉnh
  - Đang giữ: bút
  - Quan hệ: —
  - Mục tiêu: tìm thư
  - Thông tin đã biết: —
  - Cập nhật đến chương: 1
  ```

  Patch chỉ thay giá trị của trường có tên; trường lạ hoặc nhân vật chưa có mục bị
  bỏ qua kèm cảnh báo. Thêm nhân vật mới bằng tay trước nếu muốn state được theo dõi.
- **`changelog.md`** — mỗi chương một mục `## Chương N` với các bullet sự kiện.

### `story/bible/timeline.md`

Phần trên do bạn tự viết. Harness chỉ chèn các mốc vào giữa hai marker:

```markdown
<!-- harness:moc-thoi-gian -->
- [Chương 2] Đêm mưa, Lâm Thanh về phòng trọ
<!-- /harness -->
```

Nếu thiếu marker, harness tự thêm khối ở cuối file.

### `story/index.md` và `.harness/`

- `story/index.md` được **tự sinh** từ frontmatter các file — đừng sửa tay; chạy
  `novel index` hoặc để `finalize` dựng lại. Khi vượt `index_tokens`, mục lục bỏ mô
  tả và chỉ giữ 30 chương gần nhất.
- `.harness/` là **cache xoá được bất cứ lúc nào** (`index.json`, `search.sqlite`,
  `runs/<run-id>/`, `history/`, `state-pending.json`). Mọi thứ trong đó tự dựng lại;
  nguồn sự thật duy nhất là các file `.md` trong `story/`. Lưu ý `state-pending.json`
  ghi nhớ các nhóm state chưa áp — chỉ xoá khi bạn tự xử lý xong.
- `runs/<run-id>/` lưu request/response của từng lượt gọi model (đã che key) để
  bạn xem lại vì sao chương được viết như vậy.

## Chi phí & giới hạn

- Mỗi chương thường tốn **2–3 chat call** với API free: 1 lookup + 1 viết (+ 0–1
  viết lại nếu bạn yêu cầu). Các bước tóm tắt / cập nhật trạng thái / kiểm tra chạy
  local bằng Ollama, không tốn quota API.
- Trần cứng `limits.max_api_calls_per_command = 6` chat call mỗi lệnh (embedding
  không tính). Vượt trần → lỗi rõ ràng, không gửi thêm HTTP.
- Token ước lượng `ceil(số_ký_tự / 3.3)`; ngân sách hiệu dụng = 90% `context_tokens`.
  Khi vượt, harness cắt lần lượt: kết quả tìm kiếm → thực thể → trạng thái nhân vật
  → premise/state; không bao giờ cắt beat, văn phong, quy tắc, đuôi chương trước.
  Nếu phần tối thiểu vẫn vượt → dừng với `ContextBudgetError`.
- Tên model free tier thay đổi theo thời gian — sửa `[model]` trong `config.toml`,
  không cần đổi code. Không bao giờ ghi API key vào file được commit; key chỉ đọc
  từ biến môi trường hoặc file `.env` cục bộ (đã nằm trong `.gitignore`).
- Tác giả sửa tay file trong `story/` bất cứ lúc nào — lần dùng kế tiếp, mục lục và
  chỉ mục tìm kiếm tự làm mới theo dấu vân tay file.

## Kiểm tra thủ công (theo spec mục 9)

Sau khi cài đặt với API free thật + Ollama thật, chạy thử:

1. `novel init`, điền premise/world/style/rules, tạo 2–3 thực thể và một arc.
2. `novel beats --chapter 1`, sửa beat, rồi `novel write --chapter 1`; lặp lại cho
   chương 2.
3. `novel context --chapter 2` — kiểm tra danh sách nguồn và lý do chọn từng file;
   thời gian dựng ngữ cảnh phải **dưới 5 giây**.
4. Xem `story/chapters/ch-001.report.md` và lượt lookup trong
   `.harness/runs/<run-id>/`: lookup chọn file hợp lý hoặc trả rỗng; không vượt trần
   6 request/lệnh.
5. `novel finalize --chapter 1` — diff hiện rõ từng nhóm; nhận/từ chối từng nhóm
   hoặc `--yes`; kiểm tra `summary.md`, `threads.md`, `character-states.md`,
   `timeline.md`, `changelog.md`, stub thực thể mới và `index.md`.
6. Chạy toàn bộ trên Windows để chắc chắn đường dẫn và encoding UTF-8 ổn định.
7. Chạy test tự động (không cần mạng):

   ```powershell
   .venv\Scripts\pytest -q
   ```

## Khắc phục sự cố

- **Thiếu env key** — `doctor` và lệnh gọi model báo `Thiếu biến môi trường ...`;
  điền `GEMINI_API_KEY` (hoặc `OPENROUTER_API_KEY`) vào `.env` ở thư mục gốc dự án
  (tạo bằng `Copy-Item .env.example .env`) hoặc đặt biến môi trường trong shell, rồi
  chạy lại. `.env` đã nằm trong `.gitignore`; key không bao giờ được ghi vào log.
- **Ollama chưa chạy** — `doctor` báo `không kết nối được`; khi viết, tìm kiếm ngữ
  nghĩa tự bỏ qua và fallback BM25 (kèm cảnh báo); `check` tự bỏ qua phần model local
  và vẫn báo các lỗi kiểm tra bằng code; `finalize` cần model `summary`/`state` nên
  sẽ báo lỗi provider rõ ràng trước khi ghi bất kỳ file nào.
- **JSON cập nhật trạng thái hỏng** — harness thử lại một lần; vẫn hỏng thì in
  `Lỗi: ...` + `Phản hồi thô của model:` và dừng. Chưa có file nào bị ghi; chạy lại
  hoặc sửa nháp rồi thử lại.
- **State đang pending** — `novel write` / `novel finalize` in cảnh báo
  `Cảnh báo: ... state-pending ...`. Chạy

  ```powershell
  novel finalize --chapter N --state-only
  ```

  để chạy lại Pha A cho chương N và áp các nhóm còn thiếu.
- **Frontmatter hỏng do sửa tay** — lỗi nêu rõ đường dẫn file (`FrontmatterError`),
  CLI in `Lỗi: ...`. Sửa lại khối YAML giữa hai dòng `---`.
- **Beat rỗng** — lệnh dừng với `HarnessError` nêu tên file beat trước khi gọi model.
- **API trả nội dung rỗng / bị chặn** — lệnh dừng với `ProviderError`; bản nháp cũ
  (nếu có) không bị ghi đè.

## Cấu trúc mã nguồn

```
src/novelharness/
  config.py story.py scaffold.py default_prompts.py prompts.py   # cấu hình, layout, prompt
  frontmatter.py tokens.py textutil.py jsonutil.py errors.py     # tiện ích nền
  index.py matching.py retrieval.py                              # mục lục, khớp tên, tìm kiếm
  providers.py runs.py                                           # LLM client + run log
  context.py lookup.py writer.py rewrite.py                      # dựng ngữ cảnh & viết chương
  checks.py beats.py                                             # kiểm tra rẻ, gợi ý beat
  state_files.py finalize.py                                     # cập nhật state 2 pha
  cli.py
tests/                                                           # pytest, không cần mạng
```
