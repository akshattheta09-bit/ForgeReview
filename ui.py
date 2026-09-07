"""ForgeReview — Apple-inspired Streamlit Dashboard.

Run with:
    streamlit run ui.py
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import textwrap
from pathlib import Path
from urllib.parse import urlparse

import httpx
import streamlit as st

# ──────────────────────────────────────────────────────────────────────────────
# Page config
# ──────────────────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="ForgeReview",
    page_icon="󰊯",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ──────────────────────────────────────────────────────────────────────────────
# Apple-style CSS
# ──────────────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap');

/* ─── Reset & base ─────────────────────────────────────────────────────────── */
*, *::before, *::after { box-sizing: border-box; }

html, body, [class*="css"], .stApp {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    -webkit-font-smoothing: antialiased;
}

/* ─── Background — deep Apple dark ─────────────────────────────────────────── */
.stApp {
    background-color: #000000;
    background-image: radial-gradient(ellipse 80% 50% at 50% -10%, rgba(0,122,255,0.12) 0%, transparent 70%);
    min-height: 100vh;
}

/* ─── Hide Streamlit chrome ─────────────────────────────────────────────────── */
#MainMenu, footer, header { visibility: hidden; }
[data-testid="stToolbar"] { display: none; }
.block-container { padding: 0 2.5rem 3rem; max-width: 1280px; }

/* ─── Sidebar ────────────────────────────────────────────────────────────────── */
[data-testid="stSidebar"] {
    background: rgba(28,28,30,0.95);
    backdrop-filter: blur(20px);
    -webkit-backdrop-filter: blur(20px);
    border-right: 0.5px solid rgba(255,255,255,0.1);
}

/* ─── Typography ─────────────────────────────────────────────────────────────── */
h1, h2, h3 { letter-spacing: -0.02em; }

/* ─── Inputs ─────────────────────────────────────────────────────────────────── */
[data-testid="stTextInput"] input,
[data-testid="stTextArea"] textarea {
    background: rgba(255,255,255,0.05) !important;
    border: 0.5px solid rgba(255,255,255,0.12) !important;
    border-radius: 12px !important;
    color: #f5f5f7 !important;
    font-family: 'Inter', sans-serif !important;
    font-size: 14px !important;
    transition: border-color 0.2s ease, box-shadow 0.2s ease !important;
    padding: 10px 14px !important;
}
[data-testid="stTextInput"] input:focus,
[data-testid="stTextArea"] textarea:focus {
    border-color: rgba(0,122,255,0.7) !important;
    box-shadow: 0 0 0 3px rgba(0,122,255,0.15) !important;
    outline: none !important;
}
[data-testid="stTextInput"] input::placeholder,
[data-testid="stTextArea"] textarea::placeholder { color: rgba(255,255,255,0.3) !important; }

/* ─── Labels ─────────────────────────────────────────────────────────────────── */
[data-testid="stTextInput"] label,
[data-testid="stTextArea"] label,
.stSelectbox label { color: rgba(255,255,255,0.55) !important; font-size: 11px !important;
    font-weight: 500 !important; letter-spacing: 0.05em !important; text-transform: uppercase !important; }

/* ─── Buttons ─────────────────────────────────────────────────────────────────── */
.stButton > button {
    font-family: 'Inter', sans-serif !important;
    font-weight: 600 !important;
    border-radius: 980px !important; /* pill */
    border: none !important;
    transition: all 0.2s ease !important;
    letter-spacing: -0.01em !important;
}
.stButton > button[kind="primary"] {
    background: #0a84ff !important;
    color: white !important;
    padding: 10px 28px !important;
    font-size: 15px !important;
    box-shadow: 0 1px 3px rgba(0,0,0,0.3), 0 0 0 0 rgba(10,132,255,0.5) !important;
}
.stButton > button[kind="primary"]:hover {
    background: #1a91ff !important;
    box-shadow: 0 4px 16px rgba(10,132,255,0.4) !important;
    transform: scale(1.02) !important;
}
.stButton > button[kind="primary"]:active {
    transform: scale(0.98) !important;
}
.stButton > button[kind="secondary"] {
    background: rgba(255,255,255,0.08) !important;
    color: rgba(255,255,255,0.85) !important;
    border: 0.5px solid rgba(255,255,255,0.12) !important;
    padding: 8px 20px !important;
    font-size: 13px !important;
}
.stButton > button[kind="secondary"]:hover {
    background: rgba(255,255,255,0.13) !important;
}

/* ─── Tabs ───────────────────────────────────────────────────────────────────── */
.stTabs [data-baseweb="tab-list"] {
    gap: 2px;
    background: rgba(255,255,255,0.05);
    border-radius: 12px;
    padding: 4px;
    border: none !important;
}
.stTabs [data-baseweb="tab"] {
    border-radius: 9px !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    color: rgba(255,255,255,0.5) !important;
    padding: 6px 16px !important;
    transition: all 0.15s ease !important;
    border: none !important;
}
.stTabs [aria-selected="true"] {
    background: rgba(255,255,255,0.1) !important;
    color: #f5f5f7 !important;
}
.stTabs [data-baseweb="tab-highlight"] { display: none !important; }
.stTabs [data-baseweb="tab-border"] { display: none !important; }

/* ─── Expander ───────────────────────────────────────────────────────────────── */
[data-testid="stExpander"] {
    background: rgba(255,255,255,0.03) !important;
    border: 0.5px solid rgba(255,255,255,0.08) !important;
    border-radius: 14px !important;
    margin-bottom: 8px !important;
    overflow: hidden !important;
}
[data-testid="stExpander"] summary {
    padding: 14px 18px !important;
}

/* ─── Metrics ────────────────────────────────────────────────────────────────── */
[data-testid="stMetric"] {
    background: rgba(255,255,255,0.04);
    border: 0.5px solid rgba(255,255,255,0.08);
    border-radius: 18px;
    padding: 18px 22px;
    transition: transform 0.2s ease;
}
[data-testid="stMetric"]:hover { transform: translateY(-2px); }
[data-testid="stMetricValue"] { font-size: 28px !important; font-weight: 700 !important; letter-spacing: -0.03em !important; }
[data-testid="stMetricLabel"] { font-size: 11px !important; font-weight: 500 !important; color: rgba(255,255,255,0.45) !important; letter-spacing: 0.04em !important; text-transform: uppercase !important; }

/* ─── Code blocks ────────────────────────────────────────────────────────────── */
code, pre, [data-testid="stCode"] {
    font-family: 'JetBrains Mono', 'SF Mono', 'Monaco', monospace !important;
}
[data-testid="stCode"] {
    border-radius: 14px !important;
    border: 0.5px solid rgba(255,255,255,0.08) !important;
}

/* ─── Divider ────────────────────────────────────────────────────────────────── */
hr { border: none; border-top: 0.5px solid rgba(255,255,255,0.08); margin: 24px 0; }

/* ─── Slider ─────────────────────────────────────────────────────────────────── */
[data-testid="stSlider"] [data-baseweb="slider"] div[role="slider"] {
    background: #0a84ff !important;
    border-color: #0a84ff !important;
}

/* ─── Scrollbar ──────────────────────────────────────────────────────────────── */
::-webkit-scrollbar { width: 4px; height: 4px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.15); border-radius: 999px; }

/* ─── Download button ────────────────────────────────────────────────────────── */
[data-testid="stDownloadButton"] button {
    background: rgba(255,255,255,0.06) !important;
    border: 0.5px solid rgba(255,255,255,0.1) !important;
    border-radius: 980px !important;
    color: rgba(255,255,255,0.8) !important;
    font-size: 12px !important;
    font-weight: 500 !important;
    padding: 6px 16px !important;
}

/* ─── Custom components ──────────────────────────────────────────────────────── */
.forge-card {
    background: rgba(255,255,255,0.04);
    border: 0.5px solid rgba(255,255,255,0.08);
    border-radius: 20px;
    padding: 24px;
    margin-bottom: 16px;
}
.forge-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 8px 18px;
    border-radius: 980px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: -0.01em;
}
.status-passed   { background: rgba(48,209,88,0.15);  color: #30d158; border: 0.5px solid rgba(48,209,88,0.3); }
.status-action   { background: rgba(255,159,10,0.15); color: #ff9f0a; border: 0.5px solid rgba(255,159,10,0.3); }
.status-blocked  { background: rgba(255,69,58,0.15);  color: #ff453a; border: 0.5px solid rgba(255,69,58,0.3); }

.badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 10px; border-radius: 980px; font-size: 11px; font-weight: 600; }
.badge-CRITICAL { background: rgba(255,69,58,0.2);   color: #ff6961; }
.badge-HIGH     { background: rgba(255,159,10,0.2);  color: #ffb340; }
.badge-MEDIUM   { background: rgba(255,214,10,0.2);  color: #ffd60a; }
.badge-LOW      { background: rgba(10,132,255,0.2);  color: #409cff; }
.badge-INFO     { background: rgba(255,255,255,0.1); color: rgba(255,255,255,0.5); }

.url-input-wrapper {
    position: relative;
}
.gh-badge {
    display: inline-flex; align-items: center; gap: 6px;
    background: rgba(255,255,255,0.06); border: 0.5px solid rgba(255,255,255,0.1);
    border-radius: 8px; padding: 4px 10px; font-size: 11px; color: rgba(255,255,255,0.5);
    margin-bottom: 8px;
}

/* ─── Spinner ────────────────────────────────────────────────────────────────── */
[data-testid="stSpinner"] { color: #0a84ff !important; }

/* ─── Alert overrides ────────────────────────────────────────────────────────── */
[data-testid="stAlert"] {
    border-radius: 14px !important;
    border: 0.5px solid rgba(255,255,255,0.08) !important;
}
</style>
""", unsafe_allow_html=True)

