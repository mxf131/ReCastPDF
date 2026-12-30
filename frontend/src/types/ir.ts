export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export type BlockType =
  | "heading"
  | "paragraph"
  | "table"
  | "formula"
  | "figure"
  | "code"
  | "footnote"
  | "toc_entry"
  | "cover_meta"
  | "header_footer";

export type PageLayoutMode = "facsimile" | "gbt_flow" | "cover" | "anchored";

export type FontSlot =
  | "songti"
  | "heiti"
  | "fangsong"
  | "kaiti"
  | "yahei"
  | "serif_en"
  | "sans_en"
  | "mono";

export type BorderStyle = "none" | "thin" | "thick" | "dashed";

export interface TextStyle {
  font_slot: FontSlot;
  custom_font_family: string | null;
  font_size_pt: number;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  color_hex: string;
  tracking_em: number;
  leading_em: number;
  align: "left" | "center" | "right" | "justify";
}

export interface InlineSpanIR {
  text: string;
  bold: boolean | null;
  italic: boolean | null;
  underline: boolean | null;
  superscript: boolean;
  subscript: boolean;
  color_hex: string | null;
  is_latin: boolean;
  is_math?: boolean;
}

export interface LineIR {
  id: string;
  bbox: BBox;
  text: string;
  spans: InlineSpanIR[];
  style: TextStyle;
  indent_ratio: number;
  elastic_scale_x: number | null;
}

export interface VectorGraphicIR {
  id: string;
  kind: "hline" | "vline" | "rect";
  bbox: BBox;
  stroke_pt: number;
  stroke_color: string;
  fill_color: string | null;
}

export interface PreprocessOptions {
  dpi: number;
  auto_split_double_page: boolean;
  deskew: boolean;
  crop_black_borders: boolean;
  remove_gray_watermark: boolean;
  remove_red_stamp: boolean;
  auto_vectorize_line_art: boolean;
  photo_enhance?: boolean;
  use_native_text_layer?: boolean;
  document_profile?: "cn_standard" | "intl_standard" | "general_doc";
}

export interface StandardMeta {
  standard_kind: string;
  banner_title: string;
  standard_code: string;
  replaces_code: string;
  ics_code: string;
  ccs_code: string;
  title_cn: string;
  title_en: string;
  issue_date: string;
  implement_date: string;
  issuing_body: string;
}

export interface TableCell {
  text: string;
  rowspan: number;
  colspan: number;
  is_header: boolean;
  align: "left" | "center" | "right";
  valign?: "top" | "horizon" | "bottom";
  bold?: boolean;
  font_size_pt?: number | null;
  bg_color_hex?: string | null;
  border_top?: BorderStyle;
  border_bottom?: BorderStyle;
  border_left?: BorderStyle;
  border_right?: BorderStyle;
  diagonal_slash?: boolean;
  diagonal_top_text?: string;
  diagonal_bottom_text?: string;
}

export interface FigureData {
  image_path: string;
  raw_image_path: string;
  svg_path: string | null;
  render_mode: "clean_png" | "svg" | "raw_png";
  caption: string;
  width_ratio: number;
  is_line_art: boolean;
}

export interface TableData {
  caption: string;
  is_continuation: boolean;
  html: string;
  rows: TableCell[][];
  notes: string[];
  style: "grid" | "three_line";
  col_widths?: number[];
  row_heights_mm?: number[];
  fallback_figure?: FigureData | null;
  render_as_figure?: boolean;
}

export interface BlockIR {
  id: string;
  type: BlockType;
  bbox: BBox;
  order: number;
  text: string;
  heading_level: number | null;
  clause_number: string | null;
  formula_kind: "math" | "chemical";
  formula_number: string | null;
  table: TableData | null;
  figure: FigureData | null;
  toc_page_ref: string | null;
  code_lang: string | null;
  confidence: number;
  source: "local" | "cloud_vlm" | "manual";
  style: TextStyle;
  lines: LineIR[];
  render_flow: "line_locked" | "block_flow";
}

export interface AnomalyFlag {
  code: string;
  severity: "info" | "warning" | "error";
  message: string;
  block_id: string | null;
}

export interface PageIR {
  page_index: number;
  source_pdf_page: number;
  split_side: "full" | "left" | "right";
  width_px: number;
  height_px: number;
  page_width_mm: number;
  page_height_mm: number;
  orientation: "portrait" | "landscape";
  raw_image_rel: string;
  clean_image_rel: string;
  section_kind: "cover" | "front_matter" | "body" | "appendix" | "back_matter";
  display_page_num: string | null;
  show_header_footer: boolean;
  layout_mode: PageLayoutMode;
  convergence_level: number;
  custom_scale: number | null;
  custom_leading: number | null;
  force_fit_scale: number | null;
  blocks: BlockIR[];
  graphics: VectorGraphicIR[];
  anomalies: AnomalyFlag[];
  status: "pending" | "preprocessed" | "parsed" | "reviewed" | "error";
  error_message: string | null;
}

export interface PageSummary {
  page_index: number;
  source_pdf_page: number;
  split_side: string;
  status: string;
  display_page_num: string | null;
  layout_mode: PageLayoutMode;
  anomaly_count: number;
  has_overflow: boolean;
  error_message: string | null;
}

export interface ProjectSummary {
  id: string;
  name: string;
  filename: string;
  status: string;
  parser_name: string;
  total_source_pages: number;
  total_logical_pages: number;
  completed_pages: number;
  anomaly_pages: number;
  error_pages?: number;
  preprocess_options: PreprocessOptions;
  meta: StandardMeta;
  exported_pdf_rel: string | null;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
  pages?: PageSummary[];
}

export interface CloudVLMConfig {
  api_base: string;
  api_key: string;
  model: string;
  timeout_sec: number;
}

export interface RuntimeSettings {
  default_parser: string;
  mineru_backend: string;
  mineru_batch_pages: number;
  cloud_vlm: CloudVLMConfig;
}

export interface CloudPreset {
  id: string;
  label: string;
  api_base: string;
  default_model: string;
}

export interface FontSlotMapping {
  songti: string;
  heiti: string;
  fangsong: string;
  kaiti: string;
  yahei: string;
  serif_en: string;
  sans_en: string;
  mono: string;
}

export interface CustomFontItem {
  filename: string;
  size_kb: number;
  families: string[];
}

export interface FontsInfo {
  slot_mapping: FontSlotMapping;
  slot_labels: Record<string, string>;
  custom_fonts: CustomFontItem[];
  available_families: string[];
  classifier: {
    trained: boolean;
    size_mb: number;
    device: string;
    retraining: boolean;
    epoch?: number;
    total_epochs?: number;
    current_metrics?: Record<string, number>;
    last_error: string | null;
    metrics: Record<string, number | string>;
  };
}

export interface ExportResult {
  project_id: string;
  download_url: string;
  expected_pages: number;
  actual_pages: number;
  page_lock_verified: boolean;
  bookmark_count: number;
  overflow_pages: number[];
}

export interface HealthInfo {
  status: string;
  app: string;
  gpu: {
    cuda_available: boolean;
    gpu_name: string | null;
  };
}
