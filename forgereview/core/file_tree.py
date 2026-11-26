"""Render scanned files as a terminal-style tree."""

from html import escape


def render_file_tree(
    files: list[str], file_findings: dict[str, dict[str, int]], *, incomplete: bool = False
) -> str:
    root: dict = {}
    for path in sorted(set(files)):
        parts = path.split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = file_findings.get(path, {})

    severity_order = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")

    def is_directory(value: dict) -> bool:
        return any(isinstance(child, dict) for child in value.values())

    def build(node: dict, prefix: str) -> tuple[str, dict[str, int]]:
        totals: dict[str, int] = {}
        rows: list[str] = []
        entries = sorted(
            node.items(), key=lambda item: (not is_directory(item[1]), item[0].lower())
        )
        for index, (name, value) in enumerate(entries):
            directory = is_directory(value)
            last = index == len(entries) - 1
            child_html, counts = (
                build(value, prefix + ("    " if last else "│   ")) if directory else ("", value)
            )
            for severity, count in counts.items():
                totals[severity] = totals.get(severity, 0) + count
            total = sum(counts.values())
            highest = next((s for s in severity_order if counts.get(s, 0)), None)
            empty_label = "No displayed findings" if incomplete else "No findings"
            status = (
                f'<span class="tree-badge {highest.lower()}">{total} · {highest.title()}</span>'
                if highest
                else f'<span class="tree-clean">{empty_label}</span>'
            )
            branch = escape(prefix + ("└── " if last else "├── "))
            label = escape(name) + ("/" if directory else "")
            kind = "tree-folder" if directory else "tree-filename"
            rows.append(
                f'<div class="tree-row"><span class="tree-branch">{branch}</span>'
                f'<span class="{kind}">{label}</span> {status}</div>{child_html}'
            )
        return "".join(rows), totals

    return build(root, "")[0]
