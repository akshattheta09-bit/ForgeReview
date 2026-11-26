from forgereview.core.file_tree import render_file_tree


def test_file_tree_aggregates_counts_and_escapes_paths():
    tree = render_file_tree(
        ["src/app.py", "src/pkg/<unsafe>.py", "src/clean.py"],
        {
            "src/app.py": {"HIGH": 1, "LOW": 3},
            "src/pkg/<unsafe>.py": {"CRITICAL": 2},
        },
    )
    assert "6 · Critical" in tree
    assert "4 · High" in tree
    assert "2 · Critical" in tree
    assert "No findings" in tree
    assert "&lt;unsafe&gt;.py" in tree
    assert "<unsafe>" not in tree
