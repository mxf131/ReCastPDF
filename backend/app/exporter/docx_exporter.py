"""Editable Word (.docx) exporter from structured PageIR + StandardMeta."""

from __future__ import annotations

from pathlib import Path
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

from app.models.ir import BlockType, PageIR, PageLayoutMode, StandardMeta, TableData


ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def _set_cell_shading(cell, hex_color: str) -> None:
    color = hex_color.lstrip("#").upper()
    if len(color) != 6:
        return
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), color)
    tcPr.append(shd)


def _set_run_font(run, font_cn: str = "SimSun", font_en: str = "Times New Roman", size_pt: float = 10.5, bold: bool = False, italic: bool = False) -> None:
    run.font.name = font_en
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.italic = italic
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), font_cn)
    rFonts.set(qn("w:ascii"), font_en)
    rFonts.set(qn("w:hAnsi"), font_en)


def _add_table_to_doc(doc: Document, table_data: TableData) -> None:
    if table_data.caption:
        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r_cap = p_cap.add_run(table_data.caption)
        _set_run_font(r_cap, font_cn="SimHei", size_pt=9.5, bold=True)

    if not table_data.rows:
        return

    num_rows = len(table_data.rows)
    num_cols = max(sum(max(1, c.colspan) for c in row) for row in table_data.rows) or 1
    w_tbl = doc.add_table(rows=num_rows, cols=num_cols)
    w_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    try:
        w_tbl.style = "Table Grid"
    except Exception:
        pass

    occupied: set[tuple[int, int]] = set()
    for r_idx, row in enumerate(table_data.rows):
        c_idx = 0
        for cell in row:
            while (r_idx, c_idx) in occupied:
                c_idx += 1
            if c_idx >= num_cols:
                break
            r_span = max(1, min(cell.rowspan, num_rows - r_idx))
            c_span = max(1, min(cell.colspan, num_cols - c_idx))
            for dr in range(r_span):
                for dc in range(c_span):
                    occupied.add((r_idx + dr, c_idx + dc))

            target_cell = w_tbl.cell(r_idx, c_idx)
            if r_span > 1 or c_span > 1:
                end_cell = w_tbl.cell(r_idx + r_span - 1, c_idx + c_span - 1)
                target_cell.merge(end_cell)

            p = target_cell.paragraphs[0]
            p.alignment = ALIGN_MAP.get(cell.align, WD_ALIGN_PARAGRAPH.LEFT)
            cell_text = (
                f"{cell.diagonal_bottom_text} / {cell.diagonal_top_text}".strip(" /")
                if cell.diagonal_slash and (cell.diagonal_top_text or cell.diagonal_bottom_text)
                else cell.text
            )
            run = p.add_run(cell_text)
            _set_run_font(run, font_cn="SimSun", size_pt=cell.font_size_pt or 9.0, bold=bool(cell.is_header or cell.bold))
            if cell.bg_color_hex:
                _set_cell_shading(target_cell, cell.bg_color_hex)
            elif cell.is_header:
                _set_cell_shading(target_cell, "#F1F5F9")

            c_idx += c_span

    for note in table_data.notes:
        p_n = doc.add_paragraph()
        r_n = p_n.add_run(note)
        _set_run_font(r_n, font_cn="SimSun", size_pt=8.5)