# ──────────────────────────────────────────────────────────────────────────────
# Constants & helpers
# ──────────────────────────────────────────────────────────────────────────────
SEVERITY_EMOJI = {"CRITICAL": "●", "HIGH": "●", "MEDIUM": "●", "LOW": "●", "INFO": "○"}
SEVERITY_COLOR = {"CRITICAL": "#ff453a", "HIGH": "#ff9f0a", "MEDIUM": "#ffd60a", "LOW": "#409cff", "INFO": "#636366"}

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


def parse_github_pr_url(url: str) -> tuple[str, str, int] | None:
    """Parse https://github.com/owner/repo/pull/123 → (owner, repo, pr_number)."""
    url = url.strip().rstrip("/")
    pattern = r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)"
    m = re.match(pattern, url)
    if m:
        return m.group(1), m.group(2), int(m.group(3))
    return None


def fetch_pr_data(owner: str, repo: str, pr_number: int, token: str | None = None) -> dict:
    """Fetch PR diff + changed file contents from GitHub API."""
    headers = {
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": "ForgeReview/0.1",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    result = {"diff": None, "files": {}, "pr_info": None, "error": None, "private": False}

    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        # Get PR metadata
        meta_resp = client.get(
            f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}",
            headers=headers,
        )
        if meta_resp.status_code == 401 or meta_resp.status_code == 403:
            result["private"] = True
            result["error"] = "private"
            return result
        if meta_resp.status_code == 404:
            result["error"] = "not_found"
            return result
        if not meta_resp.is_success:
            result["error"] = f"HTTP {meta_resp.status_code}"
            return result

        result["pr_info"] = meta_resp.json()

        # Get unified diff
        diff_headers = {**headers, "Accept": "application/vnd.github.v3.diff"}
        diff_resp = client.get(
            f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}",
            headers=diff_headers,
        )
        if diff_resp.is_success:
            result["diff"] = diff_resp.text

        # Get changed files + their contents
        files_resp = client.get(
            f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}/files",
            headers=headers,
        )
        if files_resp.is_success:
            for f in files_resp.json():
                fname = f["filename"]
                if not fname.endswith(".py"):
                    continue
                sha = f.get("sha", "")
                if sha:
                    blob_resp = client.get(
                        f"https://api.github.com/repos/{owner}/{repo}/git/blobs/{sha}",
                        headers={**headers, "Accept": "application/vnd.github.v3.raw"},
                    )
                    if blob_resp.is_success:
                        result["files"][fname] = blob_resp.text

    return result


