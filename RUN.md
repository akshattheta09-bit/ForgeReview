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
streamlit run ui.py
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
└── tests/                       ← 81 passing unit + integration tests
```

---

## Running the Different Servers

### Streamlit UI (interactive dashboard)

```bash
streamlit run ui.py
# Opens http://localhost:8501
```

### FastAPI Webhook Server (for GitHub Apps integration)

```bash
uvicorn forgereview.api.app:app --host 0.0.0.0 --port 8000 --reload
# Health check: http://localhost:8000/health
# Swagger docs: http://localhost:8000/docs
```

---

## Running Tests

```bash
# All 81 tests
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

> **Note:** The UI and pipeline work fully offline (no GitHub, no Gemini). AI enrichment is skipped gracefully if no API key is set.

---

## Using the Dashboard

1. **Load Sample Diff** — click the sidebar button for an instant demo with intentional vulnerabilities.
2. **Paste your own diff** — copy a GitHub PR's unified diff into the left panel.
3. **Paste source file** — put the full file content in the right panel and set the file path.
4. **Run Analysis** — click the purple button and see results in under 2 seconds.

### Dashboard Tabs

| Tab | What you see |
|---|---|
| 📊 Severity Chart | Bar charts — counts by severity and by tool |
| 🐛 Findings Detail | Expandable cards with code snippets and fix suggestions |
| 📦 GitHub Payload | Ready-to-POST JSON for the GitHub Batch Review API |
| 📝 Review Markdown | The markdown body that appears on the PR page |

---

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
