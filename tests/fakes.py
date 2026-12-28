from novelharness.providers import ChatResult
from novelharness.errors import ProviderError


class FakeLLM:
    def __init__(self):
        self.replies = {}
        self.calls = []

    def queue(self, role, text, finish_reason="stop"):
        item = text if isinstance(text, Exception) else (text, finish_reason)
        self.replies.setdefault(role, []).append(item)

    def chat(self, role, messages, *, max_tokens=None, stream=None, on_delta=None):
        self.calls.append(
            {"role": role, "messages": messages, "max_tokens": max_tokens, "stream": stream}
        )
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