# ──────────────────────────────────────────────────────────────────────────────
# Header
# ──────────────────────────────────────────────────────────────────────────────
st.markdown("""
<div style="padding: 52px 0 36px; text-align: center;">
    <div style="display:inline-flex; align-items:center; gap:10px; margin-bottom:16px;">
        <div style="width:40px;height:40px;background:linear-gradient(135deg,#0a84ff,#5e5ce6);
            border-radius:10px;display:flex;align-items:center;justify-content:center;
            font-size:20px;box-shadow:0 4px 20px rgba(10,132,255,0.4);">🔍</div>
        <span style="font-size:28px;font-weight:700;color:#f5f5f7;letter-spacing:-0.03em;">ForgeReview</span>
    </div>
    <p style="color:rgba(255,255,255,0.4);font-size:15px;margin:0;font-weight:400;letter-spacing:-0.01em;">
        Multi-layer code review — AST · Ruff · Bandit · Gemini AI
    </p>
</div>
""", unsafe_allow_html=True)

# ──────────────────────────────────────────────────────────────────────────────
# Main input card
# ──────────────────────────────────────────────────────────────────────────────
st.markdown('<div class="forge-card">', unsafe_allow_html=True)

# Mode switcher
mode = st.radio(
    "Input mode",
    ["🔗  GitHub PR URL", "✏️  Manual Diff"],
    horizontal=True,
    label_visibility="collapsed",
)
st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)

