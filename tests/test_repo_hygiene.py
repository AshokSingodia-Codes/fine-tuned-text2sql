"""Phase 1 repository hygiene, license consistency, and secret-exclusion checks."""

from pathlib import Path


def test_required_governance_files_exist_and_align() -> None:
    for fname in ("LICENSE", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md", "NOTICE"):
        assert Path(fname).is_file(), f"Missing governance file: {fname}"

    lic = Path("LICENSE").read_text(encoding="utf-8")
    notice = Path("NOTICE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Qwen Research License" in notice
    assert "non-commercial" in notice.lower()


def test_gitignore_and_dockerignore_exclude_sensitive_artifacts() -> None:
    gi = Path(".gitignore").read_text(encoding="utf-8")
    di = Path(".dockerignore").read_text(encoding="utf-8")
    for pattern in (".env", "*.gguf", "reports/*.db"):
        assert pattern in gi, f"{pattern} missing from .gitignore"
        assert pattern in di, f"{pattern} missing from .dockerignore"


def test_requirements_pinned() -> None:
    lines = [
        ln.strip()
        for ln in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert lines
    for ln in lines:
        assert "==" in ln, f"Unpinned requirement in requirements.txt: {ln}"
