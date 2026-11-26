"""ForgeReview's interactive pull request dashboard."""

from __future__ import annotations

import asyncio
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

import forgereview.core.file_tree as file_tree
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

st.markdown(
    """
<style>
.block-container { max-width: 1260px; padding-top: 3.75rem; }
.stAppDeployButton { display: none; }
.stApp { background: #f3f6fb; }
.forge-header {
  display: flex; align-items: center; justify-content: space-between;
  gap: 24px; padding: 28px 32px;
  background: linear-gradient(115deg, #12233d 0%, #1d3b66 72%, #254e75 100%);
  color: #edf4ff; border-radius: 14px;
  box-shadow: 0 12px 30px rgba(23, 47, 83, .14);
}
.forge-brand { display: flex; align-items: center; gap: 14px; }
.forge-icon { display: grid; place-items: center; width: 44px; height: 44px;
  border: 1px solid #7bb3f4; border-radius: 12px; color: #a9d0ff;
  background: rgba(127, 178, 255, .12); font: 700 18px ui-monospace, monospace; }
.forge-header h1 {
  font-size: 25px; line-height: 1.2; padding: 0; margin: 0;
  letter-spacing: -.025em; color: #fff;
}
.forge-header small { color: #c2d5ed; font-size: 13px; }
.forge-header .forge-caption { max-width: 280px; text-align: right; line-height: 1.5; }
.st-key-review_source_panel, .st-key-finding_detail {
  background: #fff; border-radius: 12px; box-shadow: 0 5px 18px rgba(28, 50, 80, .05);
}
.st-key-review_source_panel { border-top: 3px solid #5a8ed9; }
.st-key-finding_detail { border-left: 4px solid #5c91d9; }
[data-testid="stBaseButton-primary"] { border-radius: 8px; font-weight: 650; }
[data-testid="stTabs"] [role="tab"] { font-weight: 600; }
[data-testid="stTextArea"] textarea { font-family: ui-monospace, Menlo, monospace; }
[data-testid="stText"] { white-space: pre-wrap; overflow-wrap: anywhere; }
.forge-labels { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; }
.forge-chip {
  display: inline-flex; align-items: center; gap: 7px; width: fit-content;
  background: #e6eef8; color: #294d77; border-radius: 5px; padding: 4px 8px;
  font-size: 13px; font-weight: 600; line-height: 1.25;
}
.forge-chip b { font-variant-numeric: tabular-nums; }
.forge-chip.critical, .forge-chip.blocked { background: #fae7eb; color: #93253b; }
.forge-chip.high { background: #ffe9df; color: #98401e; }
.forge-chip.medium, .forge-chip.action_required { background: #fff1d5; color: #79520e; }
.forge-chip.low { background: #e0edff; color: #234e89; }
.forge-chip.info { background: #e9eafa; color: #514681; }
.forge-chip.passed { background: #dbf3e9; color: #1d654f; }
.forge-summary { background: #fff; border: 1px solid #dce5f0; border-radius: 12px;
  padding: 16px 18px; box-shadow: 0 5px 18px rgba(28, 50, 80, .05); }
.forge-summary-title { color: #53677f; font-size: 11px; font-weight: 700;
  letter-spacing: .08em; text-transform: uppercase; margin-bottom: 10px; }
.forge-track { display: flex; height: 6px; overflow: hidden; border-radius: 4px;
  background: #edf1f6; margin-top: 14px; }
.forge-track span { display: block; height: 100%; }
.forge-track .critical { background: #cb526a; }
.forge-track .high { background: #e78d55; }
.forge-track .medium { background: #e2b651; }
.forge-track .low { background: #6399e5; }
.forge-track .info { background: #9188c7; }
.risk-panel { display: grid; grid-template-columns: minmax(185px, 1fr) minmax(300px, 2.4fr);
  gap: 26px; margin: 12px 0 8px; padding: 22px 24px; background: #fff;
  border: 1px solid #dce5f0; border-radius: 12px; box-shadow: 0 5px 18px rgba(28,50,80,.05); }
.risk-heading { color: #53677f; font-size: 11px; font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; margin-bottom: 8px; }
.risk-number { font-size: 42px; line-height: 1.1; font-weight: 700; color: #1c3353; }
.risk-number small { font-size: 17px; font-weight: 500; color: #77869a; }
.risk-subtitle { color: #53677f; font-size: 13px; margin-top: 7px; line-height: 1.45; }
.risk-chart { display: grid; gap: 8px; }
.risk-row { display: grid; grid-template-columns: 65px minmax(70px, 1fr) 38px;
  align-items: center; gap: 10px; color: #40516a; font-size: 12px; }
.risk-row strong { text-align: right; color: #26364d; font-variant-numeric: tabular-nums; }
.risk-bar { height: 9px; background: #edf1f6; border-radius: 8px; overflow: hidden; }
.risk-bar span { display: block; height: 100%; border-radius: 8px; }
.risk-bar .critical { background: #c74b63; }
.risk-bar .high { background: #e07c42; }
.risk-bar .medium { background: #d7a536; }
.risk-bar .low { background: #568ddd; }
.risk-bar .info { background: #8b7ec0; }
.scan-terminal { background:#142338; color:#dbe8f8; border:1px solid #2b4360;
  border-radius:10px; overflow:hidden; font:13px/1.6 ui-monospace, Menlo, monospace; }
.scan-top { display:flex; justify-content:space-between; padding:9px 15px;
  background:#1e3049; color:#b8cde3; font-size:12px; }
.scan-body { padding:12px 16px; min-height:68px; overflow-wrap:anywhere; }
.scan-line { color:#b7cbe1; } .scan-line.current { color:#f2f7ff; }
.scan-prompt { color:#6ed0b1; padding-right:8px; }
.scan-cursor { display:inline-block; width:7px; height:14px; background:#72c4f1;
  vertical-align:middle; margin-left:5px; animation:cursor-blink 1.1s steps(2,start) infinite; }
@keyframes cursor-blink { to { opacity:0; } }
@media (prefers-reduced-motion: reduce) { .scan-cursor { animation:none; } }
.tree-shell { background:#142338; color:#dbe8f8; border:1px solid #2b4360;
  border-radius:10px; overflow:hidden; box-shadow:0 8px 24px rgba(28,50,80,.10); }
.tree-header { background:#1e3049; color:#b8cde3; padding:10px 16px;
  font:600 12px ui-monospace, Menlo, monospace; }
.tree-body { padding:14px 16px; max-height:440px; overflow:auto;
  font:13px/1.8 ui-monospace, Menlo, monospace; }
.tree-row { white-space:pre; min-width:max-content; }
.tree-branch { color:#748ba6; }
.tree-folder { color:#8bc2ff; font-weight:700; }
.tree-filename { color:#e6edf7; }
.tree-badge, .tree-clean { margin-left:10px; font:600 11px ui-monospace, Menlo, monospace; }
.tree-clean { color:#a7bacd; }
.tree-badge.critical { color:#ff9ba8; }
.tree-badge.high { color:#ffb985; }
.tree-badge.medium { color:#f8d27d; }
.tree-badge.low { color:#9bc8ff; }
.tree-badge.info { color:#cbbcff; }
@media (max-width: 550px) {
  .forge-header { padding: 12px 14px; gap: 8px; }
  .forge-header h1 { font-size: 19px; }
  .forge-header .forge-caption { display: none; }
  .risk-panel { grid-template-columns: 1fr; gap: 18px; padding: 18px; }
}
</style>
<header class="forge-header">
  <div class="forge-brand"><div class="forge-icon" aria-hidden="true">&lt;/&gt;</div>
    <div><h1>ForgeReview</h1><small>Python code review</small></div>
  </div>
  <small class="forge-caption">Review source, explore findings, and share your report.</small>
</header>
""",
    unsafe_allow_html=True,
)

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


