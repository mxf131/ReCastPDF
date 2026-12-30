"""Custom font library discovery, upload management, and 8-slot typography mapping."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typst
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AppSettingRecord
from app.models.ir import FontSlot


ALLOWED_FONT_EXTS = {".ttf", ".otf", ".ttc"}
FONT_SLOTS_SETTING_KEY = "font_slot_mapping_v2"


DEFAULT_FALLBACK_CHAINS: dict[FontSlot, list[str]] = {
    FontSlot.SONGTI: ["SimSun", "STSong", "Noto Serif SC", "Source Han Serif SC", "Times New Roman"],
    FontSlot.HEITI: ["SimHei", "Source Han Sans SC", "Noto Sans SC", "Microsoft YaHei", "Arial"],
    FontSlot.FANGSONG: ["FangSong", "STFangsong", "SimSun", "Times New Roman"],
    FontSlot.KAITI: ["KaiTi", "STKaiti", "FangSong", "SimSun"],
    FontSlot.YAHEI: ["Microsoft YaHei", "Source Han Sans SC", "DengXian", "SimHei", "Arial"],
    FontSlot.SERIF_EN: ["Times New Roman", "Cambria", "Liberation Serif", "SimSun"],
    FontSlot.SANS_EN: ["Arial", "Segoe UI", "Helvetica", "SimHei"],
    FontSlot.MONO: ["Consolas", "Cascadia Mono", "Courier New", "SimSun"],
}

SLOT_LABELS_CN: dict[FontSlot, str] = {
    FontSlot.SONGTI: "宋体（正文/标准印刷）",
    FontSlot.HEITI: "黑体（标题/表题/图题）",
    FontSlot.FANGSONG: "仿宋（注释/公文/引文）",
    FontSlot.KAITI: "楷体（例/注/强调）",
    FontSlot.YAHEI: "无衬线雅黑（现代正文/图表）",
    FontSlot.SERIF_EN: "西文衬线（Times / 公式变量）",
    FontSlot.SANS_EN: "西文无衬线（Arial / 图标注）",
    FontSlot.MONO: "等宽字体（代码 / 通信报文）",
}


class FontSlotMapping(BaseModel):
    songti: str = "SimSun"
    heiti: str = "SimHei"
    fangsong: str = "FangSong"
    kaiti: str = "KaiTi"
    yahei: str = "Microsoft YaHei"
    serif_en: str = "Times New Roman"
    sans_en: str = "Arial"
    mono: str = "Consolas"

    def get_slot(self, slot: FontSlot) -> str:
        return str(getattr(self, slot.value, "SimSun") or "SimSun")


class FontManager:
    """Manages E:\\work\\PDF2R\\data\\fonts, Typst font discovery, and slot fallback resolution."""

    def __init__(self, custom_fonts_dir: Optional[Path] = None) -> None:
        self.custom_fonts_dir = (custom_fonts_dir or settings.custom_fonts_root).resolve()
        self.custom_fonts_dir.mkdir(parents=True, exist_ok=True)
        self._cached_families: Optional[list[str]] = None

    def invalidate_cache(self) -> None:
        self._cached_families = None

    def list_custom_font_files(self) -> list[dict]:
        items: list[dict] = []
        if not self.custom_fonts_dir.exists():
            return items
        for p in sorted(self.custom_fonts_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in ALLOWED_FONT_EXTS:
                # Inspect family names contained inside this uploaded font file
                fams: list[str] = []
                try:
                    f = typst.Fonts(include_system_fonts=False, font_paths=[str(p)])
                    fams = sorted(f.families() if callable(f.families) else f.families)
                except Exception:
                    pass
                items.append(
                    {
                        "filename": p.name,
                        "size_kb": round(p.stat().st_size / 1024.0, 1),
                        "families": fams,
                    }
                )
        return items

    def list_available_families(self, refresh: bool = False) -> list[str]:
        if self._cached_families is not None and not refresh:
            return self._cached_families
        fonts_obj = typst.Fonts(
            include_system_fonts=True,
            font_paths=[str(self.custom_fonts_dir)],
        )
        raw = fonts_obj.families() if callable(fonts_obj.families) else fonts_obj.families
        self._cached_families = sorted(set(str(x) for x in raw if x))
        return self._cached_families

    def save_uploaded_font(self, filename: str, content: bytes) -> dict:
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_FONT_EXTS:
            raise ValueError(f"仅支持上传 {', '.join(sorted(ALLOWED_FONT_EXTS))} 字体文件")
        if len(content) > 60 * 1024 * 1024:
            raise ValueError("单个字体文件不能超过 60 MB")
        safe_name = "".join(c if c.isalnum() or c in "-_.()（） " else "_" for c in Path(filename).name).strip()
        if not safe_name:
            safe_name = f"custom_font{ext}"
        dest = self.custom_fonts_dir / safe_name
        dest.write_bytes(content)
        self.invalidate_cache()
        fams: list[str] = []
        try:
            f = typst.Fonts(include_system_fonts=False, font_paths=[str(dest)])
            fams = sorted(f.families() if callable(f.families) else f.families)
        except Exception:
            pass
        return {"filename": dest.name, "size_kb": round(len(content) / 1024.0, 1), "families": fams}

    def delete_custom_font(self, filename: str) -> bool:
        target = (self.custom_fonts_dir / Path(filename).name).resolve()
        if not str(target).startswith(str(self.custom_fonts_dir.resolve())):
            raise ValueError("非法字体文件名")
        if target.exists():
            target.unlink()
            self.invalidate_cache()
            return True
        return False

    def load_slot_mapping(self, db: Optional[Session] = None) -> FontSlotMapping:
        if db is not None:
            rec = db.get(AppSettingRecord, FONT_SLOTS_SETTING_KEY)
            if rec:
                try:
                    return FontSlotMapping.model_validate(json.loads(rec.value))
                except Exception:
                    pass
        return FontSlotMapping()

    def save_slot_mapping(self, db: Session, mapping: FontSlotMapping) -> FontSlotMapping:
        payload = mapping.model_dump_json()
        rec = db.get(AppSettingRecord, FONT_SLOTS_SETTING_KEY)
        if rec:
            rec.value = payload
        else:
            db.add(AppSettingRecord(key=FONT_SLOTS_SETTING_KEY, value=payload))
        db.commit()
        return mapping

    def resolve_typst_font_chain(
        self,
        slot: FontSlot,
        custom_font_family: Optional[str] = None,
        mapping: Optional[FontSlotMapping] = None,
        is_latin_span: bool = False,
    ) -> list[str]:
        """Return ordered Typst font fallback list ensuring zero tofu glyphs & crisp CJK/Latin pairing."""
        m = mapping or FontSlotMapping()
        available = set(self.list_available_families())
        chain: list[str] = []

        def _push(name: Optional[str]) -> None:
            if not name:
                return
            if name not in chain and (not available or name in available):
                chain.append(name)

        if is_latin_span:
            # Pair Latin runs with serif/sans/mono matching the CJK style
            if slot == FontSlot.MONO:
                _push(m.mono)
            elif slot in (FontSlot.HEITI, FontSlot.YAHEI, FontSlot.SANS_EN):
                _push(m.sans_en)
            else:
                _push(m.serif_en)

        if custom_font_family:
            _push(custom_font_family)

        _push(m.get_slot(slot))
        for fb in DEFAULT_FALLBACK_CHAINS.get(slot, DEFAULT_FALLBACK_CHAINS[FontSlot.SONGTI]):
            _push(fb)

        # Ultimate fallback
        for tail in ("SimSun", "Times New Roman"):
            if tail not in chain:
                chain.append(tail)
        return chain


font_manager = FontManager()
