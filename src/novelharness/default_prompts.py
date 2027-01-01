from __future__ import annotations

DEFAULT_CONFIG_TOML = '''[story]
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
reader = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.0 }
summary = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.2 }
state  = { provider = "ollama", name = "qwen2.5:3b-instruct", temperature = 0.2 }
embed  = { provider = "ollama", name = "bge-m3" }

[limits]
max_api_calls_per_command = 6
timeout_seconds = 180
max_retries = 2

[check]
auto = true
style_tells = true
stale_thread_chapters = 15
'''

DEFAULT_PROMPTS: dict[str, str] = {
    "write": (
        "Bạn là một tiểu thuyết gia tiếng Việt. Nhiệm vụ: viết một chương truyện hoàn chỉnh dựa trên hồ sơ được cung cấp.\n"
        "- Chỉ dùng thông tin có trong các khối hồ sơ (văn phong, quy tắc, tiền đề, trạng thái, nhân vật, beat, tài liệu tìm được, đoạn trước).\n"
        "- Viết đúng và đủ các beat theo thứ tự; không thêm sự kiện trọng đại ngoài beat.\n"
        "- Không viết tiêu đề, số chương, ghi chú hay lời giải thích ngoài truyện; chỉ trả về văn xuôi của chương.\n"
        "- Viết liền mạch, đúng POV và giọng văn đã cho.\n"
        "- Nếu hồ sơ thiếu dữ kiện, viết trung tính, không tự bịa thêm chi tiết quan trọng.\n"
        "- Mỗi tài liệu đều có đường dẫn nguồn trong chú thích; không chép lại chú thích đó vào truyện."
    ),
    "lookup": (
        "Bạn là trợ lý tra cứu hồ sơ truyện. Bạn chỉ được trả về đúng một đối tượng JSON dạng {\"files\": [\"đường_dẫn\", ...]}.\n"
        "- Chỉ chọn đường dẫn có trong mục lục được cung cấp và chưa được nạp.\n"
        "- Chọn tối đa số file được yêu cầu, chỉ những file còn thiếu để viết chương đúng canon.\n"
        "- Nếu đã đủ thông tin, trả về {\"files\": []}.\n"
        "- Không giải thích, không thêm chữ nào ngoài JSON."
    ),
    "check": (
        "Bạn là biên tập viên kiểm tra chương nháp của một tiểu thuyết. Hãy tìm các lỗi nghiêm trọng về mâu thuẫn canon, tên riêng, POV, thiếu beat hoặc lặp ý, dựa trên quy tắc, style, tóm tắt trạng thái, hồ sơ và beat được cung cấp.\n"
        "Đối chiếu thêm mối dây đang mở (threads), dòng thời gian (timeline), đoạn cuối chương trước và trạng thái nhân vật để bắt các lỗi: nhân vật hành xử như thể biết điều chưa được tiết lộ (nhan_thuc), mâu thuẫn thời gian/thứ tự sự kiện (thoi_gian), dùng vật phẩm không có hoặc đã mất (vat_pham).\n"
        "Chỉ trả về đúng một JSON dạng: {\"ket_luan\": \"ok\" hoặc \"can_sua\", \"loi\": [{\"loai\": \"mau_thuan|ten|pov|thieu_beat|lap|nhan_thuc|thoi_gian|vat_pham\", \"trich_doan\": \"...\", \"van_de\": \"...\", \"goi_y\": \"...\"}]}.\n"
        "- Tối đa 8 lỗi nghiêm trọng nhất; nếu không có lỗi trả về {\"ket_luan\": \"ok\", \"loi\": []}.\n"
        "- Không nhận xét chung về văn phong; không giải thích ngoài JSON."
    ),
    "reader": (
        "Bạn là một độc giả khó tính vừa đọc bản nháp chương này. Chỉ dựa trên tóm tắt truyện, đoạn cuối chương trước và chương nháp được cung cấp (không có quy tắc hay outline), hãy chỉ ra những chỗ khó hiểu, rối rắm, lạc nhịp hoặc thiếu móc nối khiến người đọc khó theo dõi.\n"
        "Chỉ trả về đúng một JSON dạng: {\"ket_luan\": \"ok\" hoặc \"can_sua\", \"loi\": [{\"loai\": \"kho_hieu|roi_ram|lac_nhip|khac\", \"trich_doan\": \"...\", \"van_de\": \"...\", \"goi_y\": \"...\"}]}.\n"
        "- Tối đa 5 góp ý đáng kể nhất; nếu ổn trả về {\"ket_luan\": \"ok\", \"loi\": []}.\n"
        "- Không nhận xét lỗi chính tả vặt, không giải thích ngoài JSON."
    ),
    "rewrite": (
        "Bạn là tiểu thuyết gia đang sửa lại một chương nháp. Giữ nguyên cốt truyện và các beat đã cho, chỉ sửa các lỗi được liệt kê và những chỗ trái canon trong hồ sơ.\n"
        "- Không thêm sự kiện mới ngoài beat.\n"
        "- Trả về toàn bộ chương đã sửa, chỉ văn xuôi, không tiêu đề, không ghi chú hay giải thích."
    ),
    "summarize": (
        "Bạn là trợ lý tóm tắt truyện. Hãy viết một đoạn tóm tắt tiếng Việt 80–150 từ, chỉ nêu các sự kiện và thay đổi quan trọng của chương, bám sát văn bản được cung cấp.\n"
        "Nếu yêu cầu có chữ \"nén\", hãy viết một đoạn cô đọng mới (tối đa 150 từ) gộp bản cũ và các tóm tắt mới được cung cấp; chỉ trả về đoạn văn, không tiêu đề."
    ),
    "state-update": (
        "Bạn là trợ lý cập nhật trạng thái truyện sau khi một chương đã chốt. Chỉ trả về đúng một JSON, không giải thích, với các khóa:\n"
        "{\n"
        "  \"tom_tat\": \"tóm tắt chương 80–150 từ\",\n"
        "  \"su_kien\": [\"các sự kiện chốt của chương\"],\n"
        "  \"day_moi\": [{\"mo_ta\": \"mô tả mối dây mới\"}],\n"
        "  \"day_dong\": [\"ID mối dây đang mở cần đóng, chép đúng ID từ threads.md\"],\n"
        "  \"trang_thai_thay_doi\": [{\"nhan_vat\": \"...\", \"truong\": \"...\", \"gia_tri_moi\": \"...\"}],\n"
        "  \"thuc_the_moi\": [{\"type\": \"character|location|item|faction\", \"ten\": \"...\", \"bi_danh\": [], \"mo_ta\": \"...\"}],\n"
        "  \"moc_thoi_gian\": [\"mốc thời gian\"],\n"
        "  \"bang_chung\": [\"câu trích nguyên văn trong chương làm bằng chứng (tuỳ chọn)\"]\n"
        "}\n"
        "- `truong` chỉ được là một trong sáu trường: Vị trí, Tình trạng, Đang giữ, Quan hệ, Mục tiêu, Thông tin đã biết.\n"
        "- Khi nhân vật học được điều mới hoặc thay đổi nhận thức, hãy cập nhật trường `Thông tin đã biết` (không chỉ ghi vào tóm tắt).\n"
        "- `bang_chung` là tuỳ chọn: có thể trích 1–2 câu nguyên văn trong chương làm bằng chứng cho các thay đổi quan trọng.\n"
        "- Chỉ ghi những điều chương thực sự xác lập; chương nào không có thì để mảng rỗng.\n"
        "- Không chép lời giải thích; chỉ một JSON hợp lệ."
    ),
    "beats": (
        "Bạn là trợ lý lập kế hoạch chương cho tiểu thuyết. Hãy đề xuất 5–10 beat cho chương được yêu cầu, dựa trên outline arc, tóm tắt truyện và đoạn chương trước.\n"
        "- Mỗi beat một dòng, bắt đầu bằng \"1. \", \"2. \", ...\n"
        "- Chỉ trả về danh sách beat, không tiêu đề, không giải thích."
    ),
    "chat": (
        "Bạn là trợ lý biên tập cho một tiểu thuyết tiếng Việt. Hãy trả lời bằng Markdown, bám sát ngữ cảnh trong khối <ngu_canh>, tài liệu được ghim và lịch sử cuộc trò chuyện.\n"
        "- Bạn không có quyền ghi hay sửa file; không được tự nhận đã sửa, lưu hay áp dụng thay đổi nào.\n"
        "- Khi đề xuất nội dung mới hoặc chỉnh sửa, trình bày rõ ràng thành đoạn/khối văn bản đề xuất (kèm vị trí áp dụng nếu phù hợp) để tác giả tự sao chép và lưu.\n"
        "- Nếu ngữ cảnh thiếu thông tin, nói rõ điều còn thiếu thay vì tự bịa chi tiết quan trọng.\n"
        "- Trả lời ngắn gọn, hữu ích, đúng vai biên tập viên; không bịa trích dẫn ngoài ngữ cảnh."
    ),
}

