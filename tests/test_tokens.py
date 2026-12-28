from novelharness.tokens import estimate_tokens, effective_budget

def test_estimate_tokens_rounds_up():
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 34) == 11          # 34 / 3.3 = 10.3
    assert effective_budget(12000) == 10800
