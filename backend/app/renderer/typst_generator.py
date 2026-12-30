"""Page-Centric IR -> Typst source generator supporting V1 GB/T flow & V2 Line-by-Line Facsimile."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.models.ir import (
    BlockIR,
    BlockType,
    BorderStyle,
    FontSlot,
    InlineSpanIR,
    LineIR,
    PageIR,
    PageLayoutMode,
    StandardMeta,
    TableData,
    TextStyle,
)
from app.services.font_manager import FontSlotMapping, font_manager


@dataclass(frozen=True)
class ConvergenceProfile:
    level: int
    font_size_pt: float
    leading_em: float
    par_gap_em: float
    block_gap_em: float
    table_inset_pt: float
    table_font_pt: float
    fig_scale: float


CONVERGENCE_LADDER: list[ConvergenceProfile] = [
    ConvergenceProfile(0, 10.5, 0.72, 0.55, 0.55, 4.0, 9.2, 1.00),
    ConvergenceProfile(1, 10.2, 0.62, 0.42, 0.42, 3.2, 8.9, 0.93),
    ConvergenceProfile(2, 9.8, 0.54, 0.34, 0.32, 2.6, 8.5, 0.85),
    ConvergenceProfile(3, 9.4, 0.46, 0.26, 0.24, 2.1, 8.1, 0.76),
    ConvergenceProfile(4, 9.0, 0.40, 0.18, 0.18, 1.7, 7.8, 0.68),
]


def escape_typst_string(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )


def escape_typst_content(s: str) -> str:
    out = s.replace("\r\n", "\n").replace("\r", "\n")
    special = r"\\#\[\]<>@\$_\*`~="
    out = re.sub(f"([{special}])", r"\\\1", out)
    out = out.replace("\n", " \\\n")
    return out


def format_inline_text_with_math(s: str, allow_inline_math: bool = True) -> str:
    if not allow_inline_math or "$" not in s:
        return escape_typst_content(s)

    parts = re.split(r"(\$[^$\n]{1,140}\$)", s)
    rendered: list[str] = []
    for part in parts:
        if len(part) >= 3 and part.startswith("$") and part.endswith("$"):
            inner = part[1:-1].strip()
            if inner:
                rendered.append(f'#mi("{escape_typst_string(inner)}")')
            else:
                rendered.append(escape_typst_content(part))
        else:
            rendered.append(escape_typst_content(part))
    return "".join(rendered)


def _typst_font_tuple(fonts: list[str]) -> str:
    return "(" + ", ".join(f'"{escape_typst_string(f)}"' for f in fonts) + ",)"


def _typst_color(hex_color: Optional[str]) -> str:
    c = (hex_color or "#000000").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        return f'rgb("{c}")'
    return "black"


def _border_to_typst(b: BorderStyle) -> str:
    if b == "none":
        return "none"
    if b == "thick":
        return "1.2pt + black"
    if b == "dashed":
        return '(paint: luma(60), thickness: 0.45pt, dash: "dashed")'
    return "0.45pt + luma(60)"


def _is_logical_odd_page(page: PageIR) -> bool:
    """Determine true odd/even page parity from display_page_num (Roman I/III or Arabic 1/3 -> odd/right)."""
    pnum = (page.display_page_num or "").strip().upper()
    if pnum.isdigit():
        return (int(pnum) % 2) == 1
    roman_vals = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
                  "Ⅰ": 1, "Ⅱ": 2, "Ⅲ": 3, "Ⅳ": 4, "Ⅴ": 5, "Ⅵ": 6, "Ⅶ": 7, "Ⅷ": 8, "Ⅸ": 9, "Ⅹ": 10}
    if pnum in roman_vals:
        return (roman_vals[pnum] % 2) == 1
    # Cover is page_index=0; page_index=1 (Foreword I / Page 1) is an ODD right-hand page
    return (page.page_index % 2) == 1


def _render_styled_spans(
    spans: list[InlineSpanIR],
    base_style: TextStyle,
    slot_mapping: FontSlotMapping,
    allow_inline_math: bool = True,
) -> str:
    """Render mixed CJK/Latin spans & atomic inline MiTeX math with per-span styles."""
    cn_tuple = _typst_font_tuple(
        font_manager.resolve_typst_font_chain(
            base_style.font_slot, base_style.custom_font_family, slot_mapping, is_latin_span=False
        )
    )
    lat_tuple = _typst_font_tuple(
        font_manager.resolve_typst_font_chain(
            base_style.font_slot, base_style.custom_font_family, slot_mapping, is_latin_span=True
        )
    )

    parts: list[str] = []
    for sp in spans:
        if not sp.text:
            continue
        if sp.is_math:
            if allow_inline_math:
                parts.append(f'#mi("{escape_typst_string(sp.text)}")')
            else:
                parts.append(escape_typst_content(sp.text))
            continue

        inner = format_inline_text_with_math(sp.text, allow_inline_math=allow_inline_math)
        font_expr = lat_tuple if sp.is_latin else cn_tuple
        use_bold = base_style.bold if sp.bold is None else sp.bold
        use_italic = base_style.italic if sp.italic is None else sp.italic
        use_underline = base_style.underline if sp.underline is None else sp.underline
        color_expr = _typst_color(sp.color_hex or base_style.color_hex)

        attrs = [f"font: {font_expr}", f"fill: {color_expr}"]
        if use_bold:
            attrs.append('weight: "bold"')
        if use_italic:
            attrs.append('style: "italic"')
        if base_style.tracking_em != 0.0:
            attrs.append(f"tracking: {base_style.tracking_em:.3f}em")

        frag = f"#text({', '.join(attrs)})[{inner}]"
        if use_underline:
            frag = f"#underline[{frag}]"
        if sp.superscript:
            frag = f"#super[{frag}]"
        elif sp.subscript:
            frag = f"#sub[{frag}]"
        parts.append(frag)

    return "".join(parts)


def _compute_table_col_count(table: TableData) -> int:
    if not table.rows:
        return 1
    return max(sum(c.colspan for c in row) for row in table.rows) or 1


def _render_table_typst(
    table: TableData,
    profile: ConvergenceProfile,
    project_dir: Path,
    slot_mapping: FontSlotMapping,
    allow_inline_math: bool = True,
    exact_width_mm: Optional[float] = None,
    use_cell_borders: bool = False,
) -> str:
    # Fallback image/SVG toggle for extremely complex irregular tables
    if table.render_as_figure and table.fallback_figure is not None:
        fig = table.fallback_figure
        chosen = fig.svg_path if (fig.render_mode == "svg" and fig.svg_path and (project_dir / fig.svg_path).exists()) else fig.image_path
        if chosen and (project_dir / chosen).exists():
            tpath = "/" + chosen.lstrip("/")
            w_expr = f"{exact_width_mm:.2f}mm" if exact_width_mm else "95%"
            return f'#image("{escape_typst_string(tpath)}", width: {w_expr}, height: auto, fit: "contain")'

    col_count = _compute_table_col_count(table)
    lines: list[str] = []
    if exact_width_mm is None:
        lines.append(f"#block(above: {profile.block_gap_em:.2f}em, below: {profile.block_gap_em:.2f}em, width: 100%)[")
    else:
        lines.append(f"#box(width: {exact_width_mm:.2f}mm)[")

    hei_tuple = _typst_font_tuple(font_manager.resolve_typst_font_chain(TextStyle().font_slot.HEITI, None, slot_mapping))
    body_tuple = _typst_font_tuple(font_manager.resolve_typst_font_chain(TextStyle().font_slot.SONGTI, None, slot_mapping))

    if table.caption:
        lines.append("  #align(center)[")
        lines.append(
            f'    #text(font: {hei_tuple}, size: {profile.table_font_pt + 0.3:.1f}pt, weight: "bold")[{escape_typst_content(table.caption)}]'
        )
        lines.append("  ]")
        if use_cell_borders and table.grid_top_offset_mm is not None and table.grid_top_offset_mm > 4.5:
            # Anchor table grid to exact original scan y-offset below caption (~3.6mm caption line height)
            gap_mm = max(0.8, min(14.0, table.grid_top_offset_mm - 3.6))
            lines.append(f"  #v({gap_mm:.2f}mm)")
        else:
            lines.append("  #v(2.5pt)")

    if table.rows:
        # Use measured column widths when available
        if table.col_widths and len(table.col_widths) == col_count and sum(table.col_widths) > 0:
            if exact_width_mm is not None:
                total_w = sum(table.col_widths)
                cols_spec = ", ".join(f"{(cw / total_w) * exact_width_mm:.2f}mm" for cw in table.col_widths)
            else:
                cols_spec = ", ".join(f"{cw:.4f}fr" for cw in table.col_widths)
        else:
            cols_spec = ", ".join(["1fr"] * col_count)

        rows_spec = ""
        if use_cell_borders and table.row_heights_mm and len(table.row_heights_mm) == len(table.rows):
            # Use measured row height as minimum height while allowing auto expansion if edited text grows
            rows_spec = "    rows: (" + ", ".join(f"auto" if h < 4.0 else f"{max(4.5, h):.2f}mm" for h in table.row_heights_mm) + "),"

        last_row_idx = len(table.rows) - 1
        default_stroke = (
            f"(x, y) => (top: if y == 0 {{ 1.2pt + black }} else {{ 0.45pt + luma(80) }}, "
            f"bottom: if y == {last_row_idx} {{ 1.2pt + black }} else {{ 0.45pt + luma(80) }}, "
            "left: 0.45pt + luma(90), right: 0.45pt + luma(90))"
            if table.style == "grid"
            else f"(x, y) => (top: if y == 0 {{ 1.2pt + black }} else {{ none }}, "
            f"bottom: if y == 0 {{ 0.75pt + black }} else if y == {last_row_idx} {{ 1.2pt + black }} else {{ 0.4pt + luma(140) }}, "
            "left: none, right: none)"
        )

        lines.append(f"  #set text(font: {body_tuple}, size: {profile.table_font_pt:.1f}pt)")
        lines.append("  #set par(first-line-indent: 0pt, leading: 0.48em)")
        lines.append("  #table(")
        lines.append(f"    columns: ({cols_spec}),")
        if rows_spec:
            lines.append(rows_spec)
        lines.append(f"    inset: {profile.table_inset_pt:.1f}pt,")
        lines.append(f"    stroke: {default_stroke},")

        for row in table.rows:
            for cell in row:
                cell_attrs = [
                    f"rowspan: {cell.rowspan}",
                    f"colspan: {cell.colspan}",
                    f"align: {cell.align} + {cell.valign}",
                ]
                if cell.bg_color_hex:
                    cell_attrs.append(f'fill: {_typst_color(cell.bg_color_hex)}')
                if use_cell_borders:
                    cell_stroke = (
                        f"(top: {_border_to_typst(cell.border_top)}, "
                        f"bottom: {_border_to_typst(cell.border_bottom)}, "
                        f"left: {_border_to_typst(cell.border_left)}, "
                        f"right: {_border_to_typst(cell.border_right)})"
                    )
                    cell_attrs.append(f"stroke: {cell_stroke}")

                if cell.diagonal_slash:
                    cell_attrs.append("inset: 0pt")
                    cell_body = (
                        f'#facsimile-diagonal-cell('
                        f'[{escape_typst_content(cell.diagonal_top_text)}], '
                        f'[{escape_typst_content(cell.diagonal_bottom_text)}], '
                        f'font-size: {max(7.2, profile.table_font_pt - 0.8):.1f}pt, '
                        f'font-family: {body_tuple})'
                    )
                else:
                    cell_txt = format_inline_text_with_math(cell.text, allow_inline_math=allow_inline_math)
                    if cell.is_header or cell.bold:
                        cell_txt = f"#strong[{cell_txt}]"
                    if cell.font_size_pt:
                        cell_txt = f"#text(size: {cell.font_size_pt:.1f}pt)[{cell_txt}]"
                    cell_body = cell_txt

                lines.append(f"    table.cell({', '.join(cell_attrs)})[{cell_body}],")
        lines.append("  )")
    elif table.html:
        lines.append(f'  #gb-code("{escape_typst_string(table.html[:600])}", font-size: 8pt)')

    for note in table.notes:
        lines.append("  #v(2pt)")
        lines.append(
            f"  #text(font: {body_tuple}, size: {max(7.6, profile.table_font_pt - 0.6):.1f}pt)[{escape_typst_content(note)}]"
        )

    lines.append("]")
    return "\n".join(lines)


def _render_facsimile_page_body(
    page: PageIR,
    meta: StandardMeta,
    project_dir: Path,
    profile: ConvergenceProfile,
    slot_mapping: FontSlotMapping,
    fallback_formula_ids: set[str],
    allow_inline_math: bool = True,
    outlined_headings: bool = True,
) -> str:
    """Render a V2 Line-by-Line Facsimile page on exact (0..W_mm, 0..H_mm) coordinates."""
    W = page.page_width_mm
    H = page.page_height_mm
    scale_mul = page.custom_scale or 1.0
    is_odd = _is_logical_odd_page(page)

    lines: list[str] = [
        "#set page(",
        f"  width: {W:.2f}mm,",
        f"  height: {H:.2f}mm,",
        "  margin: 0mm,",
        "  header: none,",
        "  footer: none,",
        ")",
        '#set text(font: gbt-body-font, size: 10.5pt, lang: "zh")',
        "#set par(first-line-indent: 0pt, leading: 0.55em)",
    ]

    # 1. Running header & footer locked to exact original scan coordinates when detected
    if page.show_header_footer:
        std_code = escape_typst_string(meta.standard_code)
        pnum = escape_typst_string(page.display_page_num or str(page.page_index + 1))
        odd_b = "true" if is_odd else "false"

        hf_blocks = [b for b in page.blocks if b.type == BlockType.HEADER_FOOTER]
        top_hf = next((b for b in hf_blocks if b.bbox.y0 < 0.16), None)
        bot_hf = next((b for b in hf_blocks if b.bbox.y0 > 0.84), None)

        if top_hf is not None or bot_hf is not None:
            if std_code:
                if top_hf is not None:
                    hx_mm = top_hf.bbox.x0 * W
                    hy_mm = top_hf.bbox.y0 * H
                    hw_mm = max(25.0, top_hf.bbox.width * W + 4.0)
                    h_align = "right" if is_odd else "left"
                    # For right-aligned odd header, anchor right edge x1 to original scan right edge
                    if is_odd:
                        hx_mm = max(0.0, top_hf.bbox.x1 * W - hw_mm)
                    lines.append(
                        f'#place(top + left, dx: {hx_mm:.2f}mm, dy: {hy_mm:.2f}mm)['
                        f'#box(width: {hw_mm:.2f}mm)[#align({h_align})[#text(font: gbt-hei-font, size: 9pt, fill: luma(20))[#strong[{escape_typst_content(meta.standard_code)}]]]]]'
                    )
                else:
                    lines.append(f'#place-facsimile-header-footer({W:.2f}mm, {H:.2f}mm, "{std_code}", "", {odd_b})')
            if pnum:
                if bot_hf is not None:
                    fx_mm = bot_hf.bbox.x0 * W
                    fy_mm = bot_hf.bbox.y0 * H
                    fw_mm = max(12.0, bot_hf.bbox.width * W + 6.0)
                    f_align = "right" if is_odd else "left"
                    if is_odd:
                        fx_mm = max(0.0, bot_hf.bbox.x1 * W - fw_mm)
                    lines.append(
                        f'#place(top + left, dx: {fx_mm:.2f}mm, dy: {fy_mm:.2f}mm)['
                        f'#box(width: {fw_mm:.2f}mm)[#align({f_align})[#text(font: gbt-body-font, size: 9pt, fill: luma(25))[{escape_typst_content(page.display_page_num or str(page.page_index + 1))}]]]]'
                    )
                else:
                    lines.append(f'#place-facsimile-header-footer({W:.2f}mm, {H:.2f}mm, "", "{pnum}", {odd_b})')
        else:
            lines.append(f'#place-facsimile-header-footer({W:.2f}mm, {H:.2f}mm, "{std_code}", "{pnum}", {odd_b})')

    # 2. Non-table decorative vector graphics (drawn underneath text)
    for g in page.graphics:
        gx = g.bbox.x0 * W
        gy = g.bbox.y0 * H
        gw = max(1.0, g.bbox.width * W)
        gh = max(0.5, g.bbox.height * H)
        if g.kind == "hline":
            lines.append(
                f"#facsimile-graphic-hline({gx:.2f}mm, {gy:.2f}mm, {gw:.2f}mm, "
                f"stroke-pt: {g.stroke_pt:.2f}pt, stroke-color: {_typst_color(g.stroke_color)})"
            )
        elif g.kind == "rect":
            fill_expr = _typst_color(g.fill_color) if g.fill_color else "none"
            lines.append(
                f"#facsimile-graphic-rect({gx:.2f}mm, {gy:.2f}mm, {gw:.2f}mm, {gh:.2f}mm, "
                f"stroke-pt: {g.stroke_pt:.2f}pt, stroke-color: {_typst_color(g.stroke_color)}, fill-color: {fill_expr})"
            )

    # 3. Render every block in exact original geometry
    for blk in sorted(page.blocks, key=lambda b: b.order):
        if blk.type == BlockType.HEADER_FOOTER:
            continue

        bx_mm = blk.bbox.x0 * W
        by_mm = blk.bbox.y0 * H
        bw_mm = max(8.0, blk.bbox.width * W)
        bh_mm = max(4.0, blk.bbox.height * H)

        if blk.type == BlockType.TABLE and blk.table is not None:
            # Place table at exact original coordinates with measured column widths & row heights
            tbl_code = _render_table_typst(
                table=blk.table,
                profile=profile,
                project_dir=project_dir,
                slot_mapping=slot_mapping,
                allow_inline_math=allow_inline_math,
                exact_width_mm=bw_mm,
                use_cell_borders=True,
            )
            # Place table cleanly at its detected bbox top (do NOT shove upward into preceding paragraphs!)
            lines.append(f"#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)[\n{tbl_code}\n]")
            continue

        if blk.type == BlockType.FIGURE and blk.figure is not None:
            fig = blk.figure
            chosen = fig.image_path
            if fig.render_mode == "svg" and fig.svg_path and (project_dir / fig.svg_path).exists():
                chosen = fig.svg_path
            elif fig.render_mode == "raw_png" and fig.raw_image_path and (project_dir / fig.raw_image_path).exists():
                chosen = fig.raw_image_path
            if chosen and (project_dir / chosen).exists():
                tpath = "/" + chosen.lstrip("/")
                lines.append(
                    f'#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)['
                    f'#box(width: {bw_mm:.2f}mm)['
                    f'#align(center)[#image("{escape_typst_string(tpath)}", width: {bw_mm:.2f}mm, height: {bh_mm:.2f}mm, fit: "contain")]'
                    + (
                        f'#v(2pt)#align(center)[#text(font: gbt-hei-font, size: 9pt, weight: "bold")[{escape_typst_content(fig.caption)}]]'
                        if fig.caption
                        else ""
                    )
                    + "]]"
                )
            continue

        if blk.type == BlockType.FORMULA:
            use_fb = blk.id in fallback_formula_ids
            f_body = (
                f'#box(fill: luma(246), inset: 3pt, text(font: gbt-code-font, size: 9pt, "{escape_typst_string(blk.text)}"))'
                if use_fb
                else f'#mitex("{escape_typst_string(blk.text)}")'
            )
            if blk.formula_number:
                # Full printable width grid so formula stays centered and (B.1) aligns neatly on right with dot leader
                num_esc = escape_typst_content(blk.formula_number)
                lines.append(
                    f"#place(top + left, dx: 20mm, dy: {by_mm:.2f}mm)["
                    f"#box(width: {W - 40.0:.2f}mm)["
                    f"#grid(columns: (1fr, auto, 1fr), align: (left, center + horizon, right + horizon), "
                    f"[], [{f_body}], [#box(width: 75%, repeat[.]) #text(size: 10pt)[{num_esc}]])]]"
                )
            else:
                lines.append(
                    f"#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)["
                    f"#box(width: {bw_mm:.2f}mm)[#align(center)[{f_body}]]]"
                )
            continue

        # Text-bearing blocks: Line-Locked vs Block-Flow
        if blk.type == BlockType.HEADING and outlined_headings:
            lvl = blk.heading_level or 1
            # Register native clickable PDF bookmark at the exact heading coordinate with clean text
            lines.append(
                f"#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)"
                f"[#{{ show heading: it => []; heading(level: {lvl}, outlined: true)[{escape_typst_content(blk.text)}] }}]"
            )

        # Vertical rotated single-line text block (e.g. back-cover spine code "YY/T 1856—2023")
        is_vertical_spine = (
            blk.type in (BlockType.PARAGRAPH, BlockType.HEADING)
            and bh_mm > bw_mm * 2.2
            and bw_mm < 15.0
            and len(blk.text.strip()) <= 36
            and "\n" not in blk.text.strip()
        )
        if is_vertical_spine:
            st = blk.style
            fsize = max(8.5, min(14.0, (bw_mm * 2.8346) * 0.65)) * scale_mul
            lat_tuple = _typst_font_tuple(
                font_manager.resolve_typst_font_chain(st.font_slot, st.custom_font_family, slot_mapping, True)
            )
            inner_v = escape_typst_content(blk.text.strip())
            lines.append(
                f"#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)["
                f"#box(width: {bw_mm:.2f}mm, height: {bh_mm:.2f}mm)["
                f"#align(center + horizon)[#rotate(-90deg, reflow: true)["
                f'#text(font: {lat_tuple}, size: {fsize:.2f}pt, weight: "bold", fill: {_typst_color(st.color_hex)})[{inner_v}]]]]]'
            )
            continue

        if blk.render_flow == "line_locked" and blk.lines:
            for l_idx, ln in enumerate(blk.lines):
                lx_mm = ln.bbox.x0 * W
                ly_mm = ln.bbox.y0 * H
                lw_mm = max(6.0, ln.bbox.width * W)
                fsize = max(5.0, ln.style.font_size_pt * scale_mul)

                spans = ln.spans or [InlineSpanIR(text=ln.text)]
                styled_inner = _render_styled_spans(spans, ln.style, slot_mapping, allow_inline_math=allow_inline_math)
                line_body = f"#text(size: {fsize:.2f}pt)[{styled_inner}]"

                n_gaps = max(1, len(ln.text.strip()) - 1)
                lines.append(
                    f'#facsimile-line({lx_mm:.2f}mm, {ly_mm:.2f}mm, {lw_mm:.2f}mm, '
                    f'align-mode: "{ln.style.align}", n-gaps: {n_gaps})[{line_body}]'
                )
        else:
            # Block-Flow inside original block bounding box (e.g., after major manual edits)
            st = blk.style
            fsize = max(5.0, st.font_size_pt * scale_mul)
            lead = page.custom_leading or st.leading_em
            cn_tuple = _typst_font_tuple(
                font_manager.resolve_typst_font_chain(st.font_slot, st.custom_font_family, slot_mapping, False)
            )
            attrs = [f"font: {cn_tuple}", f"size: {fsize:.2f}pt", f"fill: {_typst_color(st.color_hex)}"]
            if st.bold:
                attrs.append('weight: "bold"')
            if st.italic:
                attrs.append('style: "italic"')

            inner_txt = format_inline_text_with_math(blk.text, allow_inline_math=allow_inline_math)
            justify_b = "true" if st.align == "justify" else "false"
            align_wrap = f"#align({st.align})[{inner_txt}]" if st.align in ("center", "right") else inner_txt
            lines.append(
                f"#place(top + left, dx: {bx_mm:.2f}mm, dy: {by_mm:.2f}mm)["
                f"#box(width: {bw_mm:.2f}mm)["
                f"#set text({', '.join(attrs)}); "
                f"#set par(leading: {lead:.2f}em, justify: {justify_b}, first-line-indent: 0pt); "
                f"{align_wrap}]]"
            )

    # Ensure page has minimal content so Typst always emits the physical page
    lines.append("#v(1pt)")
    return "\n".join(lines)


def _render_block_typst(
    blk: BlockIR,
    profile: ConvergenceProfile,
    project_dir: Path,
    slot_mapping: FontSlotMapping,
    fallback_formula_ids: set[str],
    allow_inline_math: bool = True,
    outlined_headings: bool = True,
) -> str:
    if blk.type == BlockType.HEADER_FOOTER:
        return ""

    if blk.type == BlockType.HEADING:
        lvl = blk.heading_level or 1
        compact = blk.text.replace(" ", "")
        centered = compact in {"目次", "目录", "前言", "引言", "参考文献", "索引"} or compact.startswith("附录")
        return (
            f"#gb-heading(level: {lvl}, centered: {'true' if centered else 'false'}, "
            f"outlined: {'true' if outlined_headings else 'false'}, "
            f"font-size: {profile.font_size_pt:.1f}pt, gap: {profile.block_gap_em:.2f}em)"
            f"[{escape_typst_content(blk.text)}]"
        )

    if blk.type == BlockType.TOC_ENTRY:
        return (
            f'#gb-toc-entry([{escape_typst_content(blk.text)}], '
            f'[{escape_typst_content(blk.toc_page_ref or "")}], font-size: {profile.font_size_pt:.1f}pt)'
        )

    if blk.type == BlockType.PARAGRAPH:
        t = blk.text.strip()
        no_indent = bool(re.match(r"^(?:[a-z]\)|[0-9]+\)|—|-|•|注\s*\d*[:：]|式中[:：])", t))
        indent_val = "0pt" if no_indent else "2em"
        content = format_inline_text_with_math(t, allow_inline_math=allow_inline_math)
        return f"#gb-paragraph(indent: {indent_val}, gap: {profile.par_gap_em:.2f}em)[{content}]"

    if blk.type == BlockType.FORMULA:
        use_fb = blk.id in fallback_formula_ids
        return (
            f'#gb-formula("{escape_typst_string(blk.text)}", '
            f'number: "{escape_typst_string(blk.formula_number or "")}", '
            f'gap: {profile.block_gap_em:.2f}em, fallback: {"true" if use_fb else "false"})'
        )

    if blk.type == BlockType.TABLE and blk.table is not None:
        return _render_table_typst(
            blk.table, profile, project_dir, slot_mapping, allow_inline_math=allow_inline_math
        )

    if blk.type == BlockType.FIGURE and blk.figure is not None:
        fig = blk.figure
        chosen_rel = fig.image_path
        if fig.render_mode == "svg" and fig.svg_path and (project_dir / fig.svg_path).exists():
            chosen_rel = fig.svg_path
        elif fig.render_mode == "raw_png" and fig.raw_image_path and (project_dir / fig.raw_image_path).exists():
            chosen_rel = fig.raw_image_path
        if not chosen_rel or not (project_dir / chosen_rel).exists():
            return f"#gb-paragraph(indent: 0pt)[#emph[\\[插图缺失: {escape_typst_content(fig.caption or blk.id)}\\] ]]"

        typst_img_path = "/" + chosen_rel.lstrip("/")
        w_pct = max(25.0, min(96.0, fig.width_ratio * 100.0 * profile.fig_scale))
        return (
            f'#gb-figure("{escape_typst_string(typst_img_path)}", '
            f'width-pct: {w_pct:.1f}%, '
            f'caption: "{escape_typst_string(fig.caption)}", '
            f'font-size: {max(8.2, profile.table_font_pt):.1f}pt, '
            f'gap: {profile.block_gap_em:.2f}em)'
        )

    if blk.type == BlockType.CODE:
        return (
            f'#gb-code("{escape_typst_string(blk.text)}", '
            f'font-size: {max(7.6, profile.font_size_pt - 1.6):.1f}pt, '
            f'gap: {profile.block_gap_em:.2f}em)'
        )

    if blk.type == BlockType.FOOTNOTE:
        return f"#gb-footnote(font-size: {max(7.8, profile.font_size_pt - 1.6):.1f}pt)[{escape_typst_content(blk.text)}]"

    return f"#gb-paragraph(indent: 0pt)[{escape_typst_content(blk.text)}]"


def _render_anchored_page_body(
    page: PageIR,
    profile: ConvergenceProfile,
    project_dir: Path,
    slot_mapping: FontSlotMapping,
    fallback_formula_ids: set[str],
    allow_inline_math: bool = True,
) -> str:
    lines = ["#box(width: 100%, height: 246mm, clip: true)[", "  #set par(first-line-indent: 0pt)"]
    for blk in sorted(page.blocks, key=lambda b: b.order):
        if blk.type == BlockType.HEADER_FOOTER:
            continue
        dx_mm = blk.bbox.x0 * 165.0
        dy_mm = blk.bbox.y0 * 246.0
        w_mm = max(18.0, blk.bbox.width * 165.0)
        inner = _render_block_typst(
            blk, profile, project_dir, slot_mapping, fallback_formula_ids, allow_inline_math, True
        )
        if not inner:
            continue
        lines.append(f"  #place(top + left, dx: {dx_mm:.2f}mm, dy: {dy_mm:.2f}mm)[#box(width: {w_mm:.2f}mm)[{inner}]]")
    lines.append("]")
    return "\n".join(lines)


def generate_page_fragment(
    page: PageIR,
    meta: StandardMeta,
    project_dir: Path,
    profile: ConvergenceProfile,
    slot_mapping: Optional[FontSlotMapping] = None,
    fallback_formula_ids: Optional[set[str]] = None,
    allow_inline_math: bool = True,
    outlined_headings: bool = True,
    force_fit_scale: Optional[float] = None,
) -> str:
    fb_ids = fallback_formula_ids or set()
    mapping = slot_mapping or FontSlotMapping()

    if page.layout_mode == PageLayoutMode.FACSIMILE:
        return _render_facsimile_page_body(
            page=page,
            meta=meta,
            project_dir=project_dir,
            profile=profile,
            slot_mapping=mapping,
            fallback_formula_ids=fb_ids,
            allow_inline_math=allow_inline_math,
            outlined_headings=outlined_headings,
        )

    is_odd = _is_logical_odd_page(page)
    font_size = profile.font_size_pt * (page.custom_scale or 1.0)
    leading = page.custom_leading or profile.leading_em

    if page.show_header_footer and page.layout_mode != PageLayoutMode.COVER:
        std_code = escape_typst_string(meta.standard_code)
        pnum = escape_typst_string(page.display_page_num or str(page.page_index + 1))
        odd_bool = "true" if is_odd else "false"
        header_expr = f'make-gbt-header("{std_code}", "{pnum}", {odd_bool})'
        footer_expr = f'make-gbt-footer("{pnum}", {odd_bool})'
        margin_expr = "(top: 24mm, bottom: 20mm, inside: 25mm, outside: 20mm)"
    else:
        header_expr = "none"
        footer_expr = "none"
        margin_expr = "(top: 20mm, bottom: 20mm, left: 22mm, right: 22mm)"

    lines: list[str] = [
        "#set page(",
        f"  width: {page.page_width_mm:.2f}mm,",
        f"  height: {page.page_height_mm:.2f}mm,",
        f"  margin: {margin_expr},",
        f"  header: {header_expr},",
        f"  footer: {footer_expr},",
        ")",
        f'#set text(font: gbt-body-font, size: {font_size:.2f}pt, lang: "zh")',
        f"#set par(leading: {leading:.2f}em, justify: true)",
    ]

    if page.layout_mode == PageLayoutMode.COVER:
        emblem = re.split(r"[/\s]", meta.standard_kind.strip())[0].upper() if meta.standard_kind else ""
        # Preserve multi-line breaks in cover title (convert \n or main-title/subtitle space into Typst line break)
        raw_title_cn = meta.title_cn.strip()
        if "\n" not in raw_title_cn and len(raw_title_cn) >= 14 and " " in raw_title_cn:
            raw_title_cn = re.sub(r"\s+", "\n", raw_title_cn, count=1)
        title_cn_typ = escape_typst_content(raw_title_cn)
        lines.append(
            f'#render-standard-cover(\n'
            f'  ics: "{escape_typst_string(meta.ics_code)}",\n'
            f'  ccs: "{escape_typst_string(meta.ccs_code)}",\n'
            f'  emblem: "{escape_typst_string(emblem)}",\n'
            f'  banner: "{escape_typst_string(meta.banner_title)}",\n'
            f'  std-code: "{escape_typst_string(meta.standard_code)}",\n'
            f'  replaces: "{escape_typst_string(meta.replaces_code)}",\n'
            f'  title-cn: [{title_cn_typ}],\n'
            f'  title-en: "{escape_typst_string(meta.title_en)}",\n'
            f'  issue-date: "{escape_typst_string(meta.issue_date)}",\n'
            f'  implement-date: "{escape_typst_string(meta.implement_date)}",\n'
            f'  issuing-body: "{escape_typst_string(meta.issuing_body)}",\n'
            f")"
        )
        return "\n".join(lines)

    if page.layout_mode == PageLayoutMode.ANCHORED:
        body_code = _render_anchored_page_body(page, profile, project_dir, mapping, fb_ids, allow_inline_math)
    else:
        block_codes = []
        for blk in sorted(page.blocks, key=lambda b: b.order):
            snippet = _render_block_typst(
                blk, profile, project_dir, mapping, fb_ids, allow_inline_math, outlined_headings
            )
            if snippet:
                block_codes.append(snippet)
        body_code = "\n".join(block_codes) if block_codes else "#v(1pt)"

    if force_fit_scale is not None and force_fit_scale < 0.999:
        pct = max(45.0, min(99.0, force_fit_scale * 100.0))
        lines.append(f"#scale(x: {pct:.1f}%, y: {pct:.1f}%, origin: top + left, reflow: true)[")
        lines.append(body_code)
        lines.append("]")
    else:
        lines.append(body_code)

    return "\n".join(lines)


def load_base_template_text(slot_mapping: Optional[FontSlotMapping] = None) -> str:
    tpl_path = Path(__file__).resolve().parent / "templates" / "gbt_base.typ"
    text = tpl_path.read_text(encoding="utf-8")
    if slot_mapping is not None:
        body_chain = _typst_font_tuple(font_manager.resolve_typst_font_chain(FontSlot.SONGTI, None, slot_mapping, False))
        hei_chain = _typst_font_tuple(font_manager.resolve_typst_font_chain(FontSlot.HEITI, None, slot_mapping, False))
        code_chain = _typst_font_tuple(font_manager.resolve_typst_font_chain(FontSlot.MONO, None, slot_mapping, True))
        text = re.sub(r"^#let gbt-body-font\s*=.*$", f"#let gbt-body-font = {body_chain}", text, count=1, flags=re.MULTILINE)
        text = re.sub(r"^#let gbt-hei-font\s*=.*$", f"#let gbt-hei-font = {hei_chain}", text, count=1, flags=re.MULTILINE)
        text = re.sub(r"^#let gbt-code-font\s*=.*$", f"#let gbt-code-font = {code_chain}", text, count=1, flags=re.MULTILINE)
    return text


def generate_single_page_document(
    page: PageIR,
    meta: StandardMeta,
    project_dir: Path,
    profile: ConvergenceProfile,
    slot_mapping: Optional[FontSlotMapping] = None,
    fallback_formula_ids: Optional[set[str]] = None,
    allow_inline_math: bool = True,
    force_fit_scale: Optional[float] = None,
) -> str:
    mapping = slot_mapping or FontSlotMapping()
    base = load_base_template_text(mapping)
    frag = generate_page_fragment(
        page=page,
        meta=meta,
        project_dir=project_dir,
        profile=profile,
        slot_mapping=mapping,
        fallback_formula_ids=fallback_formula_ids,
        allow_inline_math=allow_inline_math,
        outlined_headings=True,
        force_fit_scale=force_fit_scale,
    )
    return f"{base}\n\n{frag}\n"


def generate_full_document_source(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    slot_mapping: Optional[FontSlotMapping] = None,
    per_page_fallback_formulas: Optional[dict[int, set[str]]] = None,
    per_page_inline_math: Optional[dict[int, bool]] = None,
) -> str:
    mapping = slot_mapping or FontSlotMapping()
    base = load_base_template_text(mapping)
    fb_map = per_page_fallback_formulas or {}
    inline_map = per_page_inline_math or {}

    doc_title = escape_typst_string(f"{meta.standard_code} {meta.title_cn}".strip() or "ReCastPDF Document")
    header_meta = f'#set document(title: "{doc_title}")\n'

    fragments: list[str] = []
    for idx, page in enumerate(sorted(pages, key=lambda p: p.page_index)):
        lvl = max(0, min(len(CONVERGENCE_LADDER) - 1, page.convergence_level))
        profile = CONVERGENCE_LADDER[lvl]
        frag = generate_page_fragment(
            page=page,
            meta=meta,
            project_dir=project_dir,
            profile=profile,
            slot_mapping=mapping,
            fallback_formula_ids=fb_map.get(page.page_index, set()),
            allow_inline_math=inline_map.get(page.page_index, True),
            outlined_headings=True,
            force_fit_scale=page.force_fit_scale,
        )
        if idx > 0:
            fragments.append("#pagebreak(weak: false)\n" + frag)
        else:
            fragments.append(frag)

    return f"{base}\n{header_meta}\n" + "\n\n".join(fragments) + "\n"
