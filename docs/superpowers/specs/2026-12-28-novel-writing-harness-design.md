# Thiết kế: Folder Harness viết tiểu thuyết cá nhân

Ngày: 2026-12-28
Trạng thái: đã duyệt

## 1. Ý định và lý do

Một công cụ cá nhân để tác giả viết tiểu thuyết dài theo từng chương:

- Tác giả tự nhập thế giới, nhân vật, văn phong, outline và **beat** của chương sắp viết
  (beat = các sự kiện nhỏ trong chương, mỗi beat một dòng, ví dụ "A phát hiện lá thư
  trong ngăn kéo").
- Bộ nhớ truyện nằm trong các **folder tài liệu markdown** do tác giả sở hữu. Harness chỉ
  là lớp quản lý, đọc/ghi và chọn tài liệu.
- Khi viết chương N, harness dựng ngữ cảnh từ các folder (hybrid: chương trình chọn
  trước, model được hỏi thêm một lượt nếu cần), gọi model viết truyện, kiểm tra rẻ, rồi
  để tác giả duyệt; sau khi duyệt mới cập nhật trạng thái truyện.

Lý do: giữ canon nhất quán qua truyện dài mà tác giả vẫn kiểm soát hoàn toàn, sửa tay
được mọi lúc, chi phí tiền bằng 0. Người dùng là một tác giả, không cần đồng bộ hay cộng tác.

## 2. Mục tiêu, phi mục tiêu, chống-mục tiêu

### Mục tiêu (MVP)

1. Sinh **một chương tiếp theo** (không phải cả quyển) từ beat + ngữ cảnh đã chọn lọc.
2. Context hybrid: chọn theo chương trình (deterministic) + tối đa một lượt model xin
   đọc thêm file.
3. Mọi bộ nhớ là file `.md` có frontmatter, tác giả đọc và sửa tay được; index tự sinh.
4. Sau khi tác giả chốt chương: cập nhật tóm tắt cuộn, mối dây, trạng thái nhân vật,
   changelog, thực thể mới (có xác nhận diff).
5. Kiểm tra rẻ + viết lại chỉ khi có lỗi hoặc khi tác giả yêu cầu.
6. Chạy trên Windows, tiếng Việt mặc định, chi phí tiền = 0.

### Phi mục tiêu

- GUI/web app, đồng bộ đám mây, cộng tác nhiều người, mobile.
- Sinh cả quyển / nhiều chương liên tiếp không có tác giả duyệt.
- Framework multi-agent; fine-tune/LoRA; memory-as-a-model (MeMo).
- Xuất bản (EPUB/PDF), dịch thuật, kiểm tra chính tả toàn diện, quản lý nhiều truyện.
- Tự động tạo beat là mặc định (có lệnh phụ đề xuất, tác giả vẫn là người chốt).

### Chống-mục tiêu (thất bại dù chạy được)

- Tốn tiền API ngoài ý muốn (bất kỳ lệnh nào cũng có trần số lời gọi).
- Model âm thầm ghi đè hoặc bịa canon; file bible bị sửa mà tác giả không biết.
- Trạng thái cũ/sai làm nhiễm độc các chương sau mà không ai nhận ra.
- Context phình vượt ngân sách token, làm chậm hoặc đắt.
- Mỗi chương cần quá nhiều bước thủ công đến mức không dùng nổi.

## 3. Ràng buộc

- **Tiền = 0.** Viết chương bằng API free tier (Google AI Studio Gemini hoặc OpenRouter
  free) qua giao thức OpenAI-compatible. Tóm tắt/kiểm tra/cập nhật state/embedding bằng
  Ollama local (model 3–4B Q4, embedding `bge-m3`) — chạy tốt trên 16GB RAM + RTX 3050 Ti
  4GB. Không dùng Colab làm server.
- Không tải model lớn local cho viết truyện (7–8B+ quá chậm trên máy).
- Tên model và hạn mức free tier thay đổi theo thời gian → **nằm trong `config.toml`**,
  không hardcode. Số lời gọi API mỗi chương ước tính: 1 (lookup) + 1 (viết) + 0–1 (viết
  lại khi cần) ≈ 2–3.
- Python 3.11+ trên Windows; thư viện tối thiểu: `httpx`, `PyYAML` (và `pytest` cho test).
  Lưu trữ tạm bằng SQLite của stdlib; **không** dùng database làm nguồn sự thật.
- Toàn bộ file UTF-8; mọi đường dẫn dùng `pathlib`.

## 4. Các hướng đã cân nhắc

| Hướng | Ưu | Khuyết | Kết luận |
|---|---|---|---|
| A. Harness nạp sẵn hoàn toàn theo chương trình | Rẻ (1 request/chương), ổn định, dễ test/debug | Có thể sót file mà beat không nhắc tới | Dùng làm lõi |
| B. Model tự gọi tool đọc/tìm file (agentic) | Linh hoạt khi truyện rối | Mỗi lượt là 1 request; model không biết mình thiếu gì nên không tra; khó đoán, khó test | Không dùng làm mặc định |
| C. Hybrid: A + một lượt model xin đọc thêm file | Giữ rẻ/ổn định, vẫn bắt được thiếu sót | Thêm 1 request/chương | **Đã chọn** |
| D. MeMo / train memory model từ các chương | "Bộ nhớ" nằm trong tham số | Cần pipeline sinh QA (~hàng trăm nghìn cặp) + SFT 14B; cập nhật mỗi chương không khả thi; khó sửa/xoá canon; không có bằng chứng giúp văn hay hơn; chi phí vượt 0đ | Loại |
| E. Multi-agent (kiến trúc sư, nhà văn, biên tập viên…) | Nghe "chuyên nghiệp" | Không cần thiết, tốn request, khó kiểm soát | Loại; chỉ giữ bước kiểm tra rẻ |
| F. Fine-tune LoRA/QLoRA cho văn phong | Có thể bắt chước giọng | Không thêm trí nhớ truyện; 4GB VRAM không đủ; cần nhiều dữ liệu mẫu; rủi ro overfit | Loại; thay bằng style guide + few-shot |

Retrieval (tìm kiếm trên file) vẫn là một **thành phần** của hướng C, không phải toàn bộ bộ nhớ.

## 5. Kiến trúc và cấu trúc thư mục

Dự án ở `D:\personal_project` (chỉ một truyện; thư mục truyện đặt trong config).

```
D:\personal_project\
  README.md
  config.toml                      # cấu hình duy nhất
  prompts\                         # mẫu prompt tiếng Việt, tác giả sửa được
    write.md  lookup.md  check.md  rewrite.md  summarize.md  state-update.md  beats.md
  story\
    index.md                       # mục lục tự sinh (không sửa tay)
    bible\
      premise.md                   # tiền đề, chủ đề, độc giả mục tiêu
      world.md                     # bối cảnh, quy tắc thế giới
      style.md                     # văn phong, POV, giọng, điều cấm kỵ
      rules.md                     # ràng buộc canon: điều không thể xảy ra, thứ tự sức mạnh...
      timeline.md                  # mốc thời gian lớn
      characters\*.md  locations\*.md  items\*.md  factions\*.md
    outline\
      arcs\arc-01.md               # outline cấp arc
      chapters\ch-007.beats.md     # beat của từng chương
    chapters\
      ch-001.md ...                # chương chính thức (đã chốt)
      ch-007.draft.md              # bản nháp
    state\
      summary.md                   # tóm tắt cuộn toàn truyện
      threads.md                   # mối dây đang mở/đã đóng
      character-states.md          # trạng thái hiện tại của từng nhân vật
      changelog.md                 # biên niên thay đổi sau mỗi chương
  .harness\                        # cache + log (có thể xoá, tự sinh lại)
    index.json  search.sqlite
    runs\<run-id>\                  # request/response/usage/context của mỗi lần gọi model
    history\                       # bản sao draft/chapter cũ trước khi ghi đè
  src\novelharness\                # mã nguồn Python
  tests\
  docs\superpowers\specs\...
```

### 5.1 Định dạng file

Mọi file nội dung là Markdown có YAML frontmatter (giữa `---`).

**Thực thể** (`bible/characters/lam-thanh.md`):

```yaml
---
type: character            # character | location | item | faction
name: Lâm Thanh
aliases: [Thanh, Lâm ca]   # dùng để nhận diện tên trong beat/chương
status: alive              # true cho thực thể thường
description: Một câu mô tả ngắn cho index
updated: 2026-12-28
---
# Lâm Thanh
## Ngoại hình / Tính cách / Mục tiêu / Quan hệ / Lịch sử
```

Tên file là slug không dấu của `name` (tự sinh khi tạo file, tác giả không phải nhớ).
`description` bắt buộc để lên index. Tác giả sở hữu nội dung bible; pipeline **không bao giờ**
tự sửa thân bài của thực thể đã có, chỉ được tạo file stub mới (mục 9).

**Beat** (`outline/chapters/ch-007.beats.md`):

```yaml
---
chapter: 7
arc: 1
title: Lá thư trong ngăn kéo
pov: Lâm Thanh
target_words: 2200
entities: [Lâm Thanh, Bến Cảng]   # tuỳ chọn: ép nạp hồ sơ này
status: planned                    # planned | drafted | final
---
1. Lâm Thanh về phòng trọ, thấy ngăn kéo hơi hé mở.
2. Cô phát hiện lá thư không có tem...
```

**Chương chính thức** (`chapters/ch-007.md`): frontmatter `chapter, title, pov, words,
status: final, finalized: <ngày>`.

### 5.2 `index.md` — mục lục

Tự sinh từ frontmatter mọi file bible/outline/state + từng chương (số, tiêu đề, một dòng
mô tả lấy từ `summary` của chương hoặc dòng đầu). Dạng gọn:

```
## Nhân vật (18)
- bible/characters/lam-thanh.md — Lâm Thanh (Thanh, Lâm ca) — nữ phóng viên 27 tuổi
...
## Chương (1–6)
- chapters/ch-001.md — Chương 1: ...
```

Mục lục luôn nằm trong lượt lookup-pass và (bản rút gọn) không cần nằm trong prompt viết.
Nếu mục lục vượt ngân sách `index_tokens` (mặc định 1500), rút gọn: giữ tên + alias + đường
dẫn cho thực thể, bỏ mô tả; chỉ giữ 30 chương gần nhất + tóm tắt các arc trước.

### 5.3 Trạng thái

- `state/summary.md`: hai phần — "Tóm tắt cô đọng (đến chương K)" và "Các chương gần đây"
  (mặc định 5 chương gần nhất giữ tóm tắt đầy đủ 80–150 từ; chương cũ hơn được nén dần
  vào phần cô đọng mỗi khi danh sách vượt 5).
- `state/threads.md`: danh sách `- [ ] T3 | mô tả | mở ở chương 3` hoặc `- [x] ... | đóng ở chương 9`.
  **ID `T<n>` do harness cấp** (số nguyên kế tiếp lớn nhất đã dùng + 1); model không tự
  đặt ID, chỉ trả mô tả cho day mới và ID chính xác của day cần đóng (chép từ file này).
- `state/character-states.md`: mỗi nhân vật một mục `### <Tên>` gồm đúng sáu trường dạng
  `- <Trường>: <giá trị>`: `Vị trí`, `Tình trạng`, `Đang giữ`, `Quan hệ`, `Mục tiêu`,
  `Thông tin đã biết`; dòng cuối `- Cập nhật đến chương: N`. Patch của model chỉ được
  **thay giá trị của trường có tên** trong sáu trường này; không thêm/xoá trường, không
  đụng trường không được nhắc tới (patch sai tên trường bị loại, có cảnh báo).
- `state/changelog.md`: mỗi chương một mục `## Chương 7` liệt kê sự kiện chốt + thay đổi.
- `bible/timeline.md`: phần tác giả tự viết; harness chỉ được phép thêm dòng sự kiện vào
  giữa hai mốc `<!-- harness:moc-thoi-gian -->` và `<!-- /harness -->` (dạng
  `- [Chương 7] ...`), và thao tác này luôn nằm trong diff cần xác nhận.

**Luật một nguồn sự thật**: thông tin hiện tại của nhân vật nằm ở `character-states.md`;
thông tin bất biến (ngoại hình, quá khứ) nằm ở file thực thể; các file khác chỉ tham chiếu.
Khi hai file mâu thuẫn, pipeline không tự phán — nó đưa cả hai vào báo cáo kiểm tra và để
tác giả quyết.

## 6. Luồng viết chương — phần hybrid

Lệnh: `novel write --chapter 7` (tuỳ chọn `--lookup auto|off`, `--no-rewrite`, `--dry-run`).

### Bước 1 — Dựng lõi (luôn có)

1. Đọc beat chương N + các file lõi: `style.md`, `rules.md`, `premise.md` (bản rút gọn nếu
   dài), `state/summary.md`, `state/threads.md`, `state/character-states.md` (chỉ mục của
   nhân vật có mặt trong beat + POV, trừ khi file ngắn hơn ngưỡng thì nạp cả).
2. Đuôi chương trước: khoảng 600–800 token cuối của `chapters/ch-(N-1).md` (nếu có).
3. Nhân vật/địa điểm/vật được nhắc trong beat (và frontmatter `entities`): khớp theo
   `name` + `aliases`, không phân biệt hoa thường và dấu tiếng Việt (có ngưỡng an toàn để
   tránh khớp nhầm từ ngắn như "An"). Nạp toàn bộ file thực thể liên quan.

### Bước 2 — Tìm kiếm bổ sung (deterministic)

- Truy vấn = beat + đuôi chương trước + tên các nhân vật liên quan.
- Chia mỗi file thực thể theo heading và mỗi chương cũ thành đoạn ~400–500 token; chunk
  có metadata đường dẫn + vị trí để trích dẫn lại.
- Chấm điểm ứng viên **ngoài** những gì đã nạp ở bước 1: BM25 (SQLite FTS5, stdlib) kết
  hợp cosine với embedding Ollama (`bge-m3`) nếu bật và có sẵn; hợp nhất bằng reciprocal
  rank fusion; nếu không có embedding thì chỉ BM25.
- Lấy dần các chunk theo điểm cho đến khi đầy ngân sách `retrieval_tokens`.

### Bước 3 — Ngân sách

Tổng ngữ cảnh đưa vào model bị chặn bởi `context_tokens` (mặc định 12 000, ước lượng
token ≈ ký tự / 3,3, làm tròn lên, chừa biên an toàn 10%). Thứ tự ưu tiên khi cắt: chunk
tìm kiếm thấp điểm → file thực thể ít liên quan (giữ file được nhắc trực tiếp trong beat
và POV trước) → bớt trạng thái nhân vật phụ; không bao giờ cắt beat, style, hay đuôi
chương trước. Không cắt giữa một file/chunk — bỏ cả đơn vị.

### Bước 4 — Lượt lookup (phần "hybrid")

- Model `lookup` (mặc định model rẻ: `gemini-2.5-flash-lite` free tier; có thể đặt Ollama
  local) nhận: mục lục rút gọn **trừ các file đã nạp**, beat chương N, danh sách file đã
  nạp (chỉ đường dẫn), và chỉ dẫn: *"Nếu để viết chương này còn thiếu thông tin trong file
  nào, trả về JSON `{\"files\": [đường dẫn...]}` tối đa 5; không cần gì thêm thì `{\"files\": []}`."*
- Nhiệt độ 0. Kết quả phải là JSON hợp lệ (chấp nhận code fence); nếu sai → bỏ qua lượt
  lookup, ghi cảnh báo, **không** chặn viết chương.
- Đường dẫn không tồn tại bị loại (ghi log). File hợp lệ được nạp đầy đủ, mỗi file bị cắt
  đột ngột thì thay bằng phần đầu + ghi chú "…(còn tiếp, chưa nạp hết)" nếu vượt
  `lookup_tokens` (mặc định 3000). **Chỉ một lượt duy nhất**; không hỏi lại model lần nữa.
- `--lookup off` bỏ hẳn bước này (tiết kiệm request).

### Bước 5 — Gọi model viết

- Dựng prompt từ `prompts/write.md` với các khối có thẻ rõ ràng: `<van_phong>`, `<quy_tac>`,
  `<tien_de>`, `<trang_thai>`, `<nhan_vat>`, `<beat>`, `<tai_lieu_tim_duoc>`,
  `<doan_truoc>`, `<yeu_cau>` (số chữ mục tiêu, POV, ngôn ngữ, "chỉ viết đúng beat, không
  thêm sự kiện trọng đại mới"). Mỗi tài liệu kèm dòng đường dẫn nguồn.
- Model `writer` mặc định `gemini-2.5-flash` (free tier) hoặc OpenRouter free; nhiệt độ
  ~0.9, top_p 0.95, `max_output_tokens` = target_words × 3 + biên. Stream ra console.
- Lưu `chapters/ch-007.draft.md`; mọi bản cũ đẩy vào `.harness/history/`. Nếu bị cắt vì
  chạm trần token → cảnh báo rõ. Không tự động gọi lại lần hai.

### Bước 6 — Kiểm tra rẻ (không bắt buộc phải sửa)

`novel check --chapter 7` (cũng tự chạy sau `write` nếu `check.auto = true`):

1. **Kiểm tra bằng code (luôn chạy, 0đ)**: độ dài so với `target_words` (±25%); cụm từ lặp
   (3–4 từ lặp ≥ 3 lần, bỏ stopword); tên gần giống tên chuẩn/alias (cùng chữ khác dấu hoặc
   khác 1 ký tự — báo nghi viết sai tên); danh sách `banned_words` trong frontmatter
   `style.md` nếu có.
2. **Kiểm tra bằng model local** (`prompts/check.md`, mặc định Ollama model 3–4B, nếu
   Ollama không có thì bỏ qua và nói rõ trong báo cáo). Đầu vào: chương nháp, **beat của
   chương**, `rules.md` (và các luật trong `style.md` liên quan POV/tên gọi), tóm tắt
   trạng thái, trạng thái các nhân vật có mặt trong chương, hồ sơ gọn các nhân vật/địa
   điểm đã nạp (không cần toàn bộ prompt viết). Đầu ra JSON ngắn:
   `{"ket_luan":"ok"|"can_sua","loi":[{"loai":"mau_thuan|ten|pov|thieu_beat|lap",
   "trich_doan":"...","van_de":"...","goi_y":"..."}]}` tối đa ~8 lỗi. Chỉ báo lỗi thật
   nghiêm trọng; không nhận xét văn phong chung chung.
3. Báo cáo lưu `chapters/ch-007.report.md` + in ra. **Không tự sửa.** Frontmatter của báo
   cáo ghi `context_sources:` = danh sách đường dẫn các file đã dùng để viết chương.

`novel rewrite --chapter 7` (hoặc `novel check --rewrite`): gọi `writer` thêm một lần với
draft hiện tại + danh sách lỗi + ngữ cảnh dựng lại **từ nội dung hiện tại** của các file
ghi trong `context_sources` của báo cáo (file nào đã bị xoá thì cảnh báo và bỏ qua; không
có báo cáo thì dựng lại theo thuật toán chọn của `write`, không gọi lookup lần nữa). Nhờ
vậy sửa tay file canon xong rồi rewrite vẫn ăn theo bản mới, và không phụ thuộc `.harness`.
Lưu draft mới, bản trước đẩy vào history. Tối đa 1 lần viết lại mỗi lệnh; không vòng lặp.

## 7. Chốt chương và cập nhật bộ nhớ

`novel finalize --chapter 7 [--yes] [--skip-state]` — chỉ sau khi tác giả đồng ý nội dung nháp.
Chạy **hai pha**: đề xuất thay đổi trước, ghi file sau.

**Pha A — đề xuất (chưa ghi file nào vào thư mục truyện):**

1. Gọi model `summary` (local 3–4B) tóm tắt chương nháp 80–150 từ; gọi model `state`
   (local 3–4B, `prompts/state-update.md`) với tóm tắt + chương nháp + beat + các file
   `state/` hiện tại, yêu cầu JSON gồm:
   - `tom_tat`: chuỗi;
   - `day_moi[]`: `{mo_ta}` (harness tự cấp ID `T<n>` kế tiếp);
   - `day_dong[]`: danh sách ID đang mở cần đóng (model chép đúng ID từ `threads.md`);
   - `trang_thai_thay_doi[]`: `{nhan_vat, truong, gia_tri_moi}` với `truong` thuộc đúng
     sáu trường ở mục 5.3;
   - `thuc_the_moi[]`: `{type, ten, bi_danh[], mo_ta}`;
   - `moc_thoi_gian[]`: chuỗi các mốc thời gian.
2. JSON lỗi → thử lại 1 lần → vẫn lỗi thì in phản hồi thô, hướng dẫn sửa tay, và dừng
   (chưa có gì được ghi; chương vẫn là nháp).
3. Dựng diff cho từng nhóm: tóm tắt cuộn, `threads.md` (day mới + day đóng; ID không tồn
   tại/đã đóng bị loại kèm cảnh báo), `character-states.md` (chỉ thay giá trị trường có
   tên; nhân vật chưa có mục thì bỏ qua và gợi ý tạo thực thể), `bible/timeline.md` (chèn
   trong mốc harness), `changelog.md`, file stub thực thể mới. Hiển thị diff và hỏi xác
   nhận từng nhóm; `--yes` chấp nhận tất cả. Nhóm nào tác giả từ chối thì **không ghi**,
   ghi đường dẫn file đó vào `.harness/state-pending.json`.

**Pha B — ghi (chỉ sau khi Pha A xong):**

4. Chuyển `ch-007.draft.md` → `chapters/ch-007.md` (backup bản cũ vào history), beat
   `status: final`, áp các nhóm đã được chấp nhận (ghi file tạm rồi đổi tên), cập nhật
   tóm tắt cuộn theo mục 5.3 (thêm vào "gần đây"; quá 5 thì nén chương cũ nhất), thêm
   `## Chương 7` vào changelog, tạo stub thực thể mới (`status: draft`, thân chỉ có một
   đoạn trích từ chương — **không** sửa file cũ), áp mốc thời gian, dựng lại index + chỉ
   mục tìm kiếm.

**Ngoại lệ:**

- `--skip-state`: bỏ Pha A, chỉ làm Pha B với thao tác chuyển chương + beat + index; mọi
  file state ghi vào `.harness/state-pending.json` để nhắc.
- Khi `.harness/state-pending.json` khác rỗng, `write`/`context` in cảnh báo liệt kê nó;
  lệnh `novel finalize --chapter N --state-only` chỉ chạy lại Pha A cho chương N.
- Tác giả sửa tay bất kỳ file nào sau đó: index và chỉ mục tự làm mới theo mtime/hash ở
  lần dùng kế tiếp (`index` chạy ngầm, không cần lệnh riêng).

`novel beats --chapter 7`: lệnh phụ tuỳ chọn — đề xuất 5–10 beat từ outline arc + tóm tắt
trước đó, ghi ra `ch-007.beats.md` với `status: planned` để tác giả sửa. Mặc định tác giả
tự nhập beat.

## 8. CLI, cấu hình, nhà cung cấp model

Lệnh: `novel init` (tạo khung thư mục + file mẫu), `doctor` (kiểm tra API key, Ollama,
model), `index`, `context --chapter N` (in các file sẽ nạp + số token ước tính, không gọi
API), `write`, `check`, `rewrite`, `finalize`, `beats`, `search "truy vấn"` (thử tìm kiếm).

`config.toml` (đọc bằng `tomllib`):

```toml
[story]
dir = "story"
language = "vi"

[budget]
context_tokens = 12000
index_tokens = 1500
retrieval_tokens = 2500
lookup_max_files = 5
lookup_tokens = 3000

[provider.gemini]
base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
api_key_env = "GEMINI_API_KEY"
[provider.openrouter]
base_url = "https://openrouter.ai/api/v1"
api_key_env = "OPENROUTER_API_KEY"
[provider.ollama]
base_url = "http://localhost:11434/v1"
api_key_env = ""

[model]
writer = { provider = "gemini", name = "gemini-2.5-flash", temperature = 0.9, top_p = 0.95, stream = true }
lookup = { provider = "gemini", name = "gemini-2.5-flash-lite", temperature = 0.0 }
check  = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.0 }
summary = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.2 }
state  = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.2 }
embed  = { provider = "ollama", name = "bge-m3" }   # tắt bằng cách bỏ mục này

[limits]
max_api_calls_per_command = 6
timeout_seconds = 180
max_retries = 2
```

Mọi nhà cung cấp dùng chung một client HTTP OpenAI-compatible (`/chat/completions`,
`/embeddings`) viết bằng `httpx`; Ollama dùng endpoint OpenAI của nó. API key chỉ lấy từ
biến môi trường, không ghi vào log hay story. Lỗi 429/5xx: thử lại tối đa 2 lần có backoff
(tôn trọng `Retry-After`); hết lượt → báo lỗi tiếng Việt rõ ràng, dừng. Mọi lời gọi ghi
vào `.harness/runs/<run-id>/` (request đã che key, response, usage, danh sách file đã nạp).

## 9. Kiểm thử và nghiệm thu

- **Unit test** (pytest, không mạng): parse/ghi frontmatter; dựng index + rút gọn theo
  ngân sách; khớp alias không dấu (kể cả ca dễ nhầm); chọn ngữ cảnh trên truyện mẫu (đúng
  file, đúng thứ tự ưu tiên, không vượt ngân sách); parse JSON lookup/check/state (kể cả
  code fence, JSON hỏng); áp patch state (threads, character-states, tóm tắt cuộn khi >5);
  checks lặp từ/viết sai tên; retry/backoff của client với HTTP giả lập; giới hạn số lời gọi.
- **End-to-end** với provider giả (không gọi mạng): `init` → `beats` → `write` → `check`
  → `rewrite` → `finalize` cho ra đúng bộ file, log và history mong đợi.
- **Nghiệm thu tay với API free + Ollama thật**: viết thử 2 chương liền; `context
  --chapter N` in ra rõ file nào được chọn vì lý do gì; lookup-pass chọn được file hợp lý
  hoặc trả rỗng; `finalize` cập nhật đúng tóm tắt/trạng thái sau khi xác nhận diff; không
  có request nào vượt trần; chạy ổn trên Windows; dựng context < 5 giây.

## 10. Việc để người xây tự quyết

- Câu chữ cụ thể của các prompt trong `prompts/` (giữ tiếng Việt, có thể chỉnh sau).
- Công thức chấm điểm tìm kiếm, cách chia chunk, trọng số RRF.
- Nhịp nén tóm tắt cô đọng (mỗi lần 1 chương hay gộp lô) miễn giữ tối đa 5 chương gần đây.
- Cách trình bày diff (in theo nhóm hay dùng định dạng unified) và chi tiết định dạng JSON nội bộ.
- Cách ước lượng token chính xác hơn (nếu muốn) — nhưng phải chừa biên an toàn.
- Cấu trúc module trong `src/novelharness/`, tên hàm, chi tiết logging.

## 11. Các quyết định mình đã tự chốt (đánh dấu để tác giả kiểm)

1. **Giao diện**: chỉ CLI, tiếng Việt mặc định, một truyện.
2. **Beat**: tác giả tự nhập; lệnh `beats` chỉ là tiện ích đề xuất.
3. **Lookup-pass**: tối đa 1 lượt, tối đa 5 file, lỗi thì bỏ qua chứ không chặn viết; tắt
   được bằng `--lookup off`.
4. **Viết lại**: không tự động; chỉ khi gọi `rewrite`/`check --rewrite`; mỗi lệnh tối đa 1 lần.
5. **Canon**: bản nháp chưa phải canon; chỉ `finalize` (sau khi người dùng duyệt) mới cập
   nhật state; mọi thay đổi state đều hiện diff và cần xác nhận (trừ khi `--yes`).
6. **Không dùng DB làm nguồn sự thật**: chỉ SQLite cache cho tìm kiếm; xoá `.harness/` là
   mọi thứ tự dựng lại được.
7. **Công nghệ**: Python 3.11+, `httpx` + `PyYAML`; mọi model qua một client OpenAI-compatible.
8. **Embedding**: tuỳ chọn, mặc định dùng `bge-m3` qua Ollama nếu có; không có thì BM25 thuần.
9. **File thực thể đã có**: pipeline không bao giờ tự sửa; thực thể mới chỉ tạo stub.

## 12. Bổ sung sau nghiên cứu prior art (Đợt 1)

- **Kiểm tra văn phong máy**: `check_ai_tells` phát hiện lỗi cứng (markdown lọt văn xuôi,
  câu meta, placeholder trong ngoặc vuông) và cảnh báo heuristic (mẫu "không phải… mà là",
  "không chỉ… mà còn", dày đặc "như thể/dường như/có vẻ như/một cách", từ kỹ thuật lọt truyện).
  Bật/tắt bằng `[check] style_tells = true`; cảnh báo không làm đổi `ket_luan`/`conclusion`.
- **Model check sâu hơn**: nạp thêm `state/threads.md`, `bible/timeline.md`, đuôi chương trước;
  bổ sung loại lỗi `nhan_thuc`, `thoi_gian`, `vat_pham`; prompt `state-update` nhắc cập nhật
  `Thông tin đã biết` khi nhân vật học điều mới. Không tăng số call.
- **Finalize Phase B giao dịch**: snapshot các file sắp ghi (chương, beat, patch, draft,
  pending, index); lỗi giữa chừng thì khôi phục toàn bộ; chỉ xoá nháp sau khi mọi thứ thành công.
  `--state-only` cũng ghi patch theo cơ chế snapshot/rollback.
- **Cảnh báo mối dây mở lâu**: `stale_thread_warnings` dùng ngưỡng `[check] stale_thread_chapters`
  (mặc định 15); hiện trong cảnh báo `context`/`write` và `check`, không đổi kết luận nếu
  không có lỗi thật. Format `threads.md` hiện tại giữ nguyên.

## 13. Bổ sung Đợt 2 (bằng chứng state, reader audit, hạn mối dây)

- **Bằng chứng state (tuỳ chọn)**: `StateProposal.evidence` / `FilePatch.evidence` đọc từ
  khoá `bang_chung` (chuỗi hoặc mảng chuỗi) trong JSON `state`. `build_patches` kiểm tra
  từng trích đoạn có xuất hiện trong chương nháp (casefold, gộp khoảng trắng) và cảnh báo
  nếu không tìm thấy; diff in dòng `Bằng chứng: "..."`; pending snapshot giữ `bang_chung`.
  Không có `bang_chung` thì hành vi cũ giữ nguyên.
- **Reader audit (tuỳ chọn, mặc định tắt)**: `novel check --chapter N --reader` gọi thêm
  model role `reader` (prompt `prompts/reader.md`, mặc định Ollama 3b; config cũ thiếu role
  tự fallback sang `check`). Ngữ cảnh chỉ gồm tóm tắt truyện, đuôi chương trước và chương
  nháp (không rules/beat/outline); lỗi loại `kho_hieu|roi_ram|lac_nhip|khac`, nguồn
  `reader`, tối đa 5; model lỗi/JSON hỏng chỉ thành cảnh báo. Tổng prompt thành 8.
- **Hạn mối dây (tuỳ chọn)**: `ThreadItem.han_chuong`; `threads.md` thêm `| hạn chương N`
  (parser nhận `hạn chương`/`han_chuong`/`han chuong`, thứ tự đoạn linh hoạt, dòng cũ đọc
  ghi y hệt); hạn được giữ khi đóng. `stale_thread_warnings` thêm cảnh báo `đã quá hạn
  chương D (hiện chương C)` khi `current_chapter > han_chuong` (chỉ cảnh báo, không đổi
  `conclusion`).
