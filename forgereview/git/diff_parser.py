"""Unified diff parser for GitHub Pull Requests and line-to-hunk coordinate mapper."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Regex for unified diff hunk header: @@ -old_start[,old_len] +new_start[,new_len] @@
_HUNK_HEADER_PATTERN = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@"
)


@dataclass
class FileDiff:
    """Detailed diff information for a single file in a pull request."""

    file_path: str
    old_path: str | None = None
    is_new: bool = False
    is_deleted: bool = False
    is_renamed: bool = False
    changed_lines: set[int] = field(default_factory=set)
    added_text: dict[int, str] = field(default_factory=dict)
    hunk_lines: set[int] = field(default_factory=set)
    line_to_position: dict[int, int] = field(default_factory=dict)


def parse_diff_detailed(patch_text: str, default_filename: str = "snippet.py") -> dict[str, FileDiff]:
    """Parse unified diff text into a mapping of file_path -> FileDiff.

    Tracks:
    - newly added or modified lines (changed_lines)
    - all valid new-file lines within diff hunks (hunk_lines)
    - GitHub diff hunk positions (line_to_position)
    - rename / delete / create statuses
    """
    if not patch_text or not patch_text.strip():
        return {}

    lines = patch_text.splitlines()
    files: dict[str, FileDiff] = {}

    current_file_path: str | None = None
    current_old_path: str | None = None
    is_new = False
    is_deleted = False
    is_renamed = False

    current_new_line = 0
    current_diff_position = 0
    in_hunk = False

    def get_or_create_file(path: str) -> FileDiff:
        if path not in files:
            files[path] = FileDiff(
                file_path=path,
                old_path=current_old_path,
                is_new=is_new,
                is_deleted=is_deleted,
                is_renamed=is_renamed,
            )
        return files[path]

    for line in lines:
        # Check for git diff file headers
        if line.startswith("diff --git "):
            parts = line.split()
            # diff --git a/path/to/old b/path/to/new
            if len(parts) >= 4:
                raw_old = parts[2]
                raw_new = parts[3]
                current_old_path = raw_old[2:] if raw_old.startswith("a/") else raw_old
                current_file_path = raw_new[2:] if raw_new.startswith("b/") else raw_new
            in_hunk = False
            current_diff_position = 0
            is_new = False
            is_deleted = False
            is_renamed = False
            continue

        if line.startswith("rename from "):
            current_old_path = line[len("rename from ") :].strip()
            is_renamed = True
            continue

        if line.startswith("rename to "):
            current_file_path = line[len("rename to ") :].strip()
            is_renamed = True
            continue

        if line.startswith("new file mode "):
            is_new = True
            continue

        if line.startswith("deleted file mode "):
            is_deleted = True
            continue

        if not in_hunk and line.startswith("--- "):
            raw_path = line[4:].strip()
            if raw_path == "/dev/null":
                is_new = True
            elif raw_path.startswith("a/"):
                current_old_path = raw_path[2:]
            else:
                current_old_path = raw_path
            continue

        if not in_hunk and line.startswith("+++ "):
            raw_path = line[4:].strip()
            if raw_path == "/dev/null":
                is_deleted = True
                # Use the old path if file is deleted
                current_file_path = current_old_path or "deleted_file"
            elif raw_path.startswith("b/"):
                current_file_path = raw_path[2:]
            else:
                current_file_path = raw_path
            continue

        # Check for Hunk header
        hunk_match = _HUNK_HEADER_PATTERN.match(line)
        if hunk_match:
            in_hunk = True
            if not current_file_path:
                current_file_path = default_filename

            file_diff = get_or_create_file(current_file_path)
            file_diff.is_new = is_new
            file_diff.is_deleted = is_deleted
            file_diff.is_renamed = is_renamed

            current_new_line = int(hunk_match.group(3))
            current_diff_position += 1
            continue

        if in_hunk and current_file_path:
            file_diff = get_or_create_file(current_file_path)
            current_diff_position += 1

            if line.startswith("+"):
                # Newly added or modified line in new version
                file_diff.changed_lines.add(current_new_line)
                file_diff.added_text[current_new_line] = line[1:]
                file_diff.hunk_lines.add(current_new_line)
                file_diff.line_to_position[current_new_line] = current_diff_position
                current_new_line += 1
            elif line.startswith("-"):
                # Deleted line from old version (does not increment new file line)
                pass
            elif line.startswith(" "):
                # Unmodified context line within the hunk
                file_diff.hunk_lines.add(current_new_line)
                file_diff.line_to_position[current_new_line] = current_diff_position
                current_new_line += 1
            elif line.startswith("\\"):
                # Metadata line like "\ No newline at end of file"
                pass

    # Ensure any file identified is present in output even if it had no hunks (e.g. 100% rename)
    if current_file_path and current_file_path not in files:
        get_or_create_file(current_file_path)

    return files


def parse_diff(patch_text: str, default_filename: str = "snippet.py") -> dict[str, set[int]]:
    """Parse patch text and return a dictionary of { file_path: set(changed_lines) }."""
    detailed = parse_diff_detailed(patch_text, default_filename=default_filename)
    return {path: diff.changed_lines for path, diff in detailed.items()}


def is_line_commentable(
    file_path: str,
    line_number: int,
    diffs: dict[str, FileDiff] | str,
) -> bool:
    """Determine whether a line number corresponds to an actual hunk position in the diff.

    Commenting on a line outside a diff hunk triggers a GitHub API 422 Unprocessable Entity error.
    """
    parsed = parse_diff_detailed(diffs) if isinstance(diffs, str) else diffs
    file_diff = parsed.get(file_path)
    if not file_diff:
        return False

    return line_number in file_diff.hunk_lines


def get_diff_position(
    file_path: str,
    line_number: int,
    diffs: dict[str, FileDiff] | str,
) -> int | None:
    """Get the 1-indexed diff position for a given file and line number, if commentable."""
    parsed = parse_diff_detailed(diffs) if isinstance(diffs, str) else diffs
    file_diff = parsed.get(file_path)
    if not file_diff:
        return None

    return file_diff.line_to_position.get(line_number)
