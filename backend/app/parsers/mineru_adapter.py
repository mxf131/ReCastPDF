"""MinerU 4.5.7 / 2.5 parser adapter (PyTorch CUDA 12.8+ / ModelScope).

Supports both MinerU 4.5.7 docvortex MiddleJson (`pages[].blocks[]`) and legacy
MinerU 2.x `pdf_info[].para_blocks[]` formats.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

import pymupdf as fitz

from app.config import settings
from app.models.ir import BBox
from app.parsers.base import ParserAdapter, RawBlock, RawBlockKind, RawParsedPage


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def _norm_bbox(raw_bbox: list[float] | tuple[float, ...] | None, page_w: float = 1000.0, page_h: float = 1000.0) -> BBox:
    if not raw_bbox or len(raw_bbox) < 4:
        return BBox(x0=0.05, y0=0.05, x1=0.95, y1=0.15)
    x0, y0, x1, y1 = [float(x) for x in raw_bbox[:4]]
    if max(x1, y1) <= 1.01:
        nx0, ny0, nx1, ny1 = x0, y0, x1, y1
    else:
        # Handle either PDF pt coordinates or 0..1000 coordinates
        pw = page_w if page_w > 0 else 1000.0
        ph = page_h if page_h > 0 else 1000.0
        if max(x1, y1) > max(pw, ph) * 1.05:
            pw = ph = 1000.0
        nx0, ny0, nx1, ny1 = x0 / pw, y0 / ph, x1 / pw, y1 / ph
    nx0, nx1 = sorted((_clamp01(nx0), _clamp01(nx1)))
    ny0, ny1 = sorted((_clamp01(ny0), _clamp01(ny1)))
    return BBox(x0=nx0, y0=ny0, x1=max(nx1, min(1.0, nx0 + 0.005)), y1=max(ny1, min(1.0, ny0 + 0.005)))


def _flatten_inline_content(content: Any) -> str:
    """Flatten MinerU 4.5 docvortex InlineSpan lists (preserving bold/italic/underline/sup/sub) or plain strings."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                itype = (item.get("type") or "").lower()
                val = item.get("content")
                styles = set(item.get("styles") or [])
                if itype == "equation_inline" and isinstance(val, str):
                    parts.append(f"${val.strip()}$")
                elif itype == "code_inline" and isinstance(val, str):
                    parts.append(val)
                elif isinstance(val, str):
                    seg = val
                    if "superscript" in styles and seg.strip():
                        seg = f"^{seg}^"
                    elif "subscript" in styles and seg.strip():
                        seg = f"~{seg}~"
                    if "underline" in styles and seg.strip():
                        seg = f"<u>{seg}</u>"
                    if "bold" in styles and seg.strip():
                        seg = f"**{seg}**"
                    elif "italic" in styles and seg.strip():
                        seg = f"*{seg}*"
                    parts.append(seg)
                elif isinstance(val, list):
                    parts.append(_flatten_inline_content(val))
        return "".join(parts).strip()
    if isinstance(content, dict):
        return _flatten_inline_content(content.get("content"))
    return str(content).strip()