def export_project_docx(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    output_docx_path: Path,
) -> dict:
    """Export full document PageIRs into a structured editable .docx file."""
    doc = Document()

    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = Mm(24)
    section.bottom_margin = Mm(20)
    section.left_margin = Mm(25)
    section.right_margin = Mm(20)

    if meta.standard_code:
        hdr = section.header
        hp = hdr.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hrun = hp.add_run(meta.standard_code)
        _set_run_font(hrun, font_cn="SimHei", size_pt=9.0, bold=True)

    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    heading_count = 0
    table_count = 0
    figure_count = 0

    for idx, page in enumerate(sorted_pages):
        if idx > 0:
            doc.add_page_break()

        if page.layout_mode == PageLayoutMode.COVER:
            if meta.ics_code or meta.ccs_code:
                p_top = doc.add_paragraph()
                r = p_top.add_run("\n".join(x for x in (meta.ics_code, meta.ccs_code) if x))
                _set_run_font(r, font_cn="SimHei", size_pt=10.5)
            if meta.banner_title:
                p_ban = doc.add_paragraph()
                p_ban.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p_ban.add_run(meta.banner_title)
                _set_run_font(r, font_cn="SimSun", size_pt=20.0, bold=True)
            if meta.standard_code:
                p_code = doc.add_paragraph()
                p_code.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                r = p_code.add_run(meta.standard_code)
                _set_run_font(r, font_cn="SimHei", size_pt=12.0, bold=True)
            if meta.title_cn:
                p_cn = doc.add_paragraph()
                p_cn.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p_cn.add_run(meta.title_cn)
                _set_run_font(r, font_cn="SimHei", size_pt=18.0, bold=True)
            if meta.title_en:
                p_en = doc.add_paragraph()
                p_en.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p_en.add_run(meta.title_en)
                _set_run_font(r, font_cn="SimSun", font_en="Times New Roman", size_pt=11.0, bold=True)
            if meta.issue_date or meta.implement_date:
                p_dt = doc.add_paragraph()
                p_dt.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p_dt.add_run(f"{meta.issue_date} 发布    {meta.implement_date} 实施".strip())
                _set_run_font(r, font_cn="SimHei", size_pt=10.5)
            if meta.issuing_body:
                p_org = doc.add_paragraph()
                p_org.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p_org.add_run(f"{meta.issuing_body}  发布")
                _set_run_font(r, font_cn="SimHei", size_pt=13.0, bold=True)
            continue

        for blk in sorted(page.blocks, key=lambda b: b.order):
            if blk.type == BlockType.HEADER_FOOTER:
                continue

            if blk.type == BlockType.HEADING:
                lvl = min(4, max(1, blk.heading_level or 1))
                h = doc.add_heading(level=lvl)
                if blk.style.align in ALIGN_MAP:
                    h.alignment = ALIGN_MAP[blk.style.align]
                run = h.add_run(blk.text)
                _set_run_font(run, font_cn="SimHei", size_pt=max(10.5, blk.style.font_size_pt), bold=True)
                heading_count += 1
            elif blk.type == BlockType.TABLE and blk.table:
                _add_table_to_doc(doc, blk.table)
                table_count += 1
            elif blk.type == BlockType.FIGURE and blk.figure:
                img_rel = blk.figure.image_path or blk.figure.raw_image_path
                img_abs = project_dir / img_rel if img_rel else None
                if img_abs and img_abs.exists():
                    p_img = doc.add_paragraph()
                    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    width_in = max(1.8, min(6.0, 6.2 * blk.figure.width_ratio))
                    p_img.add_run().add_picture(str(img_abs), width=Inches(width_in))
                    figure_count += 1
                if blk.figure.caption:
                    p_cap = doc.add_paragraph()
                    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    r = p_cap.add_run(blk.figure.caption)
                    _set_run_font(r, font_cn="SimHei", size_pt=9.5, bold=True)
            elif blk.type == BlockType.FORMULA:
                p_f = doc.add_paragraph()
                p_f.alignment = WD_ALIGN_PARAGRAPH.CENTER
                txt = f"{blk.text}    {blk.formula_number}".strip() if blk.formula_number else blk.text
                r = p_f.add_run(txt)
                _set_run_font(r, font_cn="SimSun", font_en="Cambria Math", size_pt=10.5, italic=True)
            elif blk.type == BlockType.CODE:
                p_c = doc.add_paragraph()
                r = p_c.add_run(blk.text)
                _set_run_font(r, font_cn="SimSun", font_en="Consolas", size_pt=9.0)
            elif blk.type == BlockType.TOC_ENTRY:
                p_t = doc.add_paragraph()
                r = p_t.add_run(f"{blk.text} ...... {blk.toc_page_ref or ''}".strip())
                _set_run_font(r, font_cn="SimSun", size_pt=10.5)
            else:
                p = doc.add_paragraph()
                p.alignment = ALIGN_MAP.get(blk.style.align, WD_ALIGN_PARAGRAPH.LEFT)
                run = p.add_run(blk.text)
                font_cn = "SimHei" if blk.style.font_slot.value == "heiti" else (
                    "FangSong" if blk.style.font_slot.value == "fangsong" else (
                        "KaiTi" if blk.style.font_slot.value == "kaiti" else "SimSun"
                    )
                )
                _set_run_font(
                    run,
                    font_cn=font_cn,
                    size_pt=blk.style.font_size_pt or 10.5,
                    bold=blk.style.bold,
                    italic=blk.style.italic,
                )
                if blk.style.color_hex and blk.style.color_hex.lower() != "#000000" and len(blk.style.color_hex) == 7:
                    try:
                        run.font.color.rgb = RGBColor.from_string(blk.style.color_hex[1:])
                    except Exception:
                        pass

    output_docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_docx_path))
    return {
        "output_path": str(output_docx_path),
        "pages": len(sorted_pages),
        "headings": heading_count,
        "tables": table_count,
        "figures": figure_count,
    }
