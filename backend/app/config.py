"""Global configuration and E-drive cache isolation for ReCastPDF."""

from __future__ import annotations

import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = PROJECT_ROOT / ".cache"
MODELS_CACHE_ROOT = CACHE_ROOT / "models"
DATA_ROOT = PROJECT_ROOT / "data"
PROJECTS_ROOT = DATA_ROOT / "projects"
CUSTOM_FONTS_ROOT = DATA_ROOT / "fonts"
VENDOR_TYPST_ROOT = PROJECT_ROOT / "vendor" / "typst"
FRONTEND_DIST_ROOT = PROJECT_ROOT / "frontend" / "dist"


def enforce_e_drive_caches() -> None:
    """Ensure all Python/ML/Typst caches stay inside PROJECT_ROOT/.cache."""
    subdirs = {
        "PIP_CACHE_DIR": CACHE_ROOT / "pip",
        "HF_HOME": CACHE_ROOT / "hf",
        "MODELSCOPE_CACHE": CACHE_ROOT / "modelscope",
        "TORCH_HOME": CACHE_ROOT / "torch",
        "MINERU_HOME": CACHE_ROOT / "mineru",
        "TYPST_PACKAGE_CACHE_PATH": CACHE_ROOT / "typst",
        "TEMP": CACHE_ROOT / "tmp",
        "TMP": CACHE_ROOT / "tmp",
    }
    for env_key, path in subdirs.items():
        path.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(env_key, str(path))
    os.environ.setdefault("MINERU_MODEL_SOURCE", "modelscope")
    os.environ.setdefault("MINERU_MODEL__SOURCE", "modelscope")
    MODELS_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    CUSTOM_FONTS_ROOT.mkdir(parents=True, exist_ok=True)
    VENDOR_TYPST_ROOT.mkdir(parents=True, exist_ok=True)


enforce_e_drive_caches()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PDF2R_", extra="ignore")

    app_name: str = "ReCastPDF"
    host: str = "127.0.0.1"
    port: int = 8765

    project_root: Path = PROJECT_ROOT
    data_root: Path = DATA_ROOT
    projects_root: Path = PROJECTS_ROOT
    custom_fonts_root: Path = CUSTOM_FONTS_ROOT
    cache_root: Path = CACHE_ROOT
    models_cache_root: Path = MODELS_CACHE_ROOT
    vendor_typst_root: Path = VENDOR_TYPST_ROOT
    frontend_dist_root: Path = FRONTEND_DIST_ROOT
    db_path: Path = DATA_ROOT / "pdf2r.db"

    # Parsing defaults
    default_parser: str = "mineru"  # mineru | mock
    mineru_backend: str = "high"  # high (PyTorch pipeline) | xhigh (MinerU2.5-Pro VLM) | medium | flash
    mineru_batch_pages: int = 10
    render_dpi: int = 300

    # Cloud VLM defaults (OpenAI-compatible)
    cloud_api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    cloud_api_key: str = ""
    cloud_model: str = "qwen-vl-max"
    cloud_timeout_sec: float = 120.0


settings = Settings()
