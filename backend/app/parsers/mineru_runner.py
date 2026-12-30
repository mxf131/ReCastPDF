"""Isolated subprocess runner for MinerU 4.5.7 doc_analyze() with E-drive cache isolation.

Executing MinerU in a dedicated subprocess per batch guarantees 100% VRAM reclamation
after each batch on 12 GB GPUs (RTX 5070) when processing 200+ page standards.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MinerU doc_analyze on a batch PDF")
    parser.add_argument("--pdf", required=True, help="Input lossless batch PDF path")
    parser.add_argument("--out", required=True, help="Output middle.json path")
    parser.add_argument("--effort", default="high", choices=["flash", "medium", "high", "xhigh"])
    parser.add_argument("--parse-mode", default="ocr", choices=["auto", "txt", "ocr"])
    args = parser.parse_args()

    # Enforce E-drive cache isolation before importing mineru/torch
    project_root = Path(__file__).resolve().parents[3]
    cache_root = project_root / ".cache"
    for k, sub in (
        ("MINERU_HOME", "mineru"),
        ("MODELSCOPE_CACHE", "modelscope"),
        ("HF_HOME", "hf"),
        ("TORCH_HOME", "torch"),
        ("TEMP", "tmp"),
        ("TMP", "tmp"),
    ):
        p = cache_root / sub
        p.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault(k, str(p))
    os.environ.setdefault("MINERU_MODEL_SOURCE", "modelscope")
    os.environ.setdefault("MINERU_MODEL__SOURCE", "modelscope")

    from mineru.backend.analyze import doc_analyze

    pdf_bytes = Path(args.pdf).read_bytes()
    middle_json, _model_json = doc_analyze(
        file_bytes=pdf_bytes,
        effort=args.effort,  # type: ignore[arg-type]
        parse_mode=args.parse_mode,  # type: ignore[arg-type]
        image_analysis=False,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(middle_json, "model_dump_json"):
        out_path.write_text(middle_json.model_dump_json(indent=2), encoding="utf-8")
    else:
        import json

        out_path.write_text(json.dumps(middle_json, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