def _parse_docvortex_block(blk: dict, pw: float, ph: float) -> list[RawBlock]:
    """Convert a MinerU 4.5.7 docvortex Block dict into one or more RawBlocks."""
    btype = (blk.get("type") or "text").lower()
    bbox = _norm_bbox(blk.get("bbox"), pw, ph)
    content = blk.get("content")

    if btype in ("doc_title", "paragraph_title", "title"):
        txt = _flatten_inline_content(content)
        return [RawBlock(kind="title", bbox=bbox, text=txt)] if txt else []

    if btype in ("header", "page_header"):
        txt = _flatten_inline_content(content)
        return [RawBlock(kind="header", bbox=bbox, text=txt)] if txt else []

    if btype in ("footer", "page_footer"):
        txt = _flatten_inline_content(content)
        return [RawBlock(kind="footer", bbox=bbox, text=txt)] if txt else []

    if btype == "page_number":
        txt = _flatten_inline_content(content)
        return [RawBlock(kind="page_number", bbox=bbox, text=txt)] if txt else []

    if btype in ("page_footnote", "footnote"):
        txt = _flatten_inline_content(content)
        return [RawBlock(kind="footnote", bbox=bbox, text=txt)] if txt else []

    if btype in ("equation", "equation_block", "interline_equation"):
        latex = _flatten_inline_content(content).strip("$").strip()
        return [RawBlock(kind="formula", bbox=bbox, text=latex, latex=latex)] if latex else []

    if btype == "table":
        html = ""
        captions: list[str] = []
        notes: list[str] = []
        if isinstance(content, list):
            for child in content:
                if not isinstance(child, dict):
                    continue
                ctype = (child.get("type") or "").lower()
                if ctype == "table_body":
                    html = str(child.get("content") or "")
                elif "caption" in ctype:
                    t = _flatten_inline_content(child.get("content"))
                    if t:
                        captions.append(t)
                elif "footnote" in ctype:
                    t = _flatten_inline_content(child.get("content"))
                    if t:
                        notes.append(t)
        elif isinstance(content, str):
            html = content
        return [RawBlock(kind="table", bbox=bbox, html=html, caption=" ".join(captions).strip(), notes=notes)]

    if btype in ("image", "chart"):
        captions = []
        notes = []
        body_bbox = bbox
        if isinstance(content, list):
            for child in content:
                if not isinstance(child, dict):
                    continue
                ctype = (child.get("type") or "").lower()
                if ctype in ("image_body", "chart_body") and child.get("bbox"):
                    body_bbox = _norm_bbox(child.get("bbox"), pw, ph)
                elif "caption" in ctype:
                    t = _flatten_inline_content(child.get("content"))
                    if t:
                        captions.append(t)
                elif "footnote" in ctype:
                    t = _flatten_inline_content(child.get("content"))
                    if t:
                        notes.append(t)
        return [RawBlock(kind="figure", bbox=body_bbox, caption=" ".join(captions).strip(), notes=notes)]

    if btype in ("code", "algorithm"):
        code_parts: list[str] = []
        if isinstance(content, list):
            for child in content:
                if isinstance(child, dict) and (child.get("type") or "").lower() in ("code_body", "algorithm_body"):
                    code_parts.append(_flatten_inline_content(child.get("content")))
        else:
            code_parts.append(_flatten_inline_content(content))
        txt = "\n".join(p for p in code_parts if p).strip()
        return [RawBlock(kind="code", bbox=bbox, text=txt)] if txt else []

    if btype in ("list", "index"):
        out: list[RawBlock] = []
        if isinstance(content, list):
            for child in content:
                if isinstance(child, dict):
                    out.extend(_parse_docvortex_block(child, pw, ph))
        return out

    txt = _flatten_inline_content(content)
    return [RawBlock(kind="text", bbox=bbox, text=txt)] if txt else []


def parse_mineru_middle_json(
    middle_json_path: Path,
    page_indices: list[int],
    page_dimensions: Optional[list[tuple[float, float]]] = None,
) -> list[RawParsedPage]:
    """Parse MinerU 4.5.7 docvortex MiddleJson (or legacy 2.x pdf_info) into RawParsedPages."""
    data = json.loads(middle_json_path.read_text(encoding="utf-8"))
    pages_out: list[RawParsedPage] = []

    # MinerU 4.5.7 docvortex MiddleJson format
    if isinstance(data, dict) and "pages" in data:
        for local_i, pinfo in enumerate(data.get("pages") or []):
            target_idx = page_indices[local_i] if local_i < len(page_indices) else int(pinfo.get("page_idx", local_i))
            pw, ph = (
                page_dimensions[local_i]
                if page_dimensions and local_i < len(page_dimensions)
                else (595.0, 842.0)
            )
            raw_blocks: list[RawBlock] = []
            for blk in pinfo.get("blocks") or []:
                if isinstance(blk, dict):
                    raw_blocks.extend(_parse_docvortex_block(blk, pw, ph))
            pages_out.append(RawParsedPage(page_index=target_idx, width=pw, height=ph, blocks=raw_blocks))
        return pages_out

    # Legacy MinerU 2.x pdf_info format fallback
    pdf_info = data.get("pdf_info", []) if isinstance(data, dict) else []
    for local_i, pinfo in enumerate(pdf_info):
        target_idx = page_indices[local_i] if local_i < len(page_indices) else local_i
        psize = pinfo.get("page_size") or [595.0, 842.0]
        pw, ph = float(psize[0]), float(psize[1])
        raw_blocks = []
        for blk in (pinfo.get("discarded_blocks") or []) + (pinfo.get("para_blocks") or []):
            if isinstance(blk, dict):
                raw_blocks.extend(_parse_docvortex_block(blk, pw, ph))
        pages_out.append(RawParsedPage(page_index=target_idx, width=pw, height=ph, blocks=raw_blocks))
    return pages_out


