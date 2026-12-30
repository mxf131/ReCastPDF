"""Deterministic fast MockParserAdapter for automated tests and UI development without GPU."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from app.models.ir import BBox
from app.parsers.base import ParserAdapter, RawBlock, RawParsedPage


class MockParserAdapter(ParserAdapter):
    name = "mock"

    def parse_pages(
        self,
        page_images: list[Path],
        work_dir: Path,
        page_indices: Optional[list[int]] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> list[RawParsedPage]:
        indices = page_indices if page_indices is not None else list(range(len(page_images)))
        results: list[RawParsedPage] = []

        for local_i, idx in enumerate(indices):
            if idx == 0:
                blocks = [
                    RawBlock(kind="text", bbox=BBox(x0=0.10, y0=0.06, x1=0.38, y1=0.11), text="ICS 01.120\nCCS A 00"),
                    RawBlock(kind="title", bbox=BBox(x0=0.15, y0=0.12, x1=0.85, y1=0.19), text="中华人民共和国国家标准"),
                    RawBlock(
                        kind="text",
                        bbox=BBox(x0=0.55, y0=0.21, x1=0.90, y1=0.27),
                        text="GB/T 1.1—2020\n代替 GB/T 1.1—2009",
                    ),
                    RawBlock(
                        kind="title",
                        bbox=BBox(x0=0.12, y0=0.36, x1=0.88, y1=0.45),
                        text="标准化工作导则 第1部分：标准化文件的结构和起草规则",
                    ),
                    RawBlock(
                        kind="text",
                        bbox=BBox(x0=0.12, y0=0.46, x1=0.88, y1=0.52),
                        text="Directives for standardization — Part 1: Rules for the structure and drafting of standardizing documents",
                    ),
                    RawBlock(
                        kind="text",
                        bbox=BBox(x0=0.10, y0=0.76, x1=0.90, y1=0.82),
                        text="2020-03-31 发布    2020-10-01 实施",
                    ),
                    RawBlock(
                        kind="text",
                        bbox=BBox(x0=0.20, y0=0.86, x1=0.80, y1=0.94),
                        text="国家市场监督管理总局\n国家标准化管理委员会  发布",
                    ),
                ]
            elif idx == 1:
                blocks = [
                    RawBlock(kind="header", bbox=BBox(x0=0.10, y0=0.03, x1=0.90, y1=0.07), text="GB/T 1.1—2020"),
                    RawBlock(kind="title", bbox=BBox(x0=0.35, y0=0.10, x1=0.65, y1=0.15), text="目  次"),
                    RawBlock(kind="text", bbox=BBox(x0=0.10, y0=0.18, x1=0.90, y1=0.22), text="前言 …… II"),
                    RawBlock(kind="text", bbox=BBox(x0=0.10, y0=0.23, x1=0.90, y1=0.27), text="1 范围 …… 1"),
                    RawBlock(kind="text", bbox=BBox(x0=0.10, y0=0.28, x1=0.90, y1=0.32), text="2 规范性引用文件 …… 1"),
                    RawBlock(kind="page_number", bbox=BBox(x0=0.45, y0=0.93, x1=0.55, y1=0.97), text="I"),
                ]
            else:
                body_num = str(max(1, idx - 1))
                blocks = [
                    RawBlock(kind="header", bbox=BBox(x0=0.10, y0=0.03, x1=0.90, y1=0.07), text="GB/T 1.1—2020"),
                    RawBlock(kind="title", bbox=BBox(x0=0.10, y0=0.10, x1=0.60, y1=0.14), text=f"{idx - 1} 技术要求与试验方法"),
                    RawBlock(
                        kind="text",
                        bbox=BBox(x0=0.10, y0=0.16, x1=0.90, y1=0.25),
                        text=f"本文件规定了第 {body_num} 页对应的通用技术要求、检验规则及公差计算公式。",
                    ),
                    RawBlock(
                        kind="formula",
                        bbox=BBox(x0=0.20, y0=0.27, x1=0.80, y1=0.34),
                        latex=r"\sigma = \frac{F}{A_0} \pm 0.05",
                        text=r"\sigma = \frac{F}{A_0} \pm 0.05",
                    ),
                    RawBlock(
                        kind="formula",
                        bbox=BBox(x0=0.18, y0=0.36, x1=0.82, y1=0.43),
                        latex=r"\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}",
                        text=r"\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}",
                    ),
                    RawBlock(
                        kind="table",
                        bbox=BBox(x0=0.10, y0=0.46, x1=0.90, y1=0.68),
                        caption=f"表 {body_num} 关键性能指标要求",
                        html=(
                            "<table><thead><tr><th rowspan='2'>项目</th><th colspan='2'>限值要求</th></tr>"
                            "<tr><th>A 级</th><th>B 级</th></tr></thead>"
                            "<tbody><tr><td>抗拉强度 / MPa</td><td>≥ 450</td><td>≥ 380</td></tr>"
                            "<tr><td>断后伸长率 / %</td><td>≥ 18.0</td><td>≥ 15.0</td></tr></tbody></table>"
                        ),
                        notes=["注：试验温度为 (23 ± 2) ℃。"],
                    ),
                    RawBlock(
                        kind="figure",
                        bbox=BBox(x0=0.18, y0=0.71, x1=0.82, y1=0.88),
                        caption=f"图 {body_num} 试样结构示意图",
                    ),
                    RawBlock(kind="page_number", bbox=BBox(x0=0.82, y0=0.93, x1=0.90, y1=0.97), text=body_num),
                ]
            results.append(RawParsedPage(page_index=idx, width=2480.0, height=3508.0, blocks=blocks))
            if progress_cb:
                progress_cb(local_i + 1, len(indices))

        return results
