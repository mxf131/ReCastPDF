"""Pluggable document parser adapter interfaces and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal, Optional

from app.models.ir import BBox


RawBlockKind = Literal[
    "title",
    "text",
    "table",
    "formula",
    "figure",
    "code",
    "header",
    "footer",
    "page_number",
    "footnote",
    "caption",
]


@dataclass
class RawBlock:
    kind: RawBlockKind
    bbox: BBox
    text: str = ""
    html: str = ""
    latex: str = ""
    caption: str = ""
    notes: list[str] = field(default_factory=list)
    confidence: float = 0.95


@dataclass
class RawParsedPage:
    page_index: int
    width: float
    height: float
    blocks: list[RawBlock] = field(default_factory=list)


class ParserAdapter(ABC):
    """Unified interface for local document parsing engines (MinerU, PaddleOCR-VL, dots.ocr, etc.)."""

    name: str = "base"

    @abstractmethod
    def parse_pages(
        self,
        page_images: list[Path],
        work_dir: Path,
        page_indices: Optional[list[int]] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> list[RawParsedPage]:
        """Parse a batch of preprocessed single-page images into RawParsedPage items."""
        raise NotImplementedError


def get_parser(name: str, **kwargs) -> ParserAdapter:
    normalized = (name or "mineru").strip().lower()
    if normalized == "mineru":
        from app.parsers.mineru_adapter import MinerUAdapter

        return MinerUAdapter(**kwargs)
    if normalized == "mock":
        from app.parsers.mock_adapter import MockParserAdapter

        return MockParserAdapter()
    raise ValueError(f"Unsupported parser backend '{name}'. Available: mineru, mock")
