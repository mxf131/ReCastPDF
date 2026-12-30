"""Document-level typography harmonizer to eliminate random font/size flickering across pages.

A real published standard has strong typographic consistency:
- Body paragraphs share a uniform body font & size (typically Songti 10.5pt regular)
- Clause headings of the same hierarchy level share a uniform heading font, weight & size
- Reference / TOC lists share a uniform font & size
"""

from __future__ import annotations

from collections import Counter
import re

from app.models.ir import BlockType, FontSlot, PageIR, PageLayoutMode


CENTER_L1_TITLES = {"前言", "目次", "目录", "引言", "参考文献", "索引"}
NOTE_PREFIX_RE = re.compile(r"^(?:注\s*\d*[:：]|示例\s*\d*[:：])")
REF_ITEM_RE = re.compile(r"^\[\d+\]")


def harmonize_document_styles(pages: list[PageIR]) -> list[PageIR]:
    """Enforce consistent document-wide typography while preserving genuine intentional contrasts."""
    # 1. Compute document-wide dominant body paragraph font & size
    body_slot_votes: Counter[FontSlot] = Counter()
    body_pt_votes: Counter[float] = Counter()
    heading_level_pts: dict[int, list[float]] = {1: [], 2: [], 3: [], 4: []}

    for page in pages:
        if page.layout_mode == PageLayoutMode.COVER:
            continue
        for blk in page.blocks:
            if blk.type == BlockType.PARAGRAPH and blk.text.strip():
                txt = blk.text.strip()
                if NOTE_PREFIX_RE.match(txt) or REF_ITEM_RE.match(txt):
                    continue
                if len(txt) >= 12:
                    body_slot_votes[blk.style.font_slot] += len(txt)
                    if 8.5 <= blk.style.font_size_pt <= 13.0:
                        body_pt_votes[blk.style.font_size_pt] += len(txt)
            elif blk.type == BlockType.HEADING and blk.heading_level:
                if 9.0 <= blk.style.font_size_pt <= 20.0:
                    heading_level_pts.setdefault(blk.heading_level, []).append(blk.style.font_size_pt)

    # Chinese standards overwhelmingly use Songti body; prefer Songti unless non-Songti dominates overwhelmingly
    if body_slot_votes:
        top_slot, top_w = body_slot_votes.most_common(1)[0]
        song_w = body_slot_votes.get(FontSlot.SONGTI, 0)
        body_slot = FontSlot.SONGTI if song_w >= top_w * 0.45 else top_slot
    else:
        body_slot = FontSlot.SONGTI

    body_pt = body_pt_votes.most_common(1)[0][0] if body_pt_votes else 10.5
    body_pt = max(9.0, min(12.0, body_pt))

    # Determine consistent heading pt per level
    level_pt: dict[int, float] = {
        1: max(body_pt, 10.5),
        2: body_pt,
        3: body_pt,
        4: body_pt,
    }
    for lvl, pts in heading_level_pts.items():
        if pts:
            med = sorted(pts)[len(pts) // 2]
            level_pt[lvl] = max(body_pt, min(16.0, med))

    # 2. Harmonize every non-cover page
    for page in pages:
        if page.layout_mode == PageLayoutMode.COVER:
            continue
        # Leave back-cover colophon pages (no running header/footer) with their measured visual sizes & alignments
        if page.section_kind == "back_matter" and not page.show_header_footer:
            continue

        is_ref_page = any(
            b.type == BlockType.HEADING and b.text.replace(" ", "") == "参考文献" for b in page.blocks
        )

        for blk in page.blocks:
            if blk.type in (BlockType.HEADER_FOOTER, BlockType.TABLE, BlockType.FIGURE, BlockType.FORMULA):
                continue

            txt = blk.text.strip()
            compact = txt.replace(" ", "")

            # Special centered major titles: 前言 / 目次 / 参考文献 / 附录 A
            if blk.type == BlockType.HEADING and (
                compact in CENTER_L1_TITLES or compact.startswith("附录")
            ):
                target_pt = max(12.0, min(16.0, blk.style.font_size_pt if blk.style.font_size_pt >= 11.5 else 13.5))
                if compact in CENTER_L1_TITLES:
                    target_pt = max(13.0, target_pt)
                blk.style.font_slot = FontSlot.HEITI
                blk.style.bold = True
                blk.style.italic = False
                blk.style.font_size_pt = target_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.HEITI
                    ln.style.bold = True
                    ln.style.italic = False
                    ln.style.font_size_pt = target_pt
                    ln.style.align = "center"
                continue

            # Regular numbered clause headings (1 范围, 5.2, 5.2.1, A.1, ...)
            if blk.type == BlockType.HEADING:
                lvl = blk.heading_level or 1
                # Distinguish large centered document title on body page 1 (e.g. standard title above "1 范围")
                is_big_doc_title = (
                    page.page_index <= 4
                    and blk.bbox.y0 < 0.24
                    and not blk.clause_number
                    and blk.style.font_size_pt >= body_pt + 2.0
                )
                if is_big_doc_title:
                    target_pt = max(13.5, min(18.0, blk.style.font_size_pt))
                else:
                    target_pt = level_pt.get(lvl, body_pt)
                    # Clause headings in GB/T standards are uniformly Heiti bold at body_pt or slightly above
                    if blk.clause_number:
                        target_pt = max(body_pt, min(body_pt + 1.5, target_pt))

                blk.style.font_slot = FontSlot.HEITI
                blk.style.bold = True
                blk.style.italic = False
                blk.style.font_size_pt = target_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.HEITI
                    ln.style.bold = True
                    ln.style.italic = False
                    ln.style.font_size_pt = target_pt
                continue

            # Reference list items ([1] ... [13]) -> uniform Songti/Times at 9.0–9.5pt
            if is_ref_page or REF_ITEM_RE.match(txt):
                ref_pt = max(8.5, min(10.0, body_pt - 1.0))
                blk.style.font_slot = FontSlot.SONGTI
                blk.style.bold = False
                blk.style.italic = False
                blk.style.font_size_pt = ref_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.SONGTI
                    ln.style.bold = False
                    ln.style.italic = False
                    ln.style.font_size_pt = ref_pt
                continue

            # Footnotes -> clean 8.5–9.0pt Songti
            if blk.type == BlockType.FOOTNOTE:
                fn_pt = max(8.0, min(9.5, body_pt - 1.5))
                blk.style.font_slot = FontSlot.SONGTI
                blk.style.bold = False
                blk.style.font_size_pt = fn_pt
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.SONGTI
                    ln.style.bold = False
                    ln.style.font_size_pt = fn_pt
                continue

            # Code blocks -> keep Mono
            if blk.type == BlockType.CODE:
                blk.style.font_slot = FontSlot.MONO
                blk.style.font_size_pt = max(8.0, min(10.0, body_pt - 1.0))
                for ln in blk.lines:
                    ln.style.font_slot = FontSlot.MONO
                    ln.style.font_size_pt = blk.style.font_size_pt
                continue

            # Body paragraphs:
            if blk.type == BlockType.PARAGRAPH:
                # Preserve intentional FangSong/KaiTi for Notes/Examples or distinctly classified short callouts
                is_note = bool(NOTE_PREFIX_RE.match(txt))
                is_colored = blk.style.color_hex != "#000000"
                # Terminology title lines like "流体通路  fluid path" (short line directly under "3.1", bold Heiti)
                is_term_title = (
                    len(blk.lines) == 1
                    and len(txt) <= 45
                    and not txt.endswith(("。", "；", ";", "：", ":"))
                    and bool(re.search(r"[\u4e00-\u9fff]\s+[A-Za-z]", txt))
                )
                if is_term_title:
                    blk.style.font_slot = FontSlot.HEITI
                    blk.style.bold = True
                    blk.style.font_size_pt = body_pt
                elif is_colored:
                    # Keep genuine colored callouts intact (but clamp absurd sizes)
                    blk.style.font_size_pt = max(body_pt, min(16.0, blk.style.font_size_pt))
                elif is_note and blk.style.font_slot in (FontSlot.FANGSONG, FontSlot.KAITI):
                    blk.style.font_size_pt = max(8.5, min(body_pt, blk.style.font_size_pt))
                    blk.style.bold = False
                elif blk.style.font_slot in (FontSlot.FANGSONG, FontSlot.KAITI) and len(txt) <= 45 and not txt.startswith(("本文件", "——", "—")):
                    # Keep genuine FangSong/KaiTi quotes/captions while preventing long normal Songti paras from drifting
                    blk.style.font_size_pt = max(8.5, min(body_pt, blk.style.font_size_pt))
                    blk.style.bold = False
                else:
                    # Harmonize normal body paragraphs to uniform body font & size (no random YaHei/KaiTi/Bold!)
                    blk.style.font_slot = body_slot
                    blk.style.bold = False
                    blk.style.italic = False
                    blk.style.font_size_pt = body_pt

                for ln in blk.lines:
                    ln.style.font_slot = blk.style.font_slot
                    ln.style.bold = blk.style.bold
                    ln.style.italic = blk.style.italic
                    ln.style.font_size_pt = blk.style.font_size_pt
                    ln.style.color_hex = blk.style.color_hex

    return pages