github_token = st.session_state.get("github_token", "")

if mode == "🔗  GitHub PR URL":
    col_url, col_tok = st.columns([3, 1])
    with col_url:
        pr_url = st.text_input(
            "GitHub PR URL",
            placeholder="https://github.com/owner/repo/pull/123",
            key="pr_url_input",
        )
    with col_tok:
        github_token = st.text_input(
            "GitHub Token (optional)",
            type="password",
            placeholder="ghp_••••••••",
            help="Required for private repos. Create at github.com/settings/tokens",
            key="gh_token_input",
        )
        st.session_state["github_token"] = github_token

    # URL validation feedback
    if pr_url:
        parsed = parse_github_pr_url(pr_url)
        if parsed:
            owner, repo, pr_num = parsed
            st.markdown(
                f'<div class="gh-badge">⎇&nbsp; <strong>{owner}/{repo}</strong> · PR #{pr_num}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div style="color:#ff453a;font-size:12px;margin-top:4px;">⚠ Not a valid GitHub PR URL</div>',
                unsafe_allow_html=True,
            )

    repo_path_gh = st.text_input(
        "Local repo path (for Ruff/Bandit)",
        value=str(Path.cwd()),
        help="A local directory where files will be written for scanning. Uses a temp dir if not cloned locally.",
    )

    run_col, _, settings_col = st.columns([2, 3, 2])
    with run_col:
        run_url = st.button("▶  Analyze PR", type="primary", width="stretch", key="run_url")
    with settings_col:
        max_comments_url = st.slider("Max findings", 5, 50, 25, 5, key="max_url", label_visibility="collapsed")

else:  # Manual diff
    col_left, col_right = st.columns(2, gap="large")
    with col_left:
        st.markdown('<p style="font-size:11px;font-weight:500;color:rgba(255,255,255,0.4);letter-spacing:.05em;text-transform:uppercase;margin-bottom:6px;">Unified Diff</p>', unsafe_allow_html=True)
        patch_text_manual = st.text_area(
            "Patch", value=st.session_state.get("patch_text", SAMPLE_DIFF),
            height=260, label_visibility="collapsed", key="patch_manual",
        )
    with col_right:
        st.markdown('<p style="font-size:11px;font-weight:500;color:rgba(255,255,255,0.4);letter-spacing:.05em;text-transform:uppercase;margin-bottom:6px;">Source File</p>', unsafe_allow_html=True)
        file_name_manual = st.text_input("File path", value=st.session_state.get("file_name", "app/db.py"), key="fname_manual")
        source_manual = st.text_area(
            "Source", value=st.session_state.get("source_code", SAMPLE_CODE),
            height=200, label_visibility="collapsed", key="src_manual",
        )

    ctrl1, ctrl2, ctrl3, ctrl4 = st.columns([2, 1, 1, 3])
    with ctrl1:
        run_manual = st.button("▶  Run Analysis", type="primary", width="stretch", key="run_manual")
    with ctrl2:
        load_sample = st.button("Sample", type="secondary", width="stretch", key="load_sample")
    with ctrl3:
        max_comments_manual = st.slider("Max", 5, 50, 25, 5, key="max_manual", label_visibility="collapsed")
    repo_path_manual = st.text_input("Repository path", value=str(Path.cwd()), key="repo_manual")

    if load_sample:
        st.session_state["patch_text"] = SAMPLE_DIFF
        st.session_state["source_code"] = SAMPLE_CODE
        st.session_state["file_name"] = "app/db.py"
        st.rerun()