def images_to_lossless_pdf(image_paths: list[Path], out_pdf: Path) -> list[tuple[float, float]]:
    """Pack preprocessed PNG pages into a temporary batch PDF and return each page's PDF point size."""
    dims: list[tuple[float, float]] = []
    doc = fitz.open()
    for img_path in image_paths:
        img_doc = fitz.open(str(img_path))
        pdf_bytes = img_doc.convert_to_pdf()
        img_doc.close()
        page_pdf = fitz.open("pdf", pdf_bytes)
        rect = page_pdf[0].rect
        dims.append((float(rect.width), float(rect.height)))
        doc.insert_pdf(page_pdf)
        page_pdf.close()
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_pdf))
    doc.close()
    return dims


class MinerUAdapter(ParserAdapter):
    """MinerU 4.5.7 / 2.5 adapter running doc_analyze in a clean VRAM-reclaiming subprocess."""

    name = "mineru"

    def __init__(self, backend: Optional[str] = None, parse_mode: str = "ocr"):
        raw = (backend or settings.mineru_backend or "high").strip().lower()
        # Map legacy backend names smoothly to MinerU 4.5 effort tiers
        effort_map = {
            "vlm-transformers": "xhigh",
            "vlm": "xhigh",
            "pipeline": "high",
            "flash": "flash",
            "medium": "medium",
            "high": "high",
            "xhigh": "xhigh",
        }
        self.effort = effort_map.get(raw, "high")
        self.parse_mode = parse_mode

    def parse_pages(
        self,
        page_images: list[Path],
        work_dir: Path,
        page_indices: Optional[list[int]] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> list[RawParsedPage]:
        if not page_images:
            return []

        indices = page_indices if page_indices is not None else list(range(len(page_images)))
        work_dir.mkdir(parents=True, exist_ok=True)
        batch_pdf = work_dir / "batch_input.pdf"
        middle_json = work_dir / "batch_middle.json"

        dims = images_to_lossless_pdf(page_images, batch_pdf)

        runner_script = Path(__file__).resolve().parent / "mineru_runner.py"
        cmd = [
            sys.executable,
            str(runner_script),
            "--pdf",
            str(batch_pdf),
            "--out",
            str(middle_json),
            "--effort",
            self.effort,
            "--parse-mode",
            self.parse_mode,
        ]

        env = os.environ.copy()
        env["MINERU_HOME"] = str(settings.cache_root / "mineru")
        env["MINERU_MODEL_SOURCE"] = "modelscope"
        env["MINERU_MODEL__SOURCE"] = "modelscope"
        env["HF_HOME"] = str(settings.cache_root / "hf")
        env["MODELSCOPE_CACHE"] = str(settings.cache_root / "modelscope")
        env["TORCH_HOME"] = str(settings.cache_root / "torch")
        env["TEMP"] = str(settings.cache_root / "tmp")
        env["TMP"] = str(settings.cache_root / "tmp")
        for key in ("MINERU_HOME", "HF_HOME", "MODELSCOPE_CACHE", "TORCH_HOME", "TEMP"):
            Path(env[key]).mkdir(parents=True, exist_ok=True)

        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1800,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "")[-1800:]
            raise RuntimeError(f"MinerU runner failed (exit={proc.returncode}): {tail}")

        if not middle_json.exists():
            raise RuntimeError(f"MinerU finished without producing {middle_json}")

        parsed = parse_mineru_middle_json(middle_json, indices, page_dimensions=dims)
        if progress_cb:
            progress_cb(len(page_images), len(page_images))
        return parsed
