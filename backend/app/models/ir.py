"""Page-Centric Intermediate Representation (IR) for PDF2R (V1 + V2 Facsimile Extensions).

All V2 geometry and typography fields have backward-compatible defaults so existing V1
projects load cleanly without migration.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, Field


class BBox(BaseModel):
    """Normalized bounding box [0.0, 1.0] relative to logical page dimensions."""

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    TABLE = "table"
    FORMULA = "formula"
    FIGURE = "figure"
    CODE = "code"
    FOOTNOTE = "footnote"
    TOC_ENTRY = "toc_entry"
    COVER_META = "cover_meta"
    HEADER_FOOTER = "header_footer"


class PageLayoutMode(str, Enum):
    FACSIMILE = "facsimile"  # V2 default: exact line-by-line & table geometry facsimile
    GBT_FLOW = "gbt_flow"    # V1 normalized GB/T 1.1 flow
    COVER = "cover"          # Normalized domestic standard cover template
    ANCHORED = "anchored"    # Block-level coordinate fallback


class FontSlot(str, Enum):
    SONGTI = "songti"
    HEITI = "heiti"
    FANGSONG = "fangsong"
    KAITI = "kaiti"
    YAHEI = "yahei"
    SERIF_EN = "serif_en"
    SANS_EN = "sans_en"
    MONO = "mono"


class TextStyle(BaseModel):
    font_slot: FontSlot = FontSlot.SONGTI
    custom_font_family: Optional[str] = None
    font_size_pt: float = Field(default=10.5, ge=4.5, le=72.0)
    bold: bool = False
    italic: bool = False
    underline: bool = False
    color_hex: str = "#000000"
    tracking_em: float = 0.0
    leading_em: float = 0.65
    align: Literal["left", "center", "right", "justify"] = "left"


class InlineSpanIR(BaseModel):
    text: str
    bold: Optional[bool] = None
    italic: Optional[bool] = None
    underline: Optional[bool] = None
    superscript: bool = False
    subscript: bool = False
    color_hex: Optional[str] = None
    is_latin: bool = False
    is_math: bool = False


class LineIR(BaseModel):
    id: str
    bbox: BBox
    text: str
    spans: list[InlineSpanIR] = Field(default_factory=list)
    style: TextStyle = Field(default_factory=TextStyle)
    indent_ratio: float = 0.0
    elastic_scale_x: Optional[float] = None


class VectorGraphicIR(BaseModel):
    id: str
    kind: Literal["hline", "vline", "rect"]
    bbox: BBox
    stroke_pt: float = 0.6
    stroke_color: str = "#000000"
    fill_color: Optional[str] = None


class PreprocessOptions(BaseModel):
    dpi: int = 300
    auto_split_double_page: bool = True
    deskew: bool = True
    crop_black_borders: bool = True
    remove_gray_watermark: bool = True
    remove_red_stamp: bool = True
    auto_vectorize_line_art: bool = False
    photo_enhance: bool = False
    use_native_text_layer: bool = True
    document_profile: Literal["cn_standard", "intl_standard", "general_doc"] = "cn_standard"


class StandardMeta(BaseModel):
    standard_kind: str = "GB/T"
    banner_title: str = "中华人民共和国国家标准"
    standard_code: str = ""
    replaces_code: str = ""
    ics_code: str = ""
    ccs_code: str = ""
    title_cn: str = ""
    title_en: str = ""
    issue_date: str = ""
    implement_date: str = ""
    issuing_body: str = "国家市场监督管理总局\n国家标准化管理委员会"


BorderStyle = Literal["none", "thin", "thick", "dashed"]


class TableCell(BaseModel):
    text: str = ""
    rowspan: int = 1
    colspan: int = 1
    is_header: bool = False
    align: Literal["left", "center", "right"] = "left"
    valign: Literal["top", "horizon", "bottom"] = "horizon"
    bold: bool = False
    font_size_pt: Optional[float] = None
    bg_color_hex: Optional[str] = None
    border_top: BorderStyle = "thin"
    border_bottom: BorderStyle = "thin"
    border_left: BorderStyle = "thin"
    border_right: BorderStyle = "thin"
    diagonal_slash: bool = False
    diagonal_top_text: str = ""
    diagonal_bottom_text: str = ""


class FigureData(BaseModel):
    image_path: str = ""
    raw_image_path: str = ""
    svg_path: Optional[str] = None
    render_mode: Literal["clean_png", "svg", "raw_png"] = "clean_png"
    caption: str = ""
    width_ratio: float = Field(default=0.82, ge=0.15, le=1.0)
    is_line_art: bool = False


class TableData(BaseModel):
    caption: str = ""
    is_continuation: bool = False
    html: str = ""
    rows: list[list[TableCell]] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    style: Literal["grid", "three_line"] = "grid"
    col_widths: list[float] = Field(default_factory=list)
    row_heights_mm: list[float] = Field(default_factory=list)
    grid_top_offset_mm: Optional[float] = None
    fallback_figure: Optional[FigureData] = None
    render_as_figure: bool = False


class BlockIR(BaseModel):
    id: str
    type: BlockType
    bbox: BBox
    order: int = 0
    text: str = ""
    heading_level: Optional[int] = None
    clause_number: Optional[str] = None
    formula_kind: Literal["math", "chemical"] = "math"
    formula_number: Optional[str] = None
    table: Optional[TableData] = None
    figure: Optional[FigureData] = None
    toc_page_ref: Optional[str] = None
    code_lang: Optional[str] = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["local", "cloud_vlm", "manual"] = "local"
    # V2 facsimile typography & line-locked fields
    style: TextStyle = Field(default_factory=TextStyle)
    lines: list[LineIR] = Field(default_factory=list)
    render_flow: Literal["line_locked", "block_flow"] = "line_locked"


class AnomalyFlag(BaseModel):
    code: str
    severity: Literal["info", "warning", "error"] = "warning"
    message: str
    block_id: Optional[str] = None


class PageIR(BaseModel):
    page_index: int
    source_pdf_page: int
    split_side: Literal["full", "left", "right"] = "full"
    width_px: int = 2480
    height_px: int = 3508
    page_width_mm: float = 210.0
    page_height_mm: float = 297.0
    orientation: Literal["portrait", "landscape"] = "portrait"
    raw_image_rel: str = ""
    clean_image_rel: str = ""
    section_kind: Literal["cover", "front_matter", "body", "appendix", "back_matter"] = "body"
    display_page_num: Optional[str] = None
    show_header_footer: bool = True
    layout_mode: PageLayoutMode = PageLayoutMode.GBT_FLOW
    convergence_level: int = 0
    custom_scale: Optional[float] = None
    custom_leading: Optional[float] = None
    force_fit_scale: Optional[float] = None
    blocks: list[BlockIR] = Field(default_factory=list)
    graphics: list[VectorGraphicIR] = Field(default_factory=list)
    anomalies: list[AnomalyFlag] = Field(default_factory=list)
    status: Literal["pending", "preprocessed", "parsed", "reviewed", "error"] = "pending"
    error_message: Optional[str] = None


class DocumentIR(BaseModel):
    project_id: str
    filename: str
    meta: StandardMeta = Field(default_factory=StandardMeta)
    preprocess_options: PreprocessOptions = Field(default_factory=PreprocessOptions)
    parser_name: str = "mineru"
    total_source_pages: int = 0
    total_logical_pages: int = 0
    pages: list[PageIR] = Field(default_factory=list)
