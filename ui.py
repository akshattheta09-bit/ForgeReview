"""ForgeReview's interactive pull request dashboard."""

from __future__ import annotations

import asyncio
import base64
import importlib
import json
import logging
import re
import textwrap
from hashlib import blake2s
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import httpx
import streamlit as st

from forgereview.core import file_tree
from forgereview.core.risk import risk_assessment
from forgereview.git.diff_parser import parse_diff_detailed
from forgereview.worker.dashboard import run_dashboard_review
from forgereview.worker.github_review import (
    ReviewInputError,
    get_github_head,
    is_rate_limited,
    rate_limit_message,
    review_github_pr,
)
from forgereview.worker.pipeline import run_review_pipeline
from forgereview.worker.repository import review_public_repository
from forgereview.worker.sources import stage_source

logger = logging.getLogger(__name__)

st.set_page_config(page_title="ForgeReview", page_icon=":material/shield:", layout="wide")

st.html(Path(__file__).with_name("dashboard.css"))


def artwork(name: str) -> str:
    data = Path(__file__).with_name(f"{name}.svg").read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    return f'<img alt="" src="data:image/svg+xml;base64,{encoded}">'


with st.container(horizontal=True, vertical_alignment="center", key="nav"):
    st.html(f"""<div class="brand">{artwork("brand")}ForgeReview</div>""")
    with st.popover("Review guide", icon=":material/help_outline:"):
        st.markdown("""**Choose a source**

- **Repository** scans Python files on the public default branch.
- **Pull request** reviews changed Python lines. Open Options for a token or automatic commit checks.
- **Manual diff** needs a unified diff, its file path and the updated Python source.

**Explore the report**

Select a finding for code and suggested fixes when available. Open Scanned files for the map or Export to download the report.

Try example runs a local sample without GitHub.""")

st.html(f"""<section class="hero">
<div><h1>New review</h1><div class="intro">Check Python code for security risks and quality issues.</div></div>
{artwork("layers")}</section>""")


SAMPLE_DIFF = textwrap.dedent("""\
    diff --git a/app/db.py b/app/db.py
    index 0000000..1111111 100644
    --- a/app/db.py
    +++ b/app/db.py
    @@ -1,5 +1,20 @@
    +import os
    +
     def get_user(user_id):
    -    pass
    +    query = f"SELECT * FROM users WHERE id = {user_id}"
    +    return db.execute(query)
    +
    +def create_table(name):
    +    sql = f"CREATE TABLE {name} (id INT PRIMARY KEY)"
    +    db.execute(sql)
    +
    +def process():
    +    try:
    +        risky_operation()
    +    except:
    +        pass
    +
    +def debug_info(user):
    +    print(f"Processing user: {user}")
    +    return user
""")

SAMPLE_CODE = textwrap.dedent("""\
import os

def get_user(user_id):
    query = f"SELECT * FROM users WHERE id = {user_id}"
    return db.execute(query)

def create_table(name):
    sql = f"CREATE TABLE {name} (id INT PRIMARY KEY)"
    db.execute(sql)

def process():
    try:
        risky_operation()
    except:
        pass

def debug_info(user):
    print(f"Processing user: {user}")
    return user
""")


