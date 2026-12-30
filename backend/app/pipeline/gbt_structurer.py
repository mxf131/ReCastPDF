"""Chinese National/Industry/Local/Association Standard semantic structurer.

Converts raw OCR/layout blocks into rich Page-Centric IR:
- Cover metadata extraction (GB/GB-T/JB/HG/DL/YD/JGJ/DB/T- etc.)
- Clause hierarchy detection for PDF outline bookmarks
- HTML table parsing preserving colspan/rowspan & continuation headers
- Math vs Chemical equation normalization (including \\ce{...} -> MiTeX-safe LaTeX)
- Code / protocol block detection
- Header/footer & Roman/Arabic page number separation
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional
import cv2
import numpy as np
from bs4 import BeautifulSoup

from app.models.ir import (
    BBox,
    BlockIR,
    BlockType,
    PageIR,
    PageLayoutMode,
    StandardMeta,
    TableCell,
    TableData,
)
from app.parsers.base import RawBlock, RawParsedPage
from app.pipeline.figures import extract_figure_assets
from app.pipeline.graphics_detector import detect_decorative_graphics
from app.pipeline.line_analyzer import analyze_page_lines
from app.pipeline.math_cleaner import clean_inline_pseudo_math, sanitize_latex_for_mitex
from app.pipeline.reading_order import sort_blocks_reading_order
from app.pipeline.table_geometry import analyze_table_geometry


STANDARD_CODE_RE = re.compile(
    r"\b((?:GB/T|GB/Z|GB|GJB|JB/T|JB|HG/T|HG|DL/T|DL|YD/T|YD|JGJ/T|JGJ|JG/T|CJJ/T|CJJ|HJ|"
    r"NB/T|SH/T|SY/T|YY/T|WS/T|TB/T|JT/T|QC/T|SL/T|SL|GA/T|GA|AQ/T|AQ|SJ/T|NY/T|LY/T|"
    r"QB/T|FZ/T|SN/T|DB\d{2}/T|DB\d{2}|T/[A-Z0-9]+)\s*[A-Z0-9.\-]+\s*[—\-–]\s*\d{4})\b"
)

BANNER_BY_PREFIX = {
    "GB": "中华人民共和国国家标准",
    "GJB": "中华人民共和国国家军用标准",
    "JB": "中华人民共和国机械行业标准",
    "HG": "中华人民共和国化工行业标准",
    "DL": "中华人民共和国电力行业标准",
    "YD": "中华人民共和国通信行业标准",
    "HJ": "中华人民共和国国家生态环境标准",
    "YY": "中华人民共和国医药行业标准",
    "WS": "中华人民共和国卫生行业标准",
    "NB": "中华人民共和国能源行业标准",
    "SH": "中华人民共和国石油化工行业标准",
    "SY": "中华人民共和国石油天然气行业标准",
    "JT": "中华人民共和国交通运输行业标准",
    "TB": "中华人民共和国铁道行业标准",
    "QC": "中华人民共和国汽车行业标准",
    "SL": "中华人民共和国水利行业标准",
    "GA": "中华人民共和国公共安全行业标准",
    "AQ": "中华人民共和国安全生产行业标准",
    "JGJ": "中华人民共和国行业标准",
    "CJJ": "中华人民共和国行业标准",
    "JG": "中华人民共和国建筑工业行业标准",
    "T/": "团体标准",
    "DB": "地方标准",
}

ROMAN_NUM_RE = re.compile(r"^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM]+$")
ARABIC_NUM_RE = re.compile(r"^\d{1,4}$")

CLAUSE_HEADING_RE = re.compile(r"^(?:[*＊]\s*)?(\d+(?:\.\d+){0,4})\s+(.+)$")
STANDALONE_CLAUSE_RE = re.compile(r"^(?:[*＊]\s*)?(\d+\.\d+(?:\.\d+){0,2})$")
APPENDIX_HEADING_RE = re.compile(r"^(附录\s*[A-Z])(?:\s*[（(].*?[）)])?(.*)$")
APPENDIX_SUB_RE = re.compile(r"^([A-Z]\.\d+(?:\.\d+){0,3})\s+(.+)$")
SPECIAL_L1_TITLES = {"目次", "目录", "前言", "引言", "参考文献", "索引"}

TOC_LINE_RE = re.compile(r"^(.+?)\s*(?:…{2,}|\.{3,}|·{3,})\s*([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVXLCDM]+|\d+)\s*$")
TABLE_CONT_RE = re.compile(r"表\s*[A-Z]?\s*\.?\s*\d+.*（\s*续\s*）|表\s*[A-Z]?\s*\.?\s*\d+.*\(\s*续\s*\)")

CHEMICAL_HINT_RE = re.compile(r"\\ce\{|\\xrightarrow|\\rightleftharpoons|⇌|H_?2O|CO_?2|SO_?4|NaOH|HCl|CaCO_?3|O_?2")
CODE_HINT_RE = re.compile(r"(^\s*[\{\[\<]|;\s*$|::=|STRUCT\s|typedef\s|def\s|function\s|HTTP/1\.|0x[0-9A-Fa-f]{2,})", re.MULTILINE)


def convert_ce_to_mitex_latex(expr: str) -> str:
    """Translate simple mhchem \\ce{...} expressions to clean standard LaTeX supported by MiTeX."""
    s = expr.strip()
    m = re.fullmatch(r"\\ce\{(.+)\}", s, flags=re.DOTALL)
    if not m:
        return s
    body = m.group(1).strip()

    # Replace reaction arrows with conditions: ->[cond] or <=>[cond]
    body = re.sub(r"->\[([^\]]+)\]", r" \\xrightarrow{\\mathrm{\1}} ", body)
    body = re.sub(r"<=>\[([^\]]+)\]", r" \\xrightleftharpoons{\\mathrm{\1}} ", body)
    body = body.replace("<=>", r" \rightleftharpoons ")
    body = body.replace("->", r" \longrightarrow ")
    body = body.replace(" ^", r" \uparrow ").replace(" v", r" \downarrow ")

    # Convert chemical tokens like H2O2, MnO2, SO4^2- into \mathrm{H_2O_2}
    def _format_token(tok: str) -> str:
        if tok.startswith("\\") or tok in {"+", "-", "=", "(", ")"}:
            return tok
        # Leading stoichiometric integer + formula (e.g., 2H2O2)
        m_tok = re.match(r"^(\d*)([A-Z][A-Za-z0-9()]*)$", tok)
        if not m_tok:
            return tok
        coeff, formula = m_tok.group(1), m_tok.group(2)
        # Subscript digits following letters or ')'
        subbed = re.sub(r"(?<=[A-Za-z\)])(\d+)", r"_{\1}", formula)
        return f"{coeff}\\mathrm{{{subbed}}}"

    parts = body.split()
    return " ".join(_format_token(p) for p in parts)


def normalize_formula(raw_latex: str) -> tuple[str, str]:
    """Return (cleaned_latex, formula_kind: 'math' | 'chemical')."""
    s = raw_latex.strip().strip("$").strip()
    is_chem = bool(CHEMICAL_HINT_RE.search(s))
    if "\\ce{" in s:
        s = re.sub(r"\\ce\{[^{}]+\}", lambda m: convert_ce_to_mitex_latex(m.group(0)), s)
    return s, ("chemical" if is_chem else "math")


def parse_html_table(html: str, caption: str = "", notes: list[str] | None = None) -> TableData:
    """Parse an HTML <table> into structured rows/cells with colspan/rowspan."""
    notes_list = list(notes or [])
    is_cont = bool(TABLE_CONT_RE.search(caption))
    if not html or "<table" not in html.lower():
        return TableData(caption=caption, is_continuation=is_cont, html=html or "", rows=[], notes=notes_list)

    soup = BeautifulSoup(html, "lxml")
    table_el = soup.find("table")
    if not table_el:
        return TableData(caption=caption, is_continuation=is_cont, html=html, rows=[], notes=notes_list)

    rows: list[list[TableCell]] = []
    thead_rows = set()
    thead = table_el.find("thead")
    if thead:
        for tr in thead.find_all("tr"):
            thead_rows.add(id(tr))

    for r_idx, tr in enumerate(table_el.find_all("tr")):
        cells: list[TableCell] = []
        in_head = id(tr) in thead_rows or r_idx == 0
        for td in tr.find_all(["th", "td"], recursive=False):
            text = clean_inline_pseudo_math(td.get_text(" ", strip=True))
            try:
                rowspan = max(1, int(td.get("rowspan", 1)))
            except (ValueError, TypeError):
                rowspan = 1
            try:
                colspan = max(1, int(td.get("colspan", 1)))
            except (ValueError, TypeError):
                colspan = 1
            is_header = td.name == "th" or in_head
            align_attr = (td.get("align") or "").lower()
            align = align_attr if align_attr in ("left", "center", "right") else ("center" if is_header else "left")
            cells.append(TableCell(text=text, rowspan=rowspan, colspan=colspan, is_header=is_header, align=align))  # type: ignore[arg-type]
        if cells:
            rows.append(cells)

    return TableData(
        caption=caption,
        is_continuation=is_cont,
        html=html,
        rows=rows,
        notes=notes_list,
        style="grid",
    )


def infer_banner_from_code(code: str) -> tuple[str, str]:
    """Infer (standard_kind, banner_title) from a standard code like GB/T 1.1—2020 or JB/T 1001—2019."""
    c = code.strip().upper()
    if c.startswith("T/"):
        return "T/", BANNER_BY_PREFIX["T/"]
    if c.startswith("DB"):
        return c.split()[0], BANNER_BY_PREFIX["DB"]
    for prefix in sorted(BANNER_BY_PREFIX.keys(), key=len, reverse=True):
        if c.startswith(prefix):
            kind = c.split()[0] if " " in c else prefix
            return kind, BANNER_BY_PREFIX[prefix]
    return "GB/T", "中华人民共和国国家标准"


def extract_cover_metadata(raw_blocks: list[RawBlock], existing: Optional[StandardMeta] = None) -> tuple[bool, StandardMeta]:
    """Detect whether page 0 is a standard cover page and extract structured StandardMeta."""
    meta = existing.model_copy(deep=True) if existing else StandardMeta()
    full_text = "\n".join(b.text for b in raw_blocks if b.text)
    if not full_text.strip():
        return False, meta

    code_matches = STANDARD_CODE_RE.findall(full_text)
    has_banner = any(k in full_text for k in ("国家标准", "行业标准", "地方标准", "团体标准", "军用标准"))
    has_dates = ("发布" in full_text and "实施" in full_text) or bool(re.search(r"\d{4}-\d{2}-\d{2}", full_text))
    is_cover = bool(has_banner or (code_matches and has_dates))
    if not is_cover:
        return False, meta

    if code_matches:
        meta.standard_code = re.sub(r"\s*[-–—]\s*", "—", code_matches[0].strip())
        kind, default_banner = infer_banner_from_code(meta.standard_code)
        meta.standard_kind = kind
        meta.banner_title = default_banner
        if len(code_matches) >= 2 and "代替" in full_text:
            rep = re.sub(r"\s*[-–—]\s*", "—", code_matches[1].strip())
            meta.replaces_code = f"代替 {rep}"

    # Explicit banner override from OCR text
    m_banner = re.search(r"(中华人民共和国[^\n]{2,18}标准|[^\n]{2,12}地方标准|[^\n]{2,18}团体标准)", full_text)
    if m_banner:
        meta.banner_title = m_banner.group(1).strip()

    m_ics = re.search(r"ICS\s*([0-9.]+)", full_text, re.IGNORECASE)
    if m_ics:
        meta.ics_code = f"ICS {m_ics.group(1)}"

    m_ccs = re.search(r"(?:CCS|中标分类号?)\s*([A-Z]\s*\d{2})", full_text, re.IGNORECASE)
    if m_ccs:
        meta.ccs_code = f"CCS {m_ccs.group(1)}"

    # Issue and implementation dates
    dates = re.findall(r"(\d{4}[-年]\d{1,2}[-月]\d{1,2}日?)", full_text)
    if len(dates) >= 1:
        meta.issue_date = dates[0]
    if len(dates) >= 2:
        meta.implement_date = dates[1]

    # Issuing body (bottom ~20% of cover)
    bottom_texts = [
        b.text.strip()
        for b in raw_blocks
        if b.bbox.y0 >= 0.78 and b.text.strip() and not re.search(r"\d{4}-\d{2}-\d{2}", b.text)
    ]
    if bottom_texts:
        cleaned_body = re.sub(r"\s*发布\s*$", "", "\n".join(bottom_texts)).strip()
        if cleaned_body:
            meta.issuing_body = cleaned_body

    # Chinese and English titles (typically middle band y in [0.24, 0.70])
    mid_blocks = [
        b for b in sorted(raw_blocks, key=lambda x: x.bbox.y0) if 0.24 <= b.bbox.y0 <= 0.70 and b.text.strip()
    ]
    cn_candidates: list[str] = []
    en_candidates: list[str] = []
    for b in mid_blocks:
        t = b.text.strip()
        if STANDARD_CODE_RE.search(t) or "代替" in t or t == meta.banner_title:
            continue
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", t))
        latin_count = len(re.findall(r"[A-Za-z]", t))
        if cjk_count >= 2:
            cn_candidates.append(t)
        elif latin_count >= 6:
            en_candidates.append(t)

    if cn_candidates:
        meta.title_cn = "\n".join(cn_candidates)
    if en_candidates:
        meta.title_en = " ".join(en_candidates)

    return True, meta


def classify_heading(text: str, is_raw_title: bool) -> tuple[bool, Optional[int], Optional[str]]:
    """Identify standard clause headings and their outline depth (1..4)."""
    clean = re.sub(r"\s+", " ", text.strip())
    compact = clean.replace(" ", "")
    if compact in SPECIAL_L1_TITLES:
        return True, 1, None

    m_app = APPENDIX_HEADING_RE.match(clean)
    if m_app and len(clean) < 60:
        return True, 1, m_app.group(1).replace(" ", "")

    is_sentence = clean.endswith(("。", "；", ";", "：", ":", "，", ",")) or ("。" in clean) or ("，" in clean) or ("," in clean)

    m_app_sub = APPENDIX_SUB_RE.match(clean)
    if m_app_sub and len(clean) < 80:
        depth = min(4, m_app_sub.group(1).count(".") + 1)
        # GB/T unheaded subclauses (e.g. "B.2.1 血液。", "B.4.1 将流体加温器...") are body paragraphs, NOT headings!
        if is_raw_title or (depth <= 2 and len(clean) <= 30 and not is_sentence):
            return True, depth, m_app_sub.group(1)
        return False, None, None

    m_standalone = STANDALONE_CLAUSE_RE.match(clean)
    if m_standalone:
        clause_no = m_standalone.group(1)
        first_seg = int(clause_no.split(".")[0])
        if 1 <= first_seg <= 50:
            depth = min(4, clause_no.count(".") + 1)
            return True, depth, clause_no

    m_clause = CLAUSE_HEADING_RE.match(clean)
    if m_clause and len(clean) < 85:
        clause_no = m_clause.group(1)
        # Avoid matching ordinary sentences starting with a year or quantity like "2020 年..."
        first_seg = int(clause_no.split(".")[0])
        if first_seg <= 50:
            depth = min(4, clause_no.count(".") + 1)
            # Only trust multi-word numbered lines as headings when short & non-sentence or marked title by parser
            if is_raw_title or (len(clean) <= 36 and not is_sentence):
                return True, depth, clause_no

    if is_raw_title and len(clean) <= 50:
        return True, 1, None
    return False, None, None


BACK_COVER_MARKERS = ("书号", "版权专有", "如有印装差错", "印张", "码上扫一扫", "中国标准出版社")
QR_REFUSAL_MARKERS = ("is a qr code", "does not contain any text", "no ocr output", "qr code")


def _detect_back_cover(raw_page: RawParsedPage) -> bool:
    if raw_page.page_index <= 0:
        return False
    full = "\n".join(b.text for b in raw_page.blocks if b.text)
    hits = sum(1 for k in BACK_COVER_MARKERS if k in full)
    return hits >= 2


def _extract_uncovered_back_cover_regions(
    clean_bgr: np.ndarray,
    existing_bboxes: list[BBox],
) -> list[BBox]:
    """Find major printed ink regions on a back cover that the layout parser missed (e.g. publisher block)."""
    h, w = clean_bgr.shape[:2]
    gray = cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2GRAY) if clean_bgr.ndim == 3 else clean_bgr
    ink = (gray < 190).astype(np.uint8) * 255

    # Mask out page margins (scan edge lines) and all already-recognized blocks
    ink[:, : int(w * 0.04)] = 0
    ink[:, int(w * 0.985) :] = 0
    ink[: int(h * 0.03), :] = 0
    ink[int(h * 0.97) :, :] = 0
    for bb in existing_bboxes:
        x0 = max(0, int((bb.x0 - 0.008) * w))
        y0 = max(0, int((bb.y0 - 0.006) * h))
        x1 = min(w, int((bb.x1 + 0.008) * w))
        y1 = min(h, int((bb.y1 + 0.006) * h))
        ink[y0:y1, x0:x1] = 0

    if int((ink > 0).sum()) < 800:
        return []

    # Group uncovered printed lines into coherent visual blocks
    kx = max(25, int(w * 0.035))
    ky = max(25, int(h * 0.020))
    dilated = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)))
    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(dilated)
    regions: list[BBox] = []
    for lbl in range(1, n_labels):
        rx = int(stats[lbl, cv2.CC_STAT_LEFT])
        ry = int(stats[lbl, cv2.CC_STAT_TOP])
        rw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        rh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        if rw < int(w * 0.06) or rh < int(h * 0.02):
            continue
        sub_ink = ink[ry : ry + rh, rx : rx + rw]
        if int((sub_ink > 0).sum()) < 600:
            continue
        ys, xs = np.where(sub_ink > 0)
        pad = 6
        fx0 = max(0, rx + int(xs.min()) - pad)
        fy0 = max(0, ry + int(ys.min()) - pad)
        fx1 = min(w, rx + int(xs.max()) + pad)
        fy1 = min(h, ry + int(ys.max()) + pad)
        regions.append(
            BBox(
                x0=round(fx0 / float(w), 4),
                y0=round(fy0 / float(h), 4),
                x1=round(fx1 / float(w), 4),
                y1=round(fy1 / float(h), 4),
            )
        )
    return sorted(regions, key=lambda b: (b.y0, b.x0))


INTL_STANDARD_CODE_RE = re.compile(
    r"\b((?:ISO/IEC|ISO|IEC|IEEE|ASTM|EN|DIN|BS|JIS|ANSI|ITU-[A-Z])\s*[A-Z0-9.\-]+(?::\d{4}|-\d{4})?)\b"
)


def extract_intl_cover_metadata(raw_blocks: list[RawBlock], existing: Optional[StandardMeta] = None) -> tuple[bool, StandardMeta]:
    """Detect international standard (ISO/IEC/ASTM/IEEE) cover metadata without forcing Chinese GB banner."""
    meta = existing.model_copy(deep=True) if existing else StandardMeta()
    full_text = "\n".join(b.text for b in raw_blocks if b.text)
    if not full_text.strip():
        return False, meta
    m_code = INTL_STANDARD_CODE_RE.search(full_text)
    has_intl_kw = any(k in full_text.upper() for k in ("INTERNATIONAL STANDARD", "TECHNICAL SPECIFICATION", "ISO", "IEC", "ASTM", "IEEE"))
    if not (m_code and has_intl_kw):
        return False, meta
    meta.standard_code = m_code.group(1).strip()
    meta.standard_kind = meta.standard_code.split()[0]
    meta.banner_title = "INTERNATIONAL STANDARD"
    meta.issuing_body = meta.standard_kind
    lines = [b.text.strip() for b in sorted(raw_blocks, key=lambda x: x.bbox.y0) if b.text.strip()]
    mid = [t for t in lines if len(t) >= 8 and meta.standard_code not in t and "INTERNATIONAL STANDARD" not in t.upper()]
    if mid:
        meta.title_en = mid[0]
        meta.title_cn = mid[0]
    return True, meta


def structure_parsed_page(
    raw_page: RawParsedPage,
    source_pdf_page: int,
    split_side: str,
    raw_image_path: Path,
    clean_image_path: Path,
    project_dir: Path,
    doc_meta: StandardMeta,
    auto_vectorize_line_art: bool = True,
    document_profile: str = "cn_standard",
) -> tuple[PageIR, StandardMeta]:
    """Build a structured PageIR from a RawParsedPage and extract figure assets."""
    clean_bgr = cv2.imread(str(clean_image_path))
    raw_bgr = cv2.imread(str(raw_image_path))
    if clean_bgr is None:
        clean_bgr = np.full((3508, 2480, 3), 255, dtype=np.uint8)
    if raw_bgr is None:
        raw_bgr = clean_bgr
    h_px, w_px = clean_bgr.shape[:2]

    is_cover = False
    is_back_cover = False
    updated_meta = doc_meta
    if document_profile == "cn_standard":
        if raw_page.page_index == 0:
            is_cover, updated_meta = extract_cover_metadata(raw_page.blocks, doc_meta)
        else:
            is_back_cover = _detect_back_cover(raw_page)
    elif document_profile == "intl_standard":
        if raw_page.page_index == 0:
            _is_intl_cov, updated_meta = extract_intl_cover_metadata(raw_page.blocks, doc_meta)
            # Keep international covers in facsimile mode to preserve exact ISO/IEC layout rather than Chinese GB template
            is_cover = False

    display_page_num: Optional[str] = None
    section_kind = "cover" if is_cover else ("back_matter" if is_back_cover else "body")
    blocks_ir: list[BlockIR] = []
    figures_dir = project_dir / "figures"

    # Sort raw blocks using XY-Cut multi-column reading order (handles both single-col & multi-col pages)
    ordered_raw = sort_blocks_reading_order(raw_page.blocks)

    fig_seq = 0
    for idx, rb in enumerate(ordered_raw):
        bid = f"p{raw_page.page_index:04d}_b{idx:03d}"

        # Back-cover special handling: preserve barcode & QR code as clean figures and keep colophon text visible!
        if is_back_cover:
            txt = rb.text.strip()
            txt_low = txt.lower()
            is_qr_refusal = any(m in txt_low for m in QR_REFUSAL_MARKERS)
            is_barcode = (
                rb.bbox.y0 >= 0.78
                and rb.bbox.height >= 0.05
                and rb.bbox.width >= 0.14
                and bool(STANDARD_CODE_RE.search(txt))
            )
            if is_qr_refusal or is_barcode or rb.kind == "figure":
                fig_seq += 1
                fig_id = f"p{raw_page.page_index:04d}_fig{fig_seq:02d}"
                fdata = extract_figure_assets(
                    raw_page_bgr=raw_bgr,
                    clean_page_bgr=clean_bgr,
                    bbox=rb.bbox,
                    figures_dir=figures_dir,
                    project_dir=project_dir,
                    fig_id=fig_id,
                    caption="",
                    auto_vectorize=False,
                )
                blocks_ir.append(
                    BlockIR(
                        id=bid,
                        type=BlockType.FIGURE,
                        bbox=rb.bbox,
                        order=idx,
                        text="",
                        figure=fdata,
                        confidence=rb.confidence,
                    )
                )
                continue
            if txt:
                blocks_ir.append(
                    BlockIR(
                        id=bid,
                        type=BlockType.PARAGRAPH,
                        bbox=rb.bbox,
                        order=idx,
                        text=clean_inline_pseudo_math(txt),
                        confidence=rb.confidence,
                    )
                )
            continue

        # Extract header/footer/page number metadata
        if rb.kind in ("header", "footer", "page_number"):
            txt = rb.text.strip()
            m_code = STANDARD_CODE_RE.search(txt)
            if m_code and not updated_meta.standard_code:
                updated_meta.standard_code = re.sub(r"\s*[-–—]\s*", "—", m_code.group(1).strip())
                kind, banner = infer_banner_from_code(updated_meta.standard_code)
                updated_meta.standard_kind = kind
                updated_meta.banner_title = banner

            # Extract page number token
            tokens = [t.strip("—-– ") for t in re.split(r"\s+", txt) if t.strip("—-– ")]
            for tok in reversed(tokens):
                if ROMAN_NUM_RE.match(tok):
                    display_page_num = tok
                    if not is_cover:
                        section_kind = "front_matter"
                    break
                if ARABIC_NUM_RE.match(tok):
                    display_page_num = tok
                    break

            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.HEADER_FOOTER,
                    bbox=rb.bbox,
                    order=idx,
                    text=txt,
                    confidence=rb.confidence,
                )
            )
            continue

        if rb.kind == "table":
            tdata = parse_html_table(rb.html, caption=rb.caption, notes=rb.notes)
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.TABLE,
                    bbox=rb.bbox,
                    order=idx,
                    text=rb.text,
                    table=tdata,
                    confidence=rb.confidence,
                )
            )
            continue

        if rb.kind == "figure":
            fig_seq += 1
            fig_id = f"p{raw_page.page_index:04d}_fig{fig_seq:02d}"
            fdata = extract_figure_assets(
                raw_page_bgr=raw_bgr,
                clean_page_bgr=clean_bgr,
                bbox=rb.bbox,
                figures_dir=figures_dir,
                project_dir=project_dir,
                fig_id=fig_id,
                caption=rb.caption,
                auto_vectorize=auto_vectorize_line_art,
            )
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.FIGURE,
                    bbox=rb.bbox,
                    order=idx,
                    text=rb.caption,
                    figure=fdata,
                    confidence=rb.confidence,
                )
            )
            continue

        if rb.kind == "formula":
            raw_eq = rb.latex or rb.text
            f_num = None
            m_tag = re.search(r"\\tag\s*\{([^{}]+)\}", raw_eq)
            if m_tag:
                tag_txt = m_tag.group(1).strip()
                f_num = tag_txt if (tag_txt.startswith("(") and tag_txt.endswith(")")) else f"({tag_txt})"
                raw_eq = (raw_eq[: m_tag.start()] + raw_eq[m_tag.end() :]).strip()
            norm_latex, fkind = normalize_formula(raw_eq)
            norm_latex = sanitize_latex_for_mitex(norm_latex)
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.FORMULA,
                    bbox=rb.bbox,
                    order=idx,
                    text=norm_latex,
                    formula_kind=fkind,  # type: ignore[arg-type]
                    formula_number=f_num,
                    confidence=rb.confidence,
                )
            )
            continue

        if rb.kind == "footnote":
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.FOOTNOTE,
                    bbox=rb.bbox,
                    order=idx,
                    text=clean_inline_pseudo_math(rb.text.strip()),
                    confidence=rb.confidence,
                )
            )
            continue

        if rb.kind == "code" or (rb.kind == "text" and CODE_HINT_RE.search(rb.text) and "\n" in rb.text):
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.CODE,
                    bbox=rb.bbox,
                    order=idx,
                    text=rb.text.rstrip(),
                    confidence=rb.confidence,
                )
            )
            continue

        # TOC line check
        m_toc = TOC_LINE_RE.match(rb.text.strip())
        if m_toc:
            section_kind = "front_matter"
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.TOC_ENTRY,
                    bbox=rb.bbox,
                    order=idx,
                    text=m_toc.group(1).strip(),
                    toc_page_ref=m_toc.group(2).strip(),
                    confidence=rb.confidence,
                )
            )
            continue

        # Heading vs paragraph
        cleaned_txt = clean_inline_pseudo_math(rb.text.strip())
        is_h, h_level, clause_no = classify_heading(cleaned_txt, is_raw_title=(rb.kind == "title"))
        if is_h and not is_cover:
            compact = cleaned_txt.replace(" ", "")
            if compact in ("目次", "目录", "前言", "引言"):
                section_kind = "front_matter"
            elif clause_no and clause_no.startswith("附录"):
                section_kind = "appendix"
            elif compact in ("参考文献", "索引"):
                section_kind = "back_matter"
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.HEADING,
                    bbox=rb.bbox,
                    order=idx,
                    text=cleaned_txt,
                    heading_level=h_level,
                    clause_number=clause_no,
                    confidence=rb.confidence,
                )
            )
        else:
            blocks_ir.append(
                BlockIR(
                    id=bid,
                    type=BlockType.PARAGRAPH,
                    bbox=rb.bbox,
                    order=idx,
                    text=cleaned_txt,
                    confidence=rb.confidence,
                )
            )

    # On back cover pages, preserve any large printed colophon clusters omitted by layout OCR as clean PNG figures
    if is_back_cover:
        existing_bbs = [b.bbox for b in blocks_ir]
        for miss_bb in _extract_uncovered_back_cover_regions(clean_bgr, existing_bbs):
            fig_seq += 1
            fig_id = f"p{raw_page.page_index:04d}_fig{fig_seq:02d}"
            fdata = extract_figure_assets(
                raw_page_bgr=raw_bgr,
                clean_page_bgr=clean_bgr,
                bbox=miss_bb,
                figures_dir=figures_dir,
                project_dir=project_dir,
                fig_id=fig_id,
                caption="",
                auto_vectorize=False,
            )
            blocks_ir.append(
                BlockIR(
                    id=f"p{raw_page.page_index:04d}_b{len(blocks_ir):03d}",
                    type=BlockType.FIGURE,
                    bbox=miss_bb,
                    order=len(blocks_ir),
                    text="",
                    figure=fdata,
                    confidence=0.95,
                )
            )

    # Blank pages (e.g. blank reverse page before back cover) should stay genuinely blank with NO fake header/footer
    non_hf_count = sum(1 for b in blocks_ir if b.type != BlockType.HEADER_FOOTER)
    is_blank_page = (not is_cover) and (non_hf_count == 0) and (display_page_num is None)

    # Compute physical page dimensions: normalize portrait pages to A4 (210x297mm),
    # preserve true landscape dimensions for unsplit wide-table / A3 engineering drawing pages.
    is_landscape = (w_px / float(max(1, h_px))) > 1.22
    if is_landscape:
        # Preserve aspect ratio anchored to standard A4/A3 height (297mm for A3 landscape, 210mm for A4 landscape)
        aspect = w_px / float(max(1, h_px))
        if w_px >= 3600:
            page_height_mm = 297.0
            page_width_mm = round(297.0 * aspect, 1)
        else:
            page_height_mm = 210.0
            page_width_mm = round(210.0 * aspect, 1)
        orientation = "landscape"
    else:
        page_width_mm = 210.0
        page_height_mm = 297.0
        orientation = "portrait"

    page_ir = PageIR(
        page_index=raw_page.page_index,
        source_pdf_page=source_pdf_page,
        split_side=split_side,  # type: ignore[arg-type]
        width_px=w_px,
        height_px=h_px,
        page_width_mm=page_width_mm,
        page_height_mm=page_height_mm,
        orientation=orientation,  # type: ignore[arg-type]
        raw_image_rel=raw_image_path.resolve().relative_to(project_dir.resolve()).as_posix()
        if raw_image_path.exists()
        else "",
        clean_image_rel=clean_image_path.resolve().relative_to(project_dir.resolve()).as_posix()
        if clean_image_path.exists()
        else "",
        section_kind=section_kind,  # type: ignore[arg-type]
        display_page_num=display_page_num,
        show_header_footer=(
            (document_profile != "general_doc")
            and (not is_cover)
            and (not is_back_cover)
            and (not is_blank_page)
        ),
        layout_mode=PageLayoutMode.COVER if is_cover else PageLayoutMode.FACSIMILE,
        blocks=blocks_ir,
        status="parsed",
    )

    # V2 visual geometry & typography enrichment (runs for all non-cover pages)
    if not is_cover:
        analyze_page_lines(page_ir, clean_bgr=clean_bgr, raw_bgr=raw_bgr)
        for blk in page_ir.blocks:
            if blk.type == BlockType.TABLE and blk.table is not None:
                blk.table = analyze_table_geometry(
                    table=blk.table,
                    raw_page_bgr=raw_bgr,
                    clean_page_bgr=clean_bgr,
                    bbox=blk.bbox,
                    page_height_mm=page_height_mm,
                    figures_dir=figures_dir,
                    project_dir=project_dir,
                    table_id=blk.id,
                    auto_vectorize=auto_vectorize_line_art,
                )
        page_ir.graphics = detect_decorative_graphics(page_ir, clean_bgr=clean_bgr, raw_bgr=raw_bgr)

    return page_ir, updated_meta
