from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