def parse_github_pr_url(url: str) -> tuple[str, int] | None:
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)/?(?:[?#][^\s]*)?",
        url.strip(),
    )
    return (match[1], int(match[2])) if match else None


def source_changed() -> None:
    """Never associate a previous report or error with newly entered code."""
    for key in ("illustrate", "review", "review_error", "refresh_review", "last_watch_check"):
        st.session_state.pop(key, None)


def load_sample() -> None:
    source_changed()
    st.session_state["patch"] = SAMPLE_DIFF
    st.session_state["filename"] = "app/db.py"
    st.session_state["source"] = SAMPLE_CODE


def select_sample() -> None:
    st.session_state["input_mode"] = "Manual diff"
    load_sample()
    st.session_state["run_sample"] = True


def clear_finding_filters() -> None:
    for key in ("severity_filter", "file_filter", "finding_search"):
        st.session_state.pop(key, None)


def review_manual(patch: str, filename: str, source: str, limit: int, progress):
    diffs = parse_diff_detailed(patch)
    python_files = {
        path
        for path, diff in diffs.items()
        if path.endswith(".py") and diff.changed_lines and not diff.is_deleted
    }
    if not python_files:
        raise ReviewInputError("Paste a unified diff with added or modified Python lines.")
    if python_files != {filename}:
        raise ReviewInputError(
            "Match the source file path to the diff. For multiple Python files, use a GitHub PR URL."
        )
    with TemporaryDirectory(prefix="forgereview-manual-") as workspace:
        stage_source(Path(workspace), filename, source)
        return asyncio.run(
            run_review_pipeline(
                workspace,
                patch,
                max_comments=limit,
                progress=progress,
            )
        )


with st.container(border=True, key="review_source_panel"):
    labels = {
        "Public repository": ":material/book_2: Repository",
        "GitHub pull request": ":material/merge: Pull request",
        "Manual diff": ":material/code: Manual diff",
    }
    mode = st.segmented_control(
        "Review source",
        list(labels),
        default=None if "input_mode" in st.session_state else "Public repository",
        required=True,
        format_func=labels.get,
        key="input_mode",
        on_change=source_changed,
        width="stretch",
        label_visibility="collapsed",
    )
    token = ""
    watch = False
    target = None
    if mode == "GitHub pull request":
        url = st.text_input(
            "Pull request URL",
            on_change=source_changed,
            icon=":material/link:",
            placeholder="https://github.com/owner/repo/pull/123",
        )
        target = parse_github_pr_url(url)
    elif mode == "Public repository":
        repo_url = st.text_input(
            "Repository URL",
            on_change=source_changed,
            icon=":material/link:",
            placeholder="https://github.com/pallets/click",
            help="Scans Python files on the default branch. No token required.",
        )
    else:
        show_editor = not st.session_state.get("run_sample") and "review" not in st.session_state
        with st.expander("Diff and source", expanded=show_editor):
            left, right = st.columns(2)
            patch = left.text_area(
                "Unified diff", key="patch", on_change=source_changed, height=270
            )
            filename = right.text_input(
                "Source file path",
                key="filename",
                on_change=source_changed,
                placeholder="src/example.py",
            )
            source = right.text_area(
                "Source after the change", key="source", on_change=source_changed, height=195
            )

    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="actions"):
        run = st.button("Run review", type="primary", icon=":material/play_arrow:")
        if mode != "Manual diff":
            st.button("Try example", on_click=select_sample, icon=":material/science:")
        else:
            st.button("Load example", on_click=load_sample, icon=":material/science:")
        options = st.popover("Options", icon=":material/tune:")
    with options:
        limit = st.slider("Maximum findings to display", 5, 50, 25, step=5)
        if mode == "GitHub pull request":
            token = st.text_input("GitHub token", type="password", help="Optional for public PRs.")
            watch = st.toggle(
                "Watch for new commits",
                help="Checks every 90 seconds without a token, or 30 seconds with one.",
            )

refresh = st.session_state.pop("refresh_review", None)
run_sample = st.session_state.pop("run_sample", False)
run = run or run_sample or (watch and target is not None and refresh == target)