st.markdown("</div>", unsafe_allow_html=True)

# ──────────────────────────────────────────────────────────────────────────────
# Execution
# ──────────────────────────────────────────────────────────────────────────────
def run_pipeline_with_state(patch_text, repo_path, max_comments, file_sources=None):
    """Execute the review pipeline and cache result in session state."""
    from forgereview.worker.pipeline import run_review_pipeline

    result = asyncio.run(
        run_review_pipeline(
            repo_path=repo_path,
            patch_text=patch_text,
            max_comments=max_comments,
            submit_to_github=False,
        )
    )
    st.session_state["last_result"] = result
    st.session_state["last_patch"] = patch_text
    return result


# ── GitHub URL mode ────────────────────────────────────────────────────────────
if mode == "🔗  GitHub PR URL" and run_url:
    pr_url_val = st.session_state.get("pr_url_input", "")
    parsed = parse_github_pr_url(pr_url_val)

    if not parsed:
        st.error("Please enter a valid GitHub PR URL, e.g. `https://github.com/owner/repo/pull/123`")
    else:
        owner, repo, pr_num = parsed

        with st.spinner(f"Fetching PR #{pr_num} from {owner}/{repo}…"):
            data = fetch_pr_data(owner, repo, pr_num, token=github_token or None)

        if data["private"]:
            st.markdown("""
            <div style="text-align:center;padding:48px 24px;">
                <div style="font-size:52px;margin-bottom:16px;">🔒</div>
                <h3 style="color:#f5f5f7;font-weight:600;letter-spacing:-0.02em;margin:0 0 8px;">
                    Repository is Private
                </h3>
                <p style="color:rgba(255,255,255,0.45);font-size:14px;max-width:380px;margin:0 auto 20px;">
                    This repository requires authentication. Add a GitHub token in the field above
                    (Settings → Developer settings → Personal access tokens → <code>repo</code> scope).
                </p>
            </div>
            """, unsafe_allow_html=True)
        elif data["error"] == "not_found":
            st.error("PR not found. Check the URL and make sure the repository is public.")
        elif data["error"]:
            st.error(f"GitHub API error: {data['error']}")
        else:
            pr_info = data["pr_info"]
            diff_text = data["diff"] or ""

            # Show PR metadata
            st.markdown(f"""
            <div style="display:flex;align-items:center;gap:12px;padding:12px 0 4px;">
                <img src="{pr_info['user']['avatar_url']}" style="width:28px;height:28px;border-radius:50%;" />
                <div>
                    <span style="font-weight:600;color:#f5f5f7;font-size:14px;">
                        {pr_info['title']}
                    </span>
                    <span style="color:rgba(255,255,255,0.35);font-size:12px;margin-left:8px;">
                        #{pr_info['number']} by {pr_info['user']['login']}
                        · {pr_info.get('commits', 0)} commits
                        · +{pr_info.get('additions', 0)} −{pr_info.get('deletions', 0)}
                    </span>
                </div>
            </div>
            """, unsafe_allow_html=True)

            if not diff_text:
                st.warning("Could not retrieve the diff. The PR may have no changes.")
            else:
                # Write fetched files to disk for Ruff/Bandit
                tmp = tempfile.mkdtemp(prefix="forgereview_")
                tmp_path = Path(tmp)
                for fname, content in data["files"].items():
                    fp = tmp_path / fname
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_text(content, encoding="utf-8")

                with st.spinner("Running multi-layer analysis…"):
                    result = run_pipeline_with_state(diff_text, tmp_path, max_comments_url)

# ── Manual mode ────────────────────────────────────────────────────────────────
if mode == "✏️  Manual Diff" and run_manual:
    target = Path(repo_path_manual) / file_name_manual
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source_manual, encoding="utf-8")
    with st.spinner("Running multi-layer analysis…"):
        result = run_pipeline_with_state(patch_text_manual, repo_path_manual, max_comments_manual)

