"""RAG-ready Markdown + self-contained image assets ZIP exporter."""

from __future__ import annotations

import html
import zipfile
from pathlib import Path

from app.models.ir import BlockType, PageIR, PageLayoutMode, StandardMeta, TableData


def _render_table_markdown(table: TableData) -> str:
    parts: list[str] = []
    if table.caption:
        parts.append(f"**{table.caption}**\n")
    if not table.rows:
        return "\n".join(parts)

    has_spans = any(c.rowspan > 1 or c.colspan > 1 for row in table.rows for c in row)
    if has_spans:
        # Preserve complex merged cells with clean semantic HTML table
        html_lines = ["<table>"]
        for r_idx, row in enumerate(table.rows):
            html_lines.append("  <tr>")
            for cell in row:
                tag = "th" if (cell.is_header or r_idx == 0) else "td"
                attrs = []
                if cell.rowspan > 1:
                    attrs.append(f'rowspan="{cell.rowspan}"')
                if cell.colspan > 1:
                    attrs.append(f'colspan="{cell.colspan}"')
                attr_str = (" " + " ".join(attrs)) if attrs else ""
                html_lines.append(f"    <{tag}{attr_str}>{html.escape(cell.text)}</{tag}>")
            html_lines.append("  </tr>")
        html_lines.append("</table>")
        parts.append("\n".join(html_lines))
    else:
        num_cols = max(len(r) for r in table.rows)
        header = table.rows[0]
        header_cells = [c.text.replace("|", "\\|").replace("\n", " ") for c in header] + [""] * (num_cols - len(header))
        parts.append("| " + " | ".join(header_cells) + " |")
        parts.append("| " + " | ".join(["---"] * num_cols) + " |")
        for row in table.rows[1:]:
            vals = [c.text.replace("|", "\\|").replace("\n", " ") for c in row] + [""] * (num_cols - len(row))
            parts.append("| " + " | ".join(vals) + " |")

    for note in table.notes:
        parts.append(f"\n> {note}")
    return "\n".join(parts)


def export_project_markdown_zip(
    pages: list[PageIR],
    meta: StandardMeta,
    project_dir: Path,
    output_zip_path: Path,
) -> dict:
    """Export full document to a self-contained Markdown + assets/ ZIP archive."""
    sorted_pages = sorted(pages, key=lambda p: p.page_index)
    md_sections: list[str] = []
    bundled_assets: list[tuple[Path, str]] = []

    # YAML Frontmatter
    fm = [
        "---",
        f'standard_code: "{meta.standard_code}"',
        f'title_cn: "{meta.title_cn.replace(chr(10), " ")}"',
        f'title_en: "{meta.title_en.replace(chr(10), " ")}"',
        f'issue_date: "{meta.issue_date}"',
        f'implement_date: "{meta.implement_date}"',
        f"total_pages: {len(sorted_pages)}",
        "---",
        "",
    ]
    md_sections.append("\n".join(fm))

    for page in sorted_pages:
        p_label = page.display_page_num or str(page.page_index + 1)
        md_sections.append(f"<!-- page: {page.page_index + 1} (label: {p_label}) -->\n")

        if page.layout_mode == PageLayoutMode.COVER:
            if meta.banner_title:
                md_sections.append(f"# {meta.banner_title}\n")
            if meta.standard_code:
                md_sections.append(f"**{meta.standard_code}**" + (f" ({meta.replaces_code})" if meta.replaces_code else "") + "\n")
            if meta.title_cn:
                md_sections.append(f"## {meta.title_cn.replace(chr(10), ' ')}\n")
            if meta.title_en:
                md_sections.append(f"*{meta.title_en}*\n")
            if meta.issue_date or meta.implement_date:
                md_sections.append(f"- 发布日期：{meta.issue_date}\n- 实施日期：{meta.implement_date}\n")
            continue

        for blk in sorted(page.blocks, key=lambda b: b.order):
            if blk.type == BlockType.HEADER_FOOTER:
                continue
            if blk.type == BlockType.HEADING:
                hashes = "#" * min(6, max(1, blk.heading_level or 1))
                md_sections.append(f"{hashes} {blk.text}\n")
            elif blk.type == BlockType.FORMULA:
                num_tag = f" \\tag{{{blk.formula_number.strip('()')}}}" if blk.formula_number else ""
                md_sections.append(f"$$\n{blk.text}{num_tag}\n$$\n")
            elif blk.type == BlockType.CODE:
                lang = blk.code_lang or ""
                md_sections.append(f"```{lang}\n{blk.text}\n```\n")
            elif blk.type == BlockType.TABLE and blk.table:
                md_sections.append(_render_table_markdown(blk.table) + "\n")
            elif blk.type == BlockType.FIGURE and blk.figure:
                img_rel = blk.figure.image_path or blk.figure.raw_image_path
                img_abs = project_dir / img_rel if img_rel else None
                if img_abs and img_abs.exists():
                    arc_name = f"assets/{img_abs.name}"
                    bundled_assets.append((img_abs, arc_name))
                    alt = blk.figure.caption or blk.id
                    md_sections.append(f"![{alt}]({arc_name})\n")
                    if blk.figure.caption:
                        md_sections.append(f"*{blk.figure.caption}*\n")
            elif blk.type == BlockType.FOOTNOTE:
                md_sections.append(f"> 脚注：{blk.text}\n")
            elif blk.type == BlockType.TOC_ENTRY:
                md_sections.append(f"- {blk.text} …… {blk.toc_page_ref or ''}\n")
            elif blk.text.strip():
                md_sections.append(f"{blk.text.strip()}\n")

    md_text = "\n".join(md_sections)
    output_zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("document.md", md_text.encode("utf-8"))
        seen_arcs: set[str] = set()
        for src_path, arc_name in bundled_assets:
            if arc_name not in seen_arcs and src_path.exists():
                zf.write(src_path, arc_name)
                seen_arcs.add(arc_name)

    return {
        "output_path": str(output_zip_path),
        "pages": len(sorted_pages),
        "assets": len(set(a for _, a in bundled_assets)),
    }
