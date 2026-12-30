"""Dual-layer Searchable Scan PDF (Sandwich PDF) exporter.

Preserves 100% visual fidelity of the cleaned scanned page while overlaying an invisible,
coordinate-locked Unicode text layer (render_mode=3) and complete multi-level PDF bookmarks.
"""

from __future__ import annotations

from pathlib import Path
import pymupdf as fitz

from app.models.ir import BlockType, PageIR, StandardMeta


def export_sandwich_pdf(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    output_pdf_path: Path,
) -> dict:
    """Create a 1:1 dual-layer searchable PDF with invisible LineIR text and full TOC bookmarks."""
    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    doc = fitz.open()
    toc_entries: list[list] = []
    text_items_written = 0

    for idx, page_ir in enumerate(sorted_pages):
        w_pt = page_ir.page_width_mm * 72.0 / 25.4
        h_pt = page_ir.page_height_mm * 72.0 / 25.4
        pdf_page = doc.new_page(width=w_pt, height=h_pt)

        # Bottom visual layer: clean preprocessed scan image (fallback to raw)
        img_path = None
        for rel in (page_ir.clean_image_rel, page_ir.raw_image_rel):
            if rel and (project_dir / rel).exists():
                img_path = project_dir / rel
                break
        if img_path is not None:
            pdf_page.insert_image(fitz.Rect(0, 0, w_pt, h_pt), filename=str(img_path))

        # Top invisible searchable text layer (render_mode=3)
        for blk in sorted(page_ir.blocks, key=lambda b: b.order):
            if blk.type == BlockType.HEADING and blk.text.strip():
                lvl = min(4, max(1, blk.heading_level or 1))
                toc_entries.append([lvl, blk.text.strip(), idx + 1])

            if blk.lines:
                for ln in blk.lines:
                    txt = (ln.text or "").strip()
                    if not txt:
                        continue
                    x0 = ln.bbox.x0 * w_pt
                    y1 = ln.bbox.y1 * h_pt
                    lh_pt = max(6.0, min(28.0, ln.bbox.height * h_pt * 0.85))
                    try:
                        pdf_page.insert_text(
                            fitz.Point(x0, y1),
                            txt,
                            fontsize=lh_pt,
                            fontname="china-s",
                            render_mode=3,
                        )
                        text_items_written += 1
                    except Exception:
                        pass
            elif blk.type == BlockType.TABLE and blk.table and blk.table.rows:
                rows_txt = "\n".join(" ".join(c.text for c in r if c.text) for r in blk.table.rows)
                if rows_txt.strip():
                    rect = fitz.Rect(
                        blk.bbox.x0 * w_pt,
                        blk.bbox.y0 * h_pt,
                        blk.bbox.x1 * w_pt,
                        blk.bbox.y1 * h_pt,
                    )
                    try:
                        pdf_page.insert_textbox(rect, rows_txt, fontsize=8.5, fontname="china-s", render_mode=3)
                        text_items_written += 1
                    except Exception:
                        pass
            elif blk.text.strip() and blk.type not in (BlockType.FIGURE, BlockType.HEADER_FOOTER):
                rect = fitz.Rect(
                    blk.bbox.x0 * w_pt,
                    blk.bbox.y0 * h_pt,
                    blk.bbox.x1 * w_pt,
                    blk.bbox.y1 * h_pt,
                )
                try:
                    pdf_page.insert_textbox(rect, blk.text.strip(), fontsize=10.0, fontname="china-s", render_mode=3)
                    text_items_written += 1
                except Exception:
                    pass

    if toc_entries:
        # Ensure first bookmark starts at level 1 (PDF viewer requirement)
        toc_entries[0][0] = 1
        doc.set_toc(toc_entries)

    title = f"{meta.standard_code} {meta.title_cn}".strip() or "ReCastPDF Searchable Document"
    doc.set_metadata({"title": title, "creator": "ReCastPDF"})

    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_pdf_path), deflate=True)
    actual_pages = len(doc)
    doc.close()

    return {
        "output_path": str(output_pdf_path),
        "pages": actual_pages,
        "bookmarks": len(toc_entries),
        "text_items": text_items_written,
    }