def load_sample() -> None:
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
    st.markdown("### Start a review")
    source_column, input_column = st.columns([1, 3], vertical_alignment="bottom")
    mode = source_column.selectbox(
        "Review source",
        ["Public repository", "GitHub pull request", "Manual diff"],
        key="input_mode",
    )
    token = ""
    watch = False
    target = None
    if mode == "GitHub pull request":
        url = input_column.text_input(
            "Pull request URL", placeholder="https://github.com/owner/repo/pull/123"
        )
        target = parse_github_pr_url(url)
    elif mode == "Public repository":
        repo_url = input_column.text_input(
            "Repository URL",
            placeholder="https://github.com/pallets/click",
            help="Scans Python files on the default branch. No token required.",
        )
    else:
        input_column.button("Load example", on_click=load_sample)
        show_editor = not st.session_state.get("run_sample") and "review" not in st.session_state
        with st.expander("Diff and source", expanded=show_editor):
            left, right = st.columns(2)
            patch = left.text_area("Unified diff", key="patch", height=270)
            filename = right.text_input(
                "Source file path", key="filename", placeholder="src/example.py"
            )
            source = right.text_area("Source after the change", key="source", height=195)

    actions, sample, _ = st.columns([1, 1.65, 5])
    run = actions.button("Run review", type="primary")
    if mode != "Manual diff":
        sample.button("Run offline example", on_click=select_sample, type="tertiary")
    with st.expander("Review options"):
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
                    r"https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)/?", repo_url.strip()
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
            render_terminal("COMPLETE")