# ──────────────────────────────────────────────────────────────────────────────
# Results panel
# ──────────────────────────────────────────────────────────────────────────────
if "last_result" in st.session_state:
    result = st.session_state["last_result"]
    findings = result.findings
    summary = result.summary

    st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)

    # ── Status row ─────────────────────────────────────────────────────────────
    status_str = str(summary.status)
    status_meta = {
        "PASSED":           ("✓", "status-passed",  "No blocking issues found"),
        "ACTION_REQUIRED":  ("⚠", "status-action",  "Review required before merging"),
        "BLOCKED":          ("✕", "status-blocked",  "Critical vulnerabilities must be fixed"),
    }
    icon_s, cls_s, desc_s = status_meta.get(status_str, ("?", "status-passed", ""))

    counts = {str(k): v for k, v in summary.counts_by_severity.items()}

    stat_col, m1, m2, m3, m4, m5 = st.columns([2.2, 1, 1, 1, 1, 1])
    with stat_col:
        st.markdown(f"""
        <div style="padding:4px 0 8px;">
            <div class="forge-status-pill {cls_s}" style="margin-bottom:6px;">
                <span style="font-size:16px;">{icon_s}</span> {status_str.replace("_", " ")}
            </div>
            <div style="font-size:12px;color:rgba(255,255,255,0.35);padding-left:2px;">{desc_s}</div>
        </div>
        """, unsafe_allow_html=True)

    for col, label, sev, color in [
        (m1, "Critical", "CRITICAL", "#ff453a"),
        (m2, "High",     "HIGH",     "#ff9f0a"),
        (m3, "Medium",   "MEDIUM",   "#ffd60a"),
        (m4, "Low",      "LOW",      "#409cff"),
        (m5, "Info",     "INFO",     "#636366"),
    ]:
        with col:
            val = counts.get(sev, 0)
            col.metric(label, val)

    st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)

    # ── Tabs ───────────────────────────────────────────────────────────────────
    t_findings, t_chart, t_payload, t_markdown = st.tabs(
        ["  Findings  ", "  Chart  ", "  GitHub Payload  ", "  Markdown  "]
    )

    # ── Findings ───────────────────────────────────────────────────────────────
    with t_findings:
        if not findings:
            st.markdown("""
            <div style="text-align:center;padding:52px 24px;">
                <div style="font-size:48px;margin-bottom:12px;">🎉</div>
                <h3 style="color:#30d158;font-weight:600;letter-spacing:-0.02em;margin:0 0 8px;">All Clear</h3>
                <p style="color:rgba(255,255,255,0.4);font-size:14px;margin:0;">
                    No issues detected in the changed lines.
                </p>
            </div>
            """, unsafe_allow_html=True)
        else:
            st.markdown(f'<p style="color:rgba(255,255,255,0.4);font-size:13px;padding:8px 0 4px;">{len(findings)} issue{"s" if len(findings)!=1 else ""} detected</p>', unsafe_allow_html=True)
            for i, f in enumerate(findings):
                sev = str(f.severity)
                dot_color = SEVERITY_COLOR.get(sev, "#636366")
                with st.expander(
                    f"{'⬤' if sev in ('CRITICAL','HIGH') else '●'} [{sev}]  {f.rule_id} — {f.file_path}:{f.line_number}  ·  {f.tool}",
                    expanded=(i < 2),
                ):
                    r1c1, r1c2, r1c3, r1c4 = st.columns(4)
                    r1c1.markdown(f"**Tool**\n\n`{f.tool}`")
                    r1c2.markdown(f"**Rule**\n\n`{f.rule_id}`")
                    r1c3.markdown(f"**Line**\n\n`{f.line_number}`")
                    r1c4.markdown(f"**Confidence**\n\n`{f.confidence:.0%}`")

                    st.markdown("---")
                    st.markdown(f"**Message**\n\n{f.raw_message}")

                    if f.code_snippet:
                        st.code(f.code_snippet, language="python")

                    if f.suggested_fix:
                        st.markdown(
                            f'<div style="background:rgba(48,209,88,0.08);border-left:2px solid #30d158;'
                            f'border-radius:8px;padding:12px 16px;font-size:13px;color:#30d158;'
                            f'margin-top:8px;white-space:pre-wrap;">'
                            f'<strong style="display:block;margin-bottom:4px;font-size:11px;'
                            f'letter-spacing:.05em;text-transform:uppercase;opacity:.7;">Suggested Fix</strong>'
                            f'{f.suggested_fix}</div>',
                            unsafe_allow_html=True,
                        )

    # ── Chart ──────────────────────────────────────────────────────────────────
    with t_chart:
        try:
            import pandas as pd

            col_b, col_t = st.columns(2)
            with col_b:
                st.markdown("##### Severity Distribution")
                df_sev = pd.DataFrame(
                    {"Count": [counts.get(s, 0) for s in ["CRITICAL","HIGH","MEDIUM","LOW","INFO"]]},
                    index=["Critical","High","Medium","Low","Info"],
                )
                df_sev = df_sev[df_sev["Count"] > 0]
                if not df_sev.empty:
                    st.bar_chart(df_sev, color="#0a84ff", width="stretch")
                else:
                    st.info("No findings to chart.")

            with col_t:
                st.markdown("##### By Scanner Tool")
                if findings:
                    tool_counts: dict[str, int] = {}
                    for f in findings:
                        tool_counts[f.tool] = tool_counts.get(f.tool, 0) + 1
                    df_tools = pd.DataFrame(
                        {"Count": list(tool_counts.values())},
                        index=list(tool_counts.keys()),
                    )
                    st.bar_chart(df_tools, color="#5e5ce6", width="stretch")
                else:
                    st.info("No findings.")
        except ImportError:
            st.warning("pandas not available")

    # ── Payload ────────────────────────────────────────────────────────────────
    with t_payload:
        st.markdown('<p style="color:rgba(255,255,255,0.4);font-size:13px;margin-bottom:12px;">Ready to POST to <code>POST /repos/{owner}/{repo}/pulls/{number}/reviews</code></p>', unsafe_allow_html=True)
        payload_str = json.dumps(result.review_payload, indent=2, default=str)
        st.code(payload_str, language="json")
        dl1, _ = st.columns([1, 4])
        with dl1:
            st.download_button("⬇  Download JSON", payload_str, "forgereview_payload.json", "application/json")

    # ── Markdown ───────────────────────────────────────────────────────────────
    with t_markdown:
        st.markdown('<p style="color:rgba(255,255,255,0.4);font-size:13px;margin-bottom:12px;">Top-level review body posted to the GitHub PR</p>', unsafe_allow_html=True)
        st.markdown(
            f'<div style="background:rgba(255,255,255,0.03);border:0.5px solid rgba(255,255,255,0.08);'
            f'border-radius:14px;padding:20px 24px;">{result.summary_markdown}</div>',
            unsafe_allow_html=True,
        )
        dl2, _ = st.columns([1, 4])
        with dl2:
            st.download_button("⬇  Download .md", result.summary_markdown, "forgereview_review.md", "text/markdown")

