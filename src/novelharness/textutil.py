from __future__ import annotations

import re
import unicodedata

_RAW_STOPWORDS = (
    "và là của có không những các một được cho trong khi đã sẽ đang này đó với để thì "
    "mà như từ đến về ra vào lên xuống cũng nhưng hay hoặc nếu vì nên lại rồi ở tại bằng "
    "bị do theo sau trước trên dưới giữa rất quá lắm thế vậy nhé ạ à ơi"
)


def normalize_text(text: str) -> str:
    """Casefold, strip Vietnamese diacritics (đ -> d), collapse whitespace, strip."""
    text = text.casefold()
    # đ/Đ does not decompose under NFD
    text = text.replace("đ", "d")
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return " ".join(text.split())


VI_STOPWORDS: frozenset[str] = frozenset(normalize_text(w) for w in _RAW_STOPWORDS.split())


def words(text: str) -> list[str]:
    return re.findall(r"\w+", normalize_text(text))