if "review" not in st.session_state:
    if error_message := st.session_state.get("review_error"):
        st.error(error_message)
    elif not run:
        st.caption("Enter a source to start a review.")
    st.stop()

result, title, elapsed, reviewed_target = st.session_state["review"]
findings = result.findings
summary = result.summary
sha = result.review_payload["commit_id"]
st.subheader(title)
file_count = len(result.scanned_files)
details = f"{file_count} Python file{'s' if file_count != 1 else ''} scanned · {elapsed:.1f}s"
if sha != "HEAD":
    details += f" · Commit {sha[:8]}"
st.caption(details)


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
    counts = "".join(
        f'<span class="forge-chip {severity.value.lower()}">{severity.value.title()} <b>{count}</b></span>'
        for severity, count in summary.counts_by_severity.items()
        if count
    )
    status_name = summary.status.value
    segments = "".join(
        f'<span class="{severity.value.lower()}" style="width:{count / summary.total_findings * 100:.2f}%"></span>'
        for severity, count in summary.counts_by_severity.items()
        if count and summary.total_findings
    )
    st.markdown(
        f'<div class="forge-summary"><div class="forge-summary-title">Review summary</div>'
        f'<div class="forge-labels"><strong class="forge-chip {status_name.lower()}">'
        f"{status_name.replace('_', ' ').title()}</strong>"
        f'<span class="forge-chip">Total <b>{summary.total_findings}</b></span>{counts}</div>'
        f'<div class="forge-track" aria-hidden="true">{segments}</div></div>',
        unsafe_allow_html=True,
    )
    highest_count = max(summary.counts_by_severity.values(), default=0)
    bars = "".join(
        f'<div class="risk-row"><span>{severity.value.title()}</span>'
        f'<div class="risk-bar"><span class="{severity.value.lower()}" '
        f'style="width:{count / highest_count * 100 if highest_count else 0:.2f}%"></span></div>'
        f"<strong>{count}</strong></div>"
        for severity, count in summary.counts_by_severity.items()
    )
    risk_score, risk_level = risk_assessment(summary.counts_by_severity)
    st.markdown(
        f'<div class="risk-panel"><div><div class="risk-heading">Risk score</div>'
        f'<div class="risk-number">{risk_score}<small> / 100</small></div>'
        f'<div class="risk-subtitle">Highest detected severity: <strong>{risk_level}</strong><br>'
        f"The score follows the most severe finding.</div></div>"
        f'<div><div class="risk-heading">Findings by severity</div>'
        f'<div class="risk-chart">{bars}</div></div></div>',
        unsafe_allow_html=True,
    )
    with st.expander("How is the risk score calculated?"):
        st.caption(
            "The score represents the highest severity detected: critical 90, high 70, "
            "medium 45, low 20, informational 5, and no findings 0. Finding counts do not "
            "increase it. It uses all findings, including those beyond the display limit. "
            "This is a severity indicator, not a probability of exploitation."
        )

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

queue, coverage, export = st.tabs(["Findings", "Scanned files", "Export"])

with queue:
    if not findings:
        st.write(
            "No findings." if result.scanned_files else "No Python lines were available to review."
        )
    else:
        c1, c2, c3 = st.columns([2, 1, 1.5])
        query = c1.text_input("Search findings", key="finding_search").strip().casefold()
        severities = c2.multiselect(
            "Severity",
            list(dict.fromkeys(f.severity.value for f in findings)),
            key="severity_filter",
        )
        file = c3.selectbox(
            "File", ["All files", *sorted({f.file_path for f in findings})], key="file_filter"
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
            st.write("No findings match these filters.")
        else:
            st.caption(
                f"{len(visible)} of {summary.total_findings} findings · Select a row for details"
            )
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
                st.text(finding.rule_id)
                st.text(f"{finding.file_path}:{finding.line_number}")
                st.caption(f"{finding.tool} · {finding.confidence:.0%} confidence")
                st.text(finding.raw_message)
                if finding.code_snippet:
                    st.code(finding.code_snippet, language="python")
                if finding.suggested_fix:
                    st.markdown("**Suggested fix**")
                    st.code(finding.suggested_fix, language="python")

with coverage:
    if result.scanned_files:
        st.dataframe({"Path": result.scanned_files}, hide_index=True)
    else:
        st.write("No Python files scanned.")

with export:
    st.markdown(result.summary_markdown)
    left, right = st.columns(2)
    left.download_button(
        "Download Markdown", result.summary_markdown, "forgereview.md", "text/markdown"
    )
    if "event" in result.review_payload:
        payload = json.dumps(result.review_payload, indent=2)
        right.download_button(
            "Download GitHub payload", payload, "forgereview.json", "application/json"
        )
        with st.expander("Preview payload"):
            st.code(payload, language="json")
