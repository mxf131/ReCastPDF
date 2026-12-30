"""Unit tests for Phase 2: GB/T structurer, chemical/table parsing, anomalies, and resumable worker."""

from pathlib import Path
import pymupdf as fitz
from sqlalchemy.orm import sessionmaker

from app.db.database import init_db, make_engine
from app.db.models import PageRecord, ProjectRecord
from app.models.ir import BBox, BlockType, PageLayoutMode, PreprocessOptions
from app.parsers.base import RawBlock, RawParsedPage
from app.pipeline.anomaly import detect_page_anomalies
from app.pipeline.gbt_structurer import (
    classify_heading,
    convert_ce_to_mitex_latex,
    extract_cover_metadata,
    parse_html_table,
)
from app.services.project_store import ProjectStore
from app.services.worker import PipelineWorker


def test_cover_metadata_gb_and_industry_standards():
    blocks = [
        RawBlock(kind="text", bbox=BBox(x0=0.1, y0=0.05, x1=0.4, y1=0.10), text="ICS 25.040\nCCS J 07"),
        RawBlock(kind="title", bbox=BBox(x0=0.1, y0=0.12, x1=0.9, y1=0.18), text="中华人民共和国机械行业标准"),
        RawBlock(kind="text", bbox=BBox(x0=0.5, y0=0.20, x1=0.9, y1=0.26), text="JB/T 10205—2021\n代替 JB/T 10205—2010"),
        RawBlock(kind="title", bbox=BBox(x0=0.1, y0=0.36, x1=0.9, y1=0.44), text="液压缸 通用技术条件"),
        RawBlock(kind="text", bbox=BBox(x0=0.1, y0=0.46, x1=0.9, y1=0.52), text="Hydraulic cylinder — General technical specifications"),
        RawBlock(kind="text", bbox=BBox(x0=0.1, y0=0.76, x1=0.9, y1=0.81), text="2021-05-17 发布  2021-10-01 实施"),
        RawBlock(kind="text", bbox=BBox(x0=0.2, y0=0.86, x1=0.8, y1=0.93), text="中华人民共和国工业和信息化部  发布"),
    ]
    is_cover, meta = extract_cover_metadata(blocks)
    assert is_cover is True
    assert meta.standard_code == "JB/T 10205—2021"
    assert meta.replaces_code == "代替 JB/T 10205—2010"
    assert "机械行业标准" in meta.banner_title
    assert meta.ics_code == "ICS 25.040"
    assert meta.title_cn == "液压缸 通用技术条件"
    assert meta.issue_date == "2021-05-17"
    assert meta.implement_date == "2021-10-01"


def test_clause_heading_and_chemical_and_table_parsing():
    assert classify_heading("1 范围", True) == (True, 1, "1")
    assert classify_heading("4.2.1 化学成分", False) == (True, 3, "4.2.1")
    assert classify_heading("附录 A（规范性）试验装置", True) == (True, 1, "附录A")
    assert classify_heading("A.2.1 校准步骤", True) == (True, 3, "A.2.1")

    chem = convert_ce_to_mitex_latex(r"\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}")
    assert r"\xrightarrow" in chem and r"H_{2}O_{2}" in chem and r"\uparrow" in chem

    td = parse_html_table(
        "<table><thead><tr><th rowspan='2'>指标</th><th colspan='2'>要求</th></tr>"
        "<tr><th>I型</th><th>II型</th></tr></thead><tbody><tr><td>密度</td><td>1.2</td><td>1.5</td></tr></tbody></table>",
        caption="表 3（续）",
        notes=["注1：常温测定。"],
    )
    assert td.is_continuation is True
    assert len(td.rows) == 3
    assert td.rows[0][0].rowspan == 2
    assert td.rows[0][1].colspan == 2


def test_resumable_worker_checkpoint_after_interruption(tmp_path: Path):
    store = ProjectStore(root=tmp_path / "projects")
    eng = make_engine(tmp_path / "pdf2r.db")
    init_db(eng)
    SessionMaker = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    pid, _ = store.create_project_dir("proj_resume")
    pdf_path = store.source_pdf_path(pid)
    doc = fitz.open()
    for i in range(6):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 100), f"GB/T 9999-2026 Page {i + 1}", fontsize=14)
    doc.save(pdf_path)
    doc.close()

    with SessionMaker() as db:
        db.add(
            ProjectRecord(
                id=pid,
                name="GB/T 9999 测试",
                filename="sample.pdf",
                status="queued",
                parser_name="mock",
                preprocess_options_json=PreprocessOptions(dpi=100, auto_split_double_page=False).model_dump_json(),
            )
        )
        db.commit()

    worker = PipelineWorker(session_factory=SessionMaker, store=store, batch_pages=2)
    # Run 1: stop mid-way after parsing 3 of 6 pages
    worker.process_project_sync(pid, stop_after_parsed_count=3)

    with SessionMaker() as db:
        proj = db.get(ProjectRecord, pid)
        assert proj is not None
        assert proj.status == "paused"
        assert proj.total_logical_pages == 6
        assert proj.completed_pages == 3

    # Run 2: resume from checkpoint without redoing already parsed pages
    worker.process_project_sync(pid)
    with SessionMaker() as db:
        proj = db.get(ProjectRecord, pid)
        assert proj is not None
        assert proj.status == "ready"
        assert proj.completed_pages == 6
        assert proj.anomaly_pages >= 1  # mock pages have merged tables & chemical formulas flagged

    p0 = store.load_page_ir(pid, 0)
    assert p0 is not None and p0.layout_mode == PageLayoutMode.COVER
    p2 = store.load_page_ir(pid, 2)
    assert p2 is not None and any(b.type == BlockType.TABLE for b in p2.blocks)
    assert len(detect_page_anomalies(p2, store.load_meta(pid))) >= 1

    worker.shutdown()
    eng.dispose()
