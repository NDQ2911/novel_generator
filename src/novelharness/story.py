from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_OFFICIAL_RE = re.compile(r"^ch-(\d{3,})\.md$")
_DRAFT_RE = re.compile(r"^ch-(\d{3,})\.draft\.md$")


@dataclass(frozen=True)
class Story:
    root: Path

    @property
    def index_md(self) -> Path:
        return self.root / "index.md"

    def beats(self, n: int) -> Path:
        return self.root / "outline" / "chapters" / f"ch-{n:03d}.beats.md"

    def chapter(self, n: int) -> Path:
        return self.root / "chapters" / f"ch-{n:03d}.md"

    def draft(self, n: int) -> Path:
        return self.root / "chapters" / f"ch-{n:03d}.draft.md"

    def report(self, n: int) -> Path:
        return self.root / "chapters" / f"ch-{n:03d}.report.md"

    def resolve(self, rel: str) -> Path:
        return self.root / rel

    def rel(self, path: Path) -> str:
        return Path(os.path.relpath(Path(path).resolve(), self.root.resolve())).as_posix()

    def _latest_chapter(self, pattern: re.Pattern[str]) -> int:
        chapters_dir = self.root / "chapters"
        if not chapters_dir.is_dir():
            return 0
        latest = 0
        for path in chapters_dir.iterdir():
            if not path.is_file():
                continue
            match = pattern.match(path.name)
            if match:
                latest = max(latest, int(match.group(1)))
        return latest

    def latest_official_chapter(self) -> int:
        """Số chương chính thức lớn nhất trong chapters/ (0 nếu chưa có)."""
        return self._latest_chapter(_OFFICIAL_RE)

    def latest_draft_chapter(self) -> int:
        """Số nháp chương lớn nhất trong chapters/ (0 nếu chưa có)."""
        return self._latest_chapter(_DRAFT_RE)