else:
    # ── Empty state ─────────────────────────────────────────────────────────────
    st.markdown("""
    <div style="text-align:center;padding:72px 24px;">
        <div style="width:72px;height:72px;background:rgba(10,132,255,0.1);border:0.5px solid rgba(10,132,255,0.2);
            border-radius:20px;display:flex;align-items:center;justify-content:center;
            font-size:32px;margin:0 auto 20px;">🔍</div>
        <h3 style="color:rgba(255,255,255,0.6);font-weight:500;letter-spacing:-0.02em;margin:0 0 8px;">
            Ready to analyze
        </h3>
        <p style="color:rgba(255,255,255,0.25);font-size:14px;max-width:340px;margin:0 auto;">
            Paste a GitHub PR URL above, or switch to Manual Diff to paste a patch directly.
        </p>
    </div>
    """, unsafe_allow_html=True)

# ── Footer ──────────────────────────────────────────────────────────────────────
st.markdown("""
<div style="text-align:center;padding:40px 0 20px;">
    <p style="color:rgba(255,255,255,0.15);font-size:11px;margin:0;letter-spacing:0.02em;">
        ForgeReview v0.1.0 · MIT License · AST · Ruff · Bandit · Gemini AI
    </p>
</div>
""", unsafe_allow_html=True)
