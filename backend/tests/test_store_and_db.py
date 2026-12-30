"""Unit tests for Phase 0 storage, DB WAL initialization, and Page-Centric IR."""

from pathlib import Path
from app.db.database import init_db, make_engine
from app.models.ir import BBox, BlockIR, BlockType, PageIR, StandardMeta
from app.services.project_store import ProjectStore


def test_project_store_atomic_page_checkpoint(tmp_path: Path):
    store = ProjectStore(root=tmp_path / "projects")
    pid, pdir = store.create_project_dir("testproj")
    assert pid == "testproj"
    assert (pdir / "ir").is_dir()

    meta = StandardMeta(standard_code="GB/T 1.1—2020", title_cn="标准化工作导则")
    store.save_meta(pid, meta)
    assert store.load_meta(pid).standard_code == "GB/T 1.1—2020"

    page = PageIR(
        page_index=0,
        source_pdf_page=0,
        blocks=[
            BlockIR(
                id="b1",
                type=BlockType.HEADING,
                bbox=BBox(x0=0.1, y0=0.1, x1=0.9, y1=0.15),
                text="1 范围",
                heading_level=1,
                clause_number="1",
            )
        ],
        status="parsed",
    )
    store.save_page_ir(pid, page)
    loaded = store.load_page_ir(pid, 0)
    assert loaded is not None
    assert loaded.blocks[0].text == "1 范围"
    assert len(store.list_page_irs(pid)) == 1


def test_sqlite_db_init(tmp_path: Path):
    db_file = tmp_path / "test.db"
    eng = make_engine(db_file)
    init_db(eng)
    assert db_file.exists()
    eng.dispose()