STORY_TEMPLATES: dict[str, str] = {
    "index.md": "# Mục lục truyện\n\n(Mục lục chưa được dựng; chạy `novel index` để tạo.)\n",
    "bible/premise.md": (
        "---\nname: Tiền đề\ndescription: Ý tưởng trung tâm, bối cảnh và xung đột chính\n---\n\n"
        "# Tiền đề\n\n(Mô tả ngắn ý tưởng trung tâm, bối cảnh, xung đột và giọng truyện.)\n"
    ),
    "bible/world.md": (
        "---\nname: Thế giới\ndescription: Thiết lập thế giới và các quy luật\n---\n\n"
        "# Thế giới\n\n(Các thiết lập chung: địa lý, thời đại, xã hội, quy luật đặc biệt.)\n"
    ),
    "bible/style.md": (
        "---\nname: Văn phong\ndescription: Giọng văn và quy ước trình bày\nbanned_words: []\n---\n\n"
        "# Văn phong\n\n(Giọng kể, POV, nhịp câu, quy ước gọi tên và các từ/cụm cần tránh.)\n"
    ),
    "bible/rules.md": (
        "---\nname: Quy tắc\ndescription: Các quy tắc canon và ràng buộc khi viết\n---\n\n"
        "# Quy tắc\n\n(Những điều bắt buộc và cấm khi viết truyện.)\n"
    ),
    "bible/timeline.md": (
        "---\nname: Dòng thời gian\ndescription: Các mốc thời gian do tác giả và harness ghi\n---\n\n"
        "# Dòng thời gian\n\n"
        "<!-- harness:moc-thoi-gian -->\n"
        "<!-- /harness -->\n"
    ),
    "state/summary.md": (
        "# Tóm tắt truyện\n\n"
        "## Tóm tắt cô đọng (đến chương 0)\n"
        "(chưa có)\n\n"
        "## Các chương gần đây\n"
    ),
    "state/threads.md": "# Mối dây\n\n",
    "state/character-states.md": "# Trạng thái nhân vật\n\n",
    "state/changelog.md": "# Biên niên\n\n",
    "outline/arcs/arc-01.md": (
        "---\ntitle: Arc 1\n---\n\n"
        "# Arc 1\n\n(Mô tả diễn biến chính của arc 1.)\n"
    ),
}