if run:
    st.session_state.pop("illustrate", None)
    st.session_state.pop("review", None)
    st.session_state.pop("review_error", None)
    terminal = st.empty()
    progress_lines: list[str] = []

    def render_terminal(state: str) -> None:
        lines = progress_lines[-4:] or ["Starting review"]
        rendered = "".join(
            f'<div class="scan-line{" current" if index == len(lines) - 1 else ""}">'
            f'<span class="scan-prompt">›</span>{escape(line)}</div>'
            for index, line in enumerate(lines)
        )
        cursor = (
            '<span class="scan-cursor" aria-hidden="true"></span>' if state == "RUNNING" else ""
        )
        terminal.markdown(
            f'<div class="scan-terminal" role="status" aria-live="polite">'
            f'<div class="scan-top"><span>FORGEREVIEW / SCAN</span><span>{state}</span></div>'
            f'<div class="scan-body">{rendered}{cursor}</div></div>',
            unsafe_allow_html=True,
        )

    def progress(message: str) -> None:
        progress_lines.append(message)
        render_terminal("RUNNING")

    render_terminal("RUNNING")
    with st.container():
        start = perf_counter()
        try:
            if mode == "GitHub pull request":
                if not target:
                    raise ReviewInputError("Enter a GitHub pull request URL.")
                repo, number = target
                result = run_dashboard_review(
                    lambda report: asyncio.run(
                        review_github_pr(
                            repo,
                            number,
                            token=token.strip() or None,
                            max_comments=limit,
                            progress=report,
                        )
                    ),
                    progress,
                )
                title = f"{repo} · PR #{number}"
            elif mode == "Public repository":
                match = re.fullmatch(
                    r"https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)/?",
                    repo_url.strip(),
                )
                if not match:
                    raise ReviewInputError(
                        "Enter a GitHub repository URL, such as https://github.com/pallets/click."
                    )
                repo = match[1].removesuffix(".git")
                result = run_dashboard_review(
                    lambda report: asyncio.run(review_public_repository(repo, limit, report)),
                    progress,
                )
                title = f"{repo} · Default branch"
            else:
                result = run_dashboard_review(
                    lambda report: review_manual(patch, filename.strip(), source, limit, report),
                    progress,
                )
                title = filename.strip()
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            hints = {
                401: "Check the GitHub token.",
                403: "Check token access and GitHub API rate limits.",
                404: "Check the URL and use a token with access if the repository is private.",
                429: "GitHub's rate limit was reached. Try again later.",
            }
            if is_rate_limited(error.response):
                reason = rate_limit_message(error.response)
            elif mode == "Public repository" and code == 404:
                reason = "GitHub couldn’t find a public archive. Check that the URL is correct and the repository is public and has a default branch."
            else:
                reason = f"GitHub returned HTTP {code}. {hints.get(code, 'Try again later.')}"
            st.session_state["review_error"] = reason
            render_terminal("FAILED")
        except (TimeoutError, httpx.TimeoutException):
            st.session_state["review_error"] = (
                "The review timed out. Try again or use a smaller repository or PR."
            )
            render_terminal("TIMED OUT")
        except httpx.RequestError:
            st.session_state["review_error"] = (
                "Couldn’t connect to GitHub. Check your connection and try again."
            )
            render_terminal("FAILED")
        except (ValueError, RuntimeError) as error:
            st.session_state["review_error"] = str(error)
            render_terminal("FAILED")
        except Exception:
            logger.exception("Dashboard review failed")
            st.session_state["review_error"] = (
                "An unexpected error interrupted the review. See the server log for details."
            )
            render_terminal("FAILED")
        else:
            st.session_state["review"] = result, title, perf_counter() - start, target
            st.session_state["review_number"] = st.session_state.get("review_number", 0) + 1
            clear_finding_filters()
            progress_lines.append("Review complete")
            terminal.empty()

if "review" not in st.session_state:
    if error_message := st.session_state.get("review_error"):
        st.error(error_message)
    elif not run:
        with st.container(key="features"):
            for column, icon, title, description in zip(
                st.columns(3, gap="medium"),
                ("shield", "troubleshoot", "ios_share"),
                ("Security checks", "Code quality", "Shareable reports"),
                (
                    "Spot risky patterns in Python code.",
                    "Find lint errors and inspect fixes.",
                    "Download a Markdown summary.",
                ),
                strict=True,
            ):
                with column:
                    st.markdown(f":blue[:material/{icon}:] **{title}**")
                    st.caption(description)

    st.stop()

result, title, elapsed, reviewed_target = st.session_state["review"]
findings = result.findings
summary = result.summary
sha = result.review_payload["commit_id"]

file_count = len(result.scanned_files)
details = f"{file_count} Python file{'s' if file_count != 1 else ''} scanned · {elapsed:.1f}s"
if sha != "HEAD":
    details += f" · Commit {sha[:8]}"
st.html(f"""<div class="report">
    <div class="eyebrow">Review results</div>
    <h2>{escape(title)}</h2><div class="subtle">{escape(details)}</div></div>""")


watch_interval = 30 if token.strip() else 90


