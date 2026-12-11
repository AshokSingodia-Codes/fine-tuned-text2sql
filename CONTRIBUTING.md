# Contributing

## Development Setup

```bash
git clone https://github.com/AshokSingodia-Codes/fine-tuned-text2sql.git
cd fine-tuned-text2sql
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt -r requirements-dev.txt
pip install -e ".[postgres,mysql]"
```

## Code Quality & Testing Gates

Every pull request must keep all checks green:

```bash
ruff check .
ruff format --check src tests scripts run.py
python scripts/scan_secrets.py
pytest -m "not integration" -q
python scripts/check_phase2.py
```

## Rules (`AGENTS.md` Summary)

- Never fabricate or manually edit benchmark metrics under `results/*.json`.
- Never commit `.env`, API keys, DB credentials, or `*.gguf` model weights.
- Public functions require type hints and concise docstrings.
- Do not modify `src/t2s/train/` or `src/t2s/prompts.py` without explicit evaluation approval.
