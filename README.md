# ForgeReview

Automated, multi-layered code review assistant for GitHub Pull Requests.

## Architecture

- **`forgereview/core/`**: Data models, shared contracts, and configuration parser.
- **`forgereview/scanners/`**: Static analysis and security scanning (AST rules, Ruff, Bandit runner).
- **`forgereview/git/`**: PR diff parser, patch coordinate mapper, and GitHub API interactions.
- **`forgereview/ai/`**: Explanation, suggestion, and fix generator.
- **`forgereview/api/`**: FastAPI webhook endpoints for GitHub events.
- **`forgereview/worker/`**: Pipeline orchestrator and asynchronous task worker.
- **`tests/`**: Unit tests and fixture PR samples.

## Setup

```bash
uv venv --python 3.13
source .venv/bin/activate
uv pip install -e ".[dev]"
```

## Run the dashboard

From the repository root, with the virtual environment active, run:

```bash
streamlit run ui.py
```

If your browser doesn’t open automatically, visit [localhost:8501](http://localhost:8501). See the [run guide](RUN.md) for more details.

## Running Tests & Checks

```bash
uv run pytest
uv run ruff check .
```