@st.fragment(run_every=watch_interval)
def watch_head(repo: str, number: int, current_sha: str, access_token: str | None) -> None:
    now = perf_counter()
    last_target, checked = st.session_state.get("last_watch_check", (None, 0.0))
    key = (repo, number, current_sha)
    if key == last_target and now - checked < watch_interval - 5:
        st.caption("Watching for new commits")
        return
    st.session_state["last_watch_check"] = key, now
    try:
        latest = get_github_head(repo, number, access_token)
    except (httpx.HTTPError, KeyError, ValueError):
        st.warning("Couldn’t check for new commits. Watch mode will retry.")
        return
    if latest != current_sha:
        st.session_state["refresh_review"] = (repo, number)
        st.rerun()
    st.caption("Watching for new commits")


if watch and target == reviewed_target and reviewed_target is not None:
    watch_head(*reviewed_target, sha, token or None)
elif watch:
    st.caption("Run a review on this pull request to start watching.")

if result.scanned_files:
    status_name = summary.status.value
    highest_count = max(summary.counts_by_severity.values(), default=0)
    bars = "".join(
        f'<div class="risk-row"><span>{severity.value.title()}</span>'
        f'<div class="risk-bar"><span class="{severity.value.lower()}" '
        f'style="width:{count / highest_count * 100 if highest_count else 0:.2f}%"></span></div>'
        f"<strong>{count}</strong></div>"
        for severity, count in summary.counts_by_severity.items()
    )
    risk_score, risk_level = risk_assessment(summary.counts_by_severity)
    illustrate = st.toggle(
        "Illustrate critical risk",
        key="illustrate",
        help="Preview a hypothetical score of 95. Findings and exported reports stay unchanged.",
    )
    shown = 95 if illustrate else risk_score
    level = "Critical" if illustrate else risk_level
    label = "Illustration" if illustrate else "Risk score"
    context = (
        f"Actual score · {risk_score}/100 · {risk_level}" if illustrate else "Highest severity"
    )
    tone = level.lower() if shown else "clear"
    st.html(f"""
    <section class="overview">
        <div class="score {tone}">
            <div class="dial" style="--value:{shown * 0.75}%">
                <div><b>{shown}</b><small>/ 100</small></div>
            </div>
            <div class="readout"><span>{label}</span><strong>{level}</strong>
            <small>{context}</small></div>
        </div>
        <div class="verdict">
            <span class="forge-chip {status_name.lower()}">{status_name.replace("_", " ").title()}</span>
            <div class="total">{summary.total_findings:,}</div>
            <div class="subtle">Total findings</div>
        </div>
        <div class="risk-chart">{bars}</div>
    </section>""")
    with st.expander("How is the risk score calculated?"):
        st.caption(
            "The score represents the highest severity detected: critical 90, high 70, "
            "medium 45, low 20, informational 5, and no findings 0. Finding counts do not "
            "increase it. It uses all findings, including those beyond the display limit. "
            "This is a severity indicator, not a probability of exploitation."
        )

queue, coverage, export = st.tabs(
    [
        ":material/manage_search: Findings",
        ":material/account_tree: Scanned files",
        ":material/ios_share: Export",
    ]
)

