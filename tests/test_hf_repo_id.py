"""Guardrail test ensuring the stale HF repo ID never reappears."""

import re
from pathlib import Path

STALE_PATTERN = re.compile(r"AshokSingodia-Codes/fine-tuned-text2sql(?!\.git)")


def test_no_stale_hf_repo_id() -> None:
    root = Path(__file__).resolve().parent.parent
    targets = [
        root / ".env.example",
        root / "Dockerfile",
        root / "docker-compose.yml",
        root / "Makefile",
        root / "render.yaml",
        root / "docs" / "USER_GUIDE.md",
    ]
    for folder in ("src", "scripts", "deploy"):
        folder_path = root / folder
        if folder_path.exists():
            targets.extend(
                p
                for p in folder_path.rglob("*")
                if p.is_file() and p.suffix in {".py", ".md", ".sh", ".yaml", ".yml"}
            )

    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), 1):
            if "github.com/AshokSingodia-Codes/fine-tuned-text2sql" in line:
                continue
            assert not STALE_PATTERN.search(line), (
                f"Stale HF repo ID found in {path.relative_to(root)}:{line_no}: {line.strip()}"
            )
