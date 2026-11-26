# 🔍 ForgeReview — How to Run

## Quick Start (30 seconds)

```bash
# 1. Clone / enter the project
cd /path/to/PythonPJ

# 2. Create virtual environment & install everything
uv venv --python 3.13
source .venv/bin/activate          # Windows: .venv\Scripts\activate
uv pip install -e ".[dev]"

# 3. Launch the dashboard
python -m streamlit run ui.py
```

Your browser opens automatically at **http://localhost:8501** 🚀

---

## Project Anatomy

```
PythonPJ/
├── ui.py                        ← Streamlit dashboard (run this)
├── pyproject.toml               ← Dependencies & tool config
├── .env.example                 → Copy to .env and fill secrets
│
├── forgereview/
│   ├── core/
│   │   ├── models.py            ← Pydantic: Finding, Severity, ReviewSummary
│   │   ├── config.py            ← Settings (env vars via pydantic-settings)
│   │   └── ranking.py           ← Dedup & rank findings
│   │
│   ├── scanners/
│   │   ├── ast_scanner.py       ← Custom AST rules (SQL f-string injection etc.)
│   │   └── external_tools.py    ← Ruff + Bandit subprocess runners
│   │
│   ├── git/
│   │   ├── diff_parser.py       ← GitHub unified diff parser
│   │   └── github_client.py     ← GitHub App JWT auth + batch review API
│   │
│   ├── ai/
│   │   └── enricher.py          ← Gemini AI enrichment for HIGH/CRITICAL findings
│   │
│   ├── api/
│   │   ├── app.py               ← FastAPI app factory
│   │   └── webhook.py           ← POST /webhook/github handler
│   │
│   └── worker/
│       └── pipeline.py          ← End-to-end orchestrator
│
└── tests/                       ← Unit and integration tests
```

---

## Running the Different Servers

### Streamlit UI (interactive dashboard)

```bash
python -m streamlit run ui.py
# Opens http://localhost:8501
```

If Anaconda is also installed, use `.venv/bin/python -m streamlit run ui.py` on macOS or Linux to launch with the project's dependencies.

### FastAPI Webhook Server (for GitHub Apps integration)

```bash
uvicorn forgereview.api.app:app --host 0.0.0.0 --port 8000 --reload
# Health check: http://localhost:8000/health
# Swagger docs: http://localhost:8000/docs
```

---

## Running Tests

```bash
# All tests
pytest

# With verbose output
pytest -v

# Single test file
pytest tests/test_e2e_pipeline.py -v

# With coverage
pytest --cov=forgereview --cov-report=html
```

---

## Linting & Security

```bash
# Ruff — style + security linting
ruff check forgereview/ tests/

# Bandit — security audit
bandit -r forgereview/ -ll
```

---

## Environment Variables

Copy `.env.example` to `.env` and fill in the values you need:

```bash
cp .env.example .env
```

| Variable | Required for | Description |
|---|---|---|
| `GEMINI_API_KEY` | AI enrichment | Google Gemini API key |
| `GITHUB_APP_ID` | GitHub integration | Your GitHub App's numeric ID |
| `GITHUB_APP_PRIVATE_KEY_PATH` | GitHub integration | Path to the `.pem` key file |
| `GITHUB_WEBHOOK_SECRET` | Webhook security | HMAC secret set in GitHub App settings |

> **Note:** Manual reviews work offline when Gemini is disabled. With a Gemini key configured, code near high and critical findings is sent to Gemini to generate explanations and fixes.

---

## Using the Dashboard

- **Public repository:** Paste a repository URL such as `https://github.com/pallets/click` to scan the default branch. This downloads GitHub’s public archive and uses no REST API quota. Dashboard scans support up to 150 Python files and 2 MiB of Python source.
- **GitHub pull request:** Paste a PR URL and select **Run review**. A private repository needs a token with read access to Contents and Pull requests. If GitHub rate limits anonymous requests, ForgeReview tries the public diff using Git and GitHub’s public endpoints. Watch mode checks every 90 seconds without a token and every 30 seconds with one.
- **Run offline example:** Use the button next to **Run review** to scan the built-in example without fetching anything from GitHub.
- **Manual diff:** Select **Load example** or provide a unified diff, the matching path, and the complete Python source after the change. Review inputs are staged in a temporary directory.
- **Results:** Follow progress as files load and scanners run. Filter findings by severity, file, or search text. Use **Overview** for coverage and severity counts and **Export** for Markdown or GitHub JSON.

## Automatic GitHub reviews

1. Set `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH`, and `GITHUB_WEBHOOK_SECRET` in `.env`.
2. Install the GitHub App on the repository. Grant **Contents: Read** and **Pull requests: Read and write**, and subscribe to **Pull request** events.
3. Point the App webhook at the HTTPS URL for your API followed by `/webhook/github`. Use the same secret in GitHub and ForgeReview.
4. Run the FastAPI server. Opening, reopening, or pushing commits to a PR triggers a review comment on GitHub for the reviewed commit.

The dashboard previews reviews. Posting is handled by the signed webhook. Background jobs and duplicate tracking are held in memory by the API process. For this setup, run one API worker and redeliver failed reviews after checking the server log.

## Adding a New Scanner Rule

1. Open `forgereview/scanners/ast_scanner.py`
2. Add a class inheriting `BaseRule` and implement `check(node)`
3. Register it in `ASTEngine.rules`
4. Add tests in `tests/test_ast_scanner.py`

```python
class NoPrintStatements(BaseRule):
    rule_id = "FORGE001"
    severity = Severity.LOW

    def check(self, node: ast.AST) -> Finding | None:
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "print":
                return self._make_finding(node, "Avoid print() in production code")
        return None
```
