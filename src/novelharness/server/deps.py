"""Trạng thái dùng chung của server: khoá theo truyện, cache SearchIndex, dạng lỗi."""

from __future__ import annotations

import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from ..config import Config
from ..errors import (
    ConflictError,
    HarnessError,
    NotFoundError,
    ProviderError,
    ValidationError,
)
from ..library import Library
from ..retrieval import SearchIndex


class LockManager:
    """Khoá tuần tự theo slug truyện.

    - ``hold(slug)``: ngữ cảnh blocking acquire/release cho thao tác ghi/AI.
    - ``try_acquire(slug)`` / ``release(slug)``: dành cho SSE (vòng đời có thể
      được nhả từ luồng khác); chỉ nhả khoá nếu chính ``try_acquire`` đã giữ nó.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._acquired: set[str] = set()

    def lock_for(self, slug: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(slug)
            if lock is None:
                lock = threading.Lock()
                self._locks[slug] = lock
            return lock

    @contextmanager
    def hold(self, slug: str) -> Iterator[None]:
        lock = self.lock_for(slug)
        lock.acquire()
        try:
            yield
        finally:
            lock.release()

    def try_acquire(self, slug: str) -> bool:
        lock = self.lock_for(slug)
        if not lock.acquire(blocking=False):
            return False
        with self._guard:
            self._acquired.add(slug)
        return True

    def release(self, slug: str) -> None:
        """Nhả khoá đã giữ bởi try_acquire(slug); gọi khi chưa giữ là no-op an toàn."""
        with self._guard:
            held = slug in self._acquired
            if held:
                self._acquired.discard(slug)
            lock = self._locks.get(slug)
        if held and lock is not None and lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass

    def is_locked(self, slug: str) -> bool:
        return self.lock_for(slug).locked()


class SearchCache:
    """LRU tối đa 4 SearchIndex đang mở (mỗi truyện một cái); evict thì đóng."""

    def __init__(self, max_size: int = 4) -> None:
        self._max_size = max(1, int(max_size))
        self._guard = threading.Lock()
        self._items: OrderedDict[str, SearchIndex] = OrderedDict()

    def get(self, slug: str, cfg: Config) -> SearchIndex:
        with self._guard:
            index = self._items.get(slug)
            if index is not None:
                self._items.move_to_end(slug)
                return index
            index = SearchIndex(Path(cfg.cache_dir) / "search.sqlite")
            self._items[slug] = index
            while len(self._items) > self._max_size:
                _, oldest = self._items.popitem(last=False)
                try:
                    oldest.close()
                except Exception:  # noqa: BLE001 - đóng cache cũ không được làm sập request
                    pass
            return index

    def close(self, slug: str) -> None:
        """Đóng và bỏ index của một truyện (vd trước khi xoá/chuyển thư mục truyện)."""
        with self._guard:
            index = self._items.pop(slug, None)
        if index is not None:
            try:
                index.close()
            except Exception:  # noqa: BLE001
                pass

    def close_all(self) -> None:
        with self._guard:
            items = list(self._items.values())
            self._items.clear()
        for index in items:
            try:
                index.close()
            except Exception:  # noqa: BLE001
                pass


@dataclass
class ServerState:
    library: Library
    token: str
    home: Path
    client_factory: Callable[[Config, str], object] | None = None
    ollama_probe: Callable[[str], str] | None = None
    locks: LockManager = field(default_factory=LockManager)
    search_cache: SearchCache = field(default_factory=SearchCache)


def error_body(code: str, message: str, detail=None) -> dict:
    """Dạng lỗi JSON chuẩn: {"error": {"code", "message", "detail"}}."""
    return {"error": {"code": code, "message": message, "detail": detail}}


def http_error(exc: HarnessError) -> tuple[int, dict]:
    """Dịch HarnessError → (HTTP status, error body); không bao giờ nhét key vào message."""
    if isinstance(exc, NotFoundError):
        status, code, message = 404, "khong_tim_thay", "Không tìm thấy tài nguyên."
    elif isinstance(exc, ConflictError):
        status, code, message = 409, "xung_dot", "Dữ liệu bị xung đột."
    elif isinstance(exc, ValidationError):
        status, code, message = 422, "du_lieu_khong_hop_le", "Dữ liệu không hợp lệ."
    elif isinstance(exc, ProviderError):
        status, code, message = 502, "provider_loi", "Nhà cung cấp model gặp lỗi."
    else:
        status, code, message = 400, "loi_harness", "Lỗi xử lý của harness."
    detail = str(exc) or message
    return status, error_body(code, message, detail)
