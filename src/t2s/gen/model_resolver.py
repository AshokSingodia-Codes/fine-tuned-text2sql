"""Model resolution and Hugging Face Hub download utilities."""

import os
import sys
from pathlib import Path
from typing import Optional

DEFAULT_HF_REPO_ID = "Ashoksainibadu/fine-tuned-text2sql"
DEFAULT_GGUF_FILENAME = "Qwen2.5-Coder-3B-Instruct-Q4_K_M.gguf"
EXPECTED_GGUF_MIN_BYTES = 1_500_000_000  # ~1.93 GB Q4_K_M weights


class BackendLoadError(RuntimeError):
    """Raised when an inference backend or model weights cannot be loaded."""


def get_repo_root() -> Optional[Path]:
    """Locate the repository root if running inside a source checkout."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists() or (parent / "db" / "seeds").exists():
            return parent
    return None


def get_user_models_dir() -> Path:
    """Return the user-level persistent model cache directory (~/.t2s/models)."""
    return Path.home() / ".t2s" / "models"


def get_llama_cpp_install_hint() -> str:
    """Return platform-appropriate install command for llama-cpp-python."""
    if sys.platform == "win32":
        return (
            "pip install llama-cpp-python==0.3.19 "
            "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu"
        )
    return (
        "pip install llama-cpp-python "
        "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu"
    )


def get_model_download_hint(
    repo_id: str = DEFAULT_HF_REPO_ID,
    filename: str = DEFAULT_GGUF_FILENAME,
) -> str:
    """Return an exact copy-paste command to download the GGUF model."""
    dest = get_user_models_dir()
    return (
        f'python -c "from huggingface_hub import hf_hub_download; '
        f"hf_hub_download(repo_id='{repo_id}', filename='{filename}', "
        f"local_dir=r'{dest}')\""
    )


def ensure_llama_cpp_available() -> None:
    """Verify llama_cpp is importable, or raise an actionable BackendLoadError."""
    try:
        import llama_cpp  # noqa: F401
    except ImportError as exc:
        raise BackendLoadError(
            "llama-cpp-python is not installed. Install it with:\n  "
            + get_llama_cpp_install_hint()
            + '\nOr install with extras: pip install ".[model]"'
        ) from exc


def resolve_model_path(
    cli_model: Optional[str] = None,
    filename: str = DEFAULT_GGUF_FILENAME,
) -> Optional[Path]:
    """Resolve GGUF model path independent of current working directory.

    Search order:
      1. Explicit cli_model (if given and non-default)
      2. T2S_MODEL_PATH (or MODEL_PATH) environment variable
      3. ~/.t2s/models/<filename>
      4. <repo_root>/models/<filename>
    """
    if cli_model:
        explicit = Path(cli_model).expanduser()
        if explicit.is_file():
            return explicit.resolve()
        if not explicit.is_absolute():
            repo_root = get_repo_root()
            if repo_root is not None:
                candidate = (repo_root / explicit).resolve()
                if candidate.is_file():
                    return candidate
        raise BackendLoadError(
            f"Model file not found at specified path: {cli_model}\n"
            f"Download the default GGUF (~1.9 GB) with:\n  {get_model_download_hint()}"
        )

    for env_key in ("T2S_MODEL_PATH", "MODEL_PATH"):
        env_val = os.getenv(env_key, "").strip()
        if env_val:
            env_path = Path(env_val).expanduser()
            if env_path.is_file():
                return env_path.resolve()
            repo_root = get_repo_root()
            if repo_root is not None and not env_path.is_absolute():
                candidate = (repo_root / env_path).resolve()
                if candidate.is_file():
                    return candidate

    user_candidate = get_user_models_dir() / filename
    if user_candidate.is_file():
        return user_candidate.resolve()

    repo_root = get_repo_root()
    if repo_root is not None:
        repo_candidate = repo_root / "models" / filename
        if repo_candidate.is_file():
            return repo_candidate.resolve()

    return None


def download_model(
    repo_id: str = DEFAULT_HF_REPO_ID,
    filename: str = DEFAULT_GGUF_FILENAME,
    dest_dir: Optional[Path] = None,
    min_bytes: int = EXPECTED_GGUF_MIN_BYTES,
) -> Path:
    """Download GGUF model weights from Hugging Face Hub and verify file size."""
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as exc:
        raise BackendLoadError(
            "huggingface_hub is required to download model weights. Install it with:\n"
            "  pip install huggingface_hub"
        ) from exc

    target_dir = Path(dest_dir).expanduser() if dest_dir else get_user_models_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading {filename} from https://huggingface.co/{repo_id} into {target_dir} ...")
    try:
        downloaded_path = hf_hub_download(
            repo_id=repo_id,
            filename=filename,
            local_dir=str(target_dir),
        )
    except Exception as exc:
        raise BackendLoadError(
            f"Failed to download '{filename}' from Hugging Face Hub ({repo_id}): {exc}\n"
            f"You can also download manually:\n  {get_model_download_hint(repo_id, filename)}"
        ) from exc

    model_file = Path(downloaded_path).resolve()
    if not model_file.is_file():
        raise BackendLoadError(f"Downloaded model file is missing at {model_file}")

    size = model_file.stat().st_size
    if size < min_bytes:
        raise BackendLoadError(
            f"Downloaded model file {model_file} is unexpectedly small ({size} bytes < {min_bytes} bytes). "
            "Delete the partial file and re-try downloading."
        )

    return model_file
