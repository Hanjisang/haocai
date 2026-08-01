from __future__ import annotations

from pathlib import Path


def available_path(path: Path) -> Path:
    """Return path unchanged, or a numbered sibling when it already exists."""
    if not path.exists():
        return path
    for number in range(2, 10_000):
        candidate = path.with_name(f"{path.stem}（{number}）{path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"无法为导出文件生成可用名称：{path.name}")