with queue:
    if not findings:
        if result.scanned_files:
            st.success("No findings in the Python lines reviewed.", icon=":material/check_circle:")
        else:
            st.info(
                "No Python lines were available to review. No checks ran.", icon=":material/info:"
            )
    else:
        if len(findings) < summary.total_findings:
            st.caption(
                f"Search and filters cover the top {len(findings)} of {summary.total_findings} findings. "
                "The overview and scan map include all findings."
            )
        c1, c2, c3 = st.columns([2, 1, 1.5])
        query = (
            c1.text_input(
                "Search findings",
                placeholder="Rule, path or message",
                icon=":material/search:",
                key="finding_search",
            )
            .strip()
            .casefold()
        )
        severities = c2.multiselect(
            "Severity",
            list(dict.fromkeys(f.severity.value for f in findings)),
            key="severity_filter",
        )
        file = c3.selectbox(
            "File",
            ["All files", *sorted({f.file_path for f in findings})],
            key="file_filter",
        )
        if query or severities or file != "All files":
            st.button("Clear filters", type="tertiary", on_click=clear_finding_filters)
        visible = [
            (index, f)
            for index, f in enumerate(findings)
            if (not severities or f.severity.value in severities)
            and (file == "All files" or f.file_path == file)
            and query in f"{f.rule_id} {f.file_path} {f.raw_message}".casefold()
        ]
        if not visible:
            st.info(
                "No displayed findings match. Clear filters to see the full list.",
                icon=":material/search_off:",
            )
        else:
            st.caption(f"{len(visible)} of {len(findings)} findings · Select a row for details")
            table, detail = st.columns([3, 2], gap="medium")
            rows = {
                "Severity": [f.severity.value.title() for _, f in visible],
                "Rule": [f.rule_id for _, f in visible],
                "Location": [f"{f.file_path}:{f.line_number}" for _, f in visible],
            }
            # Streamlit retains row selection across reruns. Give each filtered set its own selection.
            scope = blake2s(
                repr([index for index, _ in visible]).encode(), digest_size=8
            ).hexdigest()
            selected = table.dataframe(
                rows,
                hide_index=True,
                height=min(375, 39 + 35 * len(visible)),
                on_select="rerun",
                selection_mode="single-row",
                key=f"findings_{st.session_state.get('review_number', 0)}_{scope}",
            ).selection.rows
            _, finding = visible[selected[0] if selected else 0]
            with detail.container(border=True, key="finding_detail"):
                st.markdown(
                    f'<span class="forge-chip {finding.severity.value.lower()}">'
                    f"{finding.severity.value.title()}</span>",
                    unsafe_allow_html=True,
                )
                st.html(
                    f'<div class="rule">{escape(finding.rule_id)}</div>'
                    f'<div class="location">{escape(finding.file_path)}:{finding.line_number}</div>'
                )
                st.caption(f"{finding.tool} · {finding.confidence:.0%} confidence")
                st.html(f'<div class="explanation">{escape(finding.raw_message)}</div>')
                if finding.code_snippet:
                    st.code(finding.code_snippet, language="python")
                if finding.suggested_fix:
                    st.markdown("**Suggested fix**")
                    st.code(finding.suggested_fix, language="python")

with coverage:
    if result.scanned_files:
        file_counts = getattr(result, "file_findings", None)
        if file_counts is None:
            file_counts = {}
            for finding in findings:
                counts = file_counts.setdefault(finding.file_path, {})
                severity = finding.severity.value
                counts[severity] = counts.get(severity, 0) + 1
        st.markdown("### Scan map")
        st.caption(
            "Scanned Python files · Counts and colors show findings and the highest severity in each path."
        )
        incomplete = (
            sum(sum(counts.values()) for counts in file_counts.values()) != summary.total_findings
        )
        if incomplete:
            st.warning(
                "This earlier scan contains only displayed findings. Run the review again for the complete map."
            )
        tree_html = importlib.reload(file_tree).render_file_tree(result.scanned_files, file_counts)
        if incomplete:
            tree_html = tree_html.replace(
                '<span class="tree-clean">No findings</span>',
                '<span class="tree-clean">No displayed findings</span>',
            )
        st.markdown(
            '<div class="tree-shell"><div class="tree-header">Repository / scanned files</div>'
            f'<div class="tree-body">{tree_html}</div></div>',
            unsafe_allow_html=True,
        )

    if result.scanned_files:
        st.dataframe({"Path": result.scanned_files}, hide_index=True)
    else:
        st.write("No Python files scanned.")

with export:
    st.markdown("#### Review report")
    left, right = st.columns(2)
    left.download_button(
        "Download Markdown",
        result.summary_markdown,
        "forgereview.md",
        "text/markdown",
        on_click="ignore",
    )
    if "event" in result.review_payload:
        payload = json.dumps(result.review_payload, indent=2)
        right.download_button(
            "Download GitHub payload",
            payload,
            "forgereview.json",
            "application/json",
            on_click="ignore",
        )
        with st.expander("Preview payload"):
            st.code(payload, language="json")

    st.markdown(result.summary_markdown)
