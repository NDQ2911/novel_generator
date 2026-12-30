"""Ghi file an toàn và giao dịch nhiều file (snapshot/rollback)."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from .errors import NotFoundError
from .frontmatter import write_text_atomic
from .runs import backup_file


def snapshot_files(paths: list[Path]) -> dict[Path, bytes | None]:
    """Chụp nội dung các file; giá trị None nếu file chưa tồn tại."""
    snapshot: dict[Path, bytes | None] = {}
    for raw in paths:
        path = Path(raw)
        if path in snapshot:
            continue
        snapshot[path] = path.read_bytes() if path.exists() else None
    return snapshot


def restore_files(snapshot: dict[Path, bytes | None]) -> None:
    """Khôi phục snapshot: ghi lại file cũ, xoá file mới được tạo."""
    for path, data in snapshot.items():
        if data is None:
            if path.exists():
                path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def write_file_safe(cache_dir: Path, path: Path, text: str) -> None:
    """Backup file cũ (nếu có) vào history, tạo thư mục cha rồi ghi nguyên tử."""
    path = Path(path)
    if path.exists():
        backup_file(Path(cache_dir), path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, text)


def move_to_trash(cache_dir: Path, src: Path) -> Path:
    """Chuyển file/thư mục vào <cache_dir>/trash/<stamp>-<name> (tên unique)."""
    src = Path(src)
    if not src.exists():
        raise NotFoundError(f"Không tìm thấy: {src}")
    trash = Path(cache_dir) / "trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = trash / f"{stamp}-{src.name}"
    i = 2
    while target.exists():
        target = trash / f"{stamp}-{i}-{src.name}"
        i += 1
    shutil.move(str(src), str(target))
    return target
