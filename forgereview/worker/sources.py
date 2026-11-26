"""Stage review inputs without modifying a local checkout."""

from pathlib import Path, PurePosixPath


def source_path(root: Path, filename: str) -> Path:
    relative = PurePosixPath(filename)
    if (
        not relative.parts
        or relative.is_absolute()
        or ".." in relative.parts
        or "\\" in filename
        or "\x00" in filename
    ):
        raise ValueError("Source paths must be relative to the review workspace.")
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("Source path leaves the review workspace.")
    return target


def stage_source(root: Path, filename: str, content: str) -> None:
    target = source_path(root, filename)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
