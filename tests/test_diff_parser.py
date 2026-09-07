"""Unit tests for GitHub unified diff parser and hunk coordinate mapper."""

from forgereview.git.diff_parser import (
    get_diff_position,
    is_line_commentable,
    parse_diff,
    parse_diff_detailed,
)


class TestDiffParser:
    """Tests covering various unified diff configurations."""

    def test_single_line_change(self) -> None:
        # Hunk begins at new line 10:
        # Line 10: context "    check_types(a, b)"
        # Line 11: modified "+    return a + b"
        # Line 12: context "    log_operation()"
        patch = (
            "diff --git a/app.py b/app.py\n"
            "index abc1234..def5678 100644\n"
            "--- a/app.py\n"
            "+++ b/app.py\n"
            "@@ -10,3 +10,3 @@ def add(a, b):\n"
            "     check_types(a, b)\n"
            "-    return a - b\n"
            "+    return a + b\n"
            "     log_operation()\n"
        )
        diff_map = parse_diff(patch)
        assert "app.py" in diff_map
        assert diff_map["app.py"] == {11}

        # Check commentability within hunk
        assert is_line_commentable("app.py", 10, patch) is True
        assert is_line_commentable("app.py", 11, patch) is True
        assert is_line_commentable("app.py", 12, patch) is True

        # Lines outside hunk
        assert is_line_commentable("app.py", 9, patch) is False
        assert is_line_commentable("app.py", 13, patch) is False
        assert is_line_commentable("app.py", 100, patch) is False

    def test_multi_hunk_diff(self) -> None:
        # Hunk 1 begins at line 5:
        # Line 5: context " import os"
        # Line 6: added "+import json"
        # Line 7: context " "
        # Hunk 2 begins at line 51:
        # Line 51: context "     def get_id(self):"
        # Line 52: added "+        if not self.id:"
        # Line 53: added "+            raise ValueError(\"ID missing\")"
        # Line 54: context "         return self.id"
        patch = (
            "diff --git a/models.py b/models.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/models.py\n"
            "+++ b/models.py\n"
            "@@ -5,2 +5,3 @@ import sys\n"
            " import os\n"
            "+import json\n"
            " \n"
            "@@ -50,2 +51,4 @@ class User:\n"
            "     def get_id(self):\n"
            "-        return self.id\n"
            "+        if not self.id:\n"
            "+            raise ValueError(\"ID missing\")\n"
            "         return self.id\n"
        )
        detailed = parse_diff_detailed(patch)
        assert "models.py" in detailed
        file_diff = detailed["models.py"]

        # Hunk 1 changed line 6; Hunk 2 changed lines 52, 53
        assert file_diff.changed_lines == {6, 52, 53}

        # Verify commentability across both hunks
        assert is_line_commentable("models.py", 5, detailed) is True   # Hunk 1 context
        assert is_line_commentable("models.py", 6, detailed) is True   # Hunk 1 added
        assert is_line_commentable("models.py", 7, detailed) is True   # Hunk 1 context
        assert is_line_commentable("models.py", 30, detailed) is False # Gap between hunks
        assert is_line_commentable("models.py", 51, detailed) is True  # Hunk 2 context
        assert is_line_commentable("models.py", 52, detailed) is True  # Hunk 2 added
        assert is_line_commentable("models.py", 53, detailed) is True  # Hunk 2 added
        assert is_line_commentable("models.py", 54, detailed) is True  # Hunk 2 context
        assert is_line_commentable("models.py", 55, detailed) is False # Beyond Hunk 2

        # Verify diff position mapping
        pos_6 = get_diff_position("models.py", 6, detailed)
        assert pos_6 is not None
        assert pos_6 > 0

    def test_deleted_lines_only(self) -> None:
        # Hunk begins at line 20:
        # Line 20: context "    line_one()"
        # Deleted lines removed
        # Line 21: context "    line_four()"
        patch = (
            "diff --git a/cleanup.py b/cleanup.py\n"
            "index 3333333..4444444 100644\n"
            "--- a/cleanup.py\n"
            "+++ b/cleanup.py\n"
            "@@ -20,4 +20,2 @@ def obsolete():\n"
            "     line_one()\n"
            "-    old_step_two()\n"
            "-    old_step_three()\n"
            "     line_four()\n"
        )
        diff_map = parse_diff(patch)
        assert "cleanup.py" in diff_map
        # No lines were added or modified in the new version
        assert diff_map["cleanup.py"] == set()

        detailed = parse_diff_detailed(patch)
        # Context lines 20 and 21 are commentable in new file
        assert is_line_commentable("cleanup.py", 20, detailed) is True
        assert is_line_commentable("cleanup.py", 21, detailed) is True
        assert is_line_commentable("cleanup.py", 22, detailed) is False

    def test_renamed_file_with_modifications(self) -> None:
        patch = (
            "diff --git a/services/old_auth.py b/services/new_auth.py\n"
            "similarity index 85%\n"
            "rename from services/old_auth.py\n"
            "rename to services/new_auth.py\n"
            "index 5555555..6666666 100644\n"
            "--- a/services/old_auth.py\n"
            "+++ b/services/new_auth.py\n"
            "@@ -1,4 +1,5 @@\n"
            " class AuthService:\n"
            "+    VERSION = \"2.0\"\n"
            "     def authenticate(self):\n"
            "         pass\n"
        )
        detailed = parse_diff_detailed(patch)
        assert "services/new_auth.py" in detailed
        diff = detailed["services/new_auth.py"]
        assert diff.is_renamed is True
        assert diff.old_path == "services/old_auth.py"
        assert diff.changed_lines == {2}
        assert is_line_commentable("services/new_auth.py", 2, detailed) is True

    def test_newly_created_file(self) -> None:
        patch = (
            "diff --git a/new_feature.py b/new_feature.py\n"
            "new file mode 100644\n"
            "index 0000000..7777777\n"
            "--- /dev/null\n"
            "+++ b/new_feature.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+def feature():\n"
            "+    print(\"new\")\n"
            "+    return True\n"
        )
        detailed = parse_diff_detailed(patch)
        assert "new_feature.py" in detailed
        diff = detailed["new_feature.py"]
        assert diff.is_new is True
        assert diff.changed_lines == {1, 2, 3}
        assert diff.hunk_lines == {1, 2, 3}

    def test_multiple_files_in_single_diff(self) -> None:
        patch = (
            "diff --git a/first.py b/first.py\n"
            "--- a/first.py\n"
            "+++ b/first.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-foo = 1\n"
            "+foo = 2\n"
            " \n"
            "diff --git a/second.py b/second.py\n"
            "--- a/second.py\n"
            "+++ b/second.py\n"
            "@@ -10,2 +10,3 @@\n"
            " bar = 1\n"
            "+baz = 2\n"
        )
        diff_map = parse_diff(patch)
        assert diff_map == {
            "first.py": {1},
            "second.py": {11},
        }

    def test_github_hunk_without_file_header(self) -> None:
        patch = (
            "@@ -1,3 +1,4 @@\n"
            " def sample():\n"
            "+    added_line()\n"
            "     return\n"
        )
        diff_map = parse_diff(patch, default_filename="my_file.py")
        assert "my_file.py" in diff_map
        assert diff_map["my_file.py"] == {2}

    def test_empty_or_whitespace_diff(self) -> None:
        assert parse_diff("") == {}
        assert parse_diff("   \n\t  ") == {}
        assert is_line_commentable("any.py", 1, "") is False
        assert get_diff_position("any.py", 1, "") is None
