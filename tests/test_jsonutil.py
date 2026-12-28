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
