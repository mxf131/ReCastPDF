"""Self-supervised synthetic scan dataset generator & RTX 5070 trainer for PrintedFontNet.

Synthesizes scan-degraded Chinese + Latin/numeric text lines from installed Windows fonts
and user-uploaded fonts in E:\\work\\PDF2R\\data\\fonts, training a ~5 MB CNN in ~60 seconds.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
import torch
import torch.nn as nn
from PIL import Image, ImageDraw, ImageFont
from torch.utils.data import DataLoader, Dataset

from app.config import enforce_e_drive_caches, settings
from app.models.ir import FontSlot
from app.vision.font_classifier import (
    CJK_FAMILY_CLASSES,
    DEFAULT_METRICS_PATH,
    DEFAULT_MODEL_PATH,
    PrintedFontNet,
    prepare_line_patch,
)


GB_CORPUS_SNIPPETS = [
    "本文件确立了标准化文件的结构及其起草的总体原则和要求",
    "中华人民共和国国家标准机械行业标准化工安全规范技术条件",
    "规范性引用文件术语和定义技术要求试验方法检验规则标志包装",
    "抗拉强度断后伸长率屈服强度冲击韧性布氏硬度洛氏硬度测定",
    "化学成分分析试验温度相对湿度大气压力恒温恒湿烘箱干燥器",
    "附录规范性资料性校准装置试样尺寸公差配合表面粗糙度要求",
    "当采用其他等效测定方法发生争议时应以本文件仲裁方法为准",
    "主要力学性能电气绝缘耐压耐腐蚀耐磨损性能指标限值要求表",
    "材料表面不应有裂纹折叠结疤分层气泡划伤锈蚀及夹杂等缺陷",
    "安全防护环保监测工业制造质量验收出厂检验型式检验抽样方案",
    "测定结果保留两位有效数字允许相对偏差绝对误差不确定度评定",
    "样品经烘干至恒重冷却至室温后精密称量置于干燥皿中保存备用",
    "通信协议数据帧长度校验码传输速率接口定义消息格式时序流程",
    "前言目次引言参考文献索引编制说明起草单位主要起草人审查会",
    "国家市场监督管理总局国家标准化管理委员会联合发布实施日期",
    "设备运行期间应定期检查紧固件松动密封件老化润滑油液位状态",
    "试验前应对仪器仪表进行计量检定确保在有效检定周期内正常工作",
    "试件安装位置应保持垂直对中施加荷载应均匀平稳避免冲击振动",
    "所有测量数据记录表格应字迹清晰完整妥善归档保存至少五年整",
    "包装箱外表面应清晰标注产品名称型号规格数量净重毛重防潮字样",
]


def discover_training_fonts(custom_fonts_dir: Optional[Path] = None) -> dict[int, list[tuple[Path, bool, bool]]]:
    """Map class index -> list of (font_path, is_native_bold, is_native_italic)."""
    win_fonts = Path(r"C:\Windows\Fonts")
    candidates: dict[FontSlot, list[tuple[str, bool, bool]]] = {
        FontSlot.SONGTI: [
            ("simsun.ttc", False, False),
            ("STSONG.TTF", False, False),
            ("NotoSerifSC-VF.ttf", False, False),
        ],
        FontSlot.HEITI: [
            ("simhei.ttf", False, False),
            ("STXIHEI.TTF", False, False),
        ],
        FontSlot.FANGSONG: [
            ("simfang.ttf", False, False),
            ("STFANGSO.TTF", False, False),
        ],
        FontSlot.KAITI: [
            ("simkai.ttf", False, False),
            ("STKAITI.TTF", False, False),
        ],
        FontSlot.YAHEI: [
            ("msyh.ttc", False, False),
            ("msyhbd.ttc", True, False),
            ("Deng.ttf", False, False),
            ("Dengb.ttf", True, False),
            ("SourceHanSansSC-Regular.otf", False, False),
        ],
        FontSlot.MONO: [
            ("consola.ttf", False, False),
            ("consolab.ttf", True, False),
            ("consolai.ttf", False, True),
            ("consolaz.ttf", True, True),
            ("cour.ttf", False, False),
            ("courbd.ttf", True, False),
            ("CascadiaMono.ttf", False, False),
        ],
    }

    by_class: dict[int, list[tuple[Path, bool, bool]]] = {i: [] for i in range(len(CJK_FAMILY_CLASSES))}
    for cls_idx, slot in enumerate(CJK_FAMILY_CLASSES):
        for fname, is_b, is_i in candidates[slot]:
            p = win_fonts / fname
            if p.exists():
                by_class[cls_idx].append((p, is_b, is_i))

    # Also incorporate user-uploaded custom fonts in E:\work\PDF2R\data\fonts
    cdir = custom_fonts_dir or settings.custom_fonts_root
    if cdir.exists():
        for fp in cdir.iterdir():
            if fp.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
                continue
            low = fp.name.lower()
            is_b = any(k in low for k in ("bold", "bd", "heavy", "cu"))
            is_i = any(k in low for k in ("italic", "oblique", "xie"))
            if any(k in low for k in ("fang", "fs", "仿宋")):
                slot = FontSlot.FANGSONG
            elif any(k in low for k in ("kai", "kt", "楷")):
                slot = FontSlot.KAITI
            elif any(k in low for k in ("hei", "ht", "黑", "sans")):
                slot = FontSlot.HEITI
            elif any(k in low for k in ("yahei", "yh", "雅黑", "deng")):
                slot = FontSlot.YAHEI
            elif any(k in low for k in ("mono", "code", "consol", "cour")):
                slot = FontSlot.MONO
            else:
                slot = FontSlot.SONGTI
            by_class[CJK_FAMILY_CLASSES.index(slot)].append((fp, is_b, is_i))

    return by_class


def _synthesize_sample(
    font_path: Path,
    native_bold: bool,
    native_italic: bool,
    target_bold: bool,
    target_italic: bool,
    rng: random.Random,
    is_mono: bool = False,
) -> np.ndarray:
    """Render a realistic scan-degraded line crop and return a 64x192 float32 patch."""
    if is_mono:
        base = rng.choice(
            [
                "uint32_t frame_len = 0x00FF; // CRC-16",
                "FrameHeader ::= SEQUENCE { version INTEGER }",
                "def check_limit(val: float) -> bool: return val >= 0.05",
                "HTTP/1.1 200 OK | Content-Type: application/json",
                "struct GB_Packet { int id; double sigma; };",
            ]
        )
    else:
        base = rng.choice(GB_CORPUS_SNIPPETS)
        start = rng.randint(0, max(0, len(base) - 8))
        length = rng.randint(4, min(14, len(base) - start))
        base = base[start : start + length].strip() or base[:8]

    font_px = rng.randint(24, 48)
    try:
        font = ImageFont.truetype(str(font_path), font_px)
    except Exception:
        font = ImageFont.load_default()

    canvas = Image.new("L", (460, 100), 255)
    draw = ImageDraw.Draw(canvas)
    stroke_w = 1 if (target_bold and not native_bold) else 0
    ink_val = rng.randint(5, 45)
    draw.text((24, 24), base, fill=ink_val, font=font, stroke_width=stroke_w, stroke_fill=ink_val)
    arr = np.array(canvas, dtype=np.uint8)

    # Synthetic italic shear if needed
    if target_italic and not native_italic:
        shear = rng.uniform(0.18, 0.28)
        m = np.array([[1.0, -shear, shear * 50.0], [0.0, 1.0, 0.0]], dtype=np.float32)
        arr = cv2.warpAffine(arr, m, (arr.shape[1], arr.shape[0]), borderValue=255, flags=cv2.INTER_CUBIC)

    # Realistic scan degradations
    # 1. Slight rotation
    angle = rng.uniform(-1.5, 1.5)
    if abs(angle) > 0.2:
        rm = cv2.getRotationMatrix2D((arr.shape[1] / 2.0, arr.shape[0] / 2.0), angle, 1.0)
        arr = cv2.warpAffine(arr, rm, (arr.shape[1], arr.shape[0]), borderValue=255, flags=cv2.INTER_CUBIC)

    # 2. DPI downscale/upscale blur
    if rng.random() < 0.65:
        scale = rng.uniform(0.45, 0.85)
        small = cv2.resize(arr, (max(8, int(arr.shape[1] * scale)), max(8, int(arr.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        arr = cv2.resize(small, (arr.shape[1], arr.shape[0]), interpolation=cv2.INTER_CUBIC)

    # 3. Gaussian blur
    if rng.random() < 0.55:
        sigma = rng.uniform(0.35, 1.05)
        arr = cv2.GaussianBlur(arr, (3, 3), sigma)

    # 4. Morphological bold jitter or erosion (simulates photocopy toner spread/fading)
    if target_bold and not native_bold and rng.random() < 0.5:
        arr = cv2.erode(arr, np.ones((2, 2), np.uint8), iterations=1)

    # 5. Mild scan noise + uneven gray background
    if rng.random() < 0.6:
        noise = np.random.normal(0, rng.uniform(2.0, 9.0), arr.shape)
        arr = np.clip(arr.astype(np.float32) + noise, 0, 255).astype(np.uint8)

    return prepare_line_patch(arr)


class SyntheticFontDataset(Dataset):
    def __init__(self, samples: list[tuple[np.ndarray, int, float, float]]) -> None:
        self.samples = samples

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int):
        patch, fam, bold, italic = self.samples[idx]
        return (
            torch.from_numpy(patch[None, :, :]),
            torch.tensor(fam, dtype=torch.long),
            torch.tensor(bold, dtype=torch.float32),
            torch.tensor(italic, dtype=torch.float32),
        )


def build_dataset(
    fonts_by_class: dict[int, list[tuple[Path, bool, bool]]],
    samples_per_class: int = 1200,
    seed: int = 42,
) -> tuple[SyntheticFontDataset, SyntheticFontDataset]:
    rng = random.Random(seed)
    np.random.seed(seed)
    all_samples: list[tuple[np.ndarray, int, float, float]] = []

    for cls_idx, font_list in fonts_by_class.items():
        if not font_list:
            continue
        is_mono = CJK_FAMILY_CLASSES[cls_idx] == FontSlot.MONO
        for _ in range(samples_per_class):
            fpath, nat_b, nat_i = rng.choice(font_list)
            t_bold = True if nat_b else (rng.random() < 0.35)
            t_italic = True if nat_i else (rng.random() < 0.25)
            patch = _synthesize_sample(fpath, nat_b, nat_i, t_bold, t_italic, rng, is_mono=is_mono)
            all_samples.append((patch, cls_idx, 1.0 if t_bold else 0.0, 1.0 if t_italic else 0.0))

    rng.shuffle(all_samples)
    split = int(len(all_samples) * 0.88)
    return SyntheticFontDataset(all_samples[:split]), SyntheticFontDataset(all_samples[split:])


def train_font_classifier(
    epochs: int = 12,
    samples_per_class: int = 1200,
    batch_size: int = 96,
    lr: float = 1.5e-3,
    output_path: Optional[Path] = None,
    custom_fonts_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[int, int, dict], None]] = None,
) -> dict:
    """Train PrintedFontNet on GPU (RTX 5070) and atomically save checkpoint + metrics."""
    enforce_e_drive_caches()
    t0 = time.perf_counter()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    fonts_by_class = discover_training_fonts(custom_fonts_dir)
    train_ds, val_ds = build_dataset(fonts_by_class, samples_per_class=samples_per_class)
    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True, num_workers=0, pin_memory=(device.type == "cuda"))
    val_loader = DataLoader(val_ds, batch_size=batch_size, shuffle=False, num_workers=0)

    model = PrintedFontNet(num_families=len(CJK_FAMILY_CLASSES)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs)
    ce_loss = nn.CrossEntropyLoss(label_smoothing=0.04)
    bce_loss = nn.BCEWithLogitsLoss()

    best_score = -1.0
    best_state = None
    best_metrics = {}

    for epoch in range(1, epochs + 1):
        model.train()
        for x, y_fam, y_b, y_i in train_loader:
            x = x.to(device, non_blocking=True)
            y_fam = y_fam.to(device, non_blocking=True)
            y_b = y_b.to(device, non_blocking=True)
            y_i = y_i.to(device, non_blocking=True)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(device_type=device.type, enabled=(device.type == "cuda")):
                lf, lb, li = model(x)
                loss = ce_loss(lf, y_fam) + 0.65 * bce_loss(lb, y_b) + 0.65 * bce_loss(li, y_i)
            loss.backward()
            optimizer.step()
        scheduler.step()

        # Validation
        model.eval()
        fam_ok = bold_ok = ital_ok = total = 0
        with torch.no_grad():
            for x, y_fam, y_b, y_i in val_loader:
                x = x.to(device)
                lf, lb, li = model(x)
                fam_pred = lf.argmax(dim=-1).cpu()
                b_pred = (torch.sigmoid(lb).cpu() >= 0.5).float()
                i_pred = (torch.sigmoid(li).cpu() >= 0.5).float()
                fam_ok += int((fam_pred == y_fam).sum().item())
                bold_ok += int((b_pred == y_b).sum().item())
                ital_ok += int((i_pred == y_i).sum().item())
                total += len(y_fam)

        fam_acc = fam_ok / max(1, total)
        bold_acc = bold_ok / max(1, total)
        ital_acc = ital_ok / max(1, total)
        score = fam_acc * 0.6 + bold_acc * 0.2 + ital_acc * 0.2
        epoch_metrics = {
            "val_family_acc": round(fam_acc, 4),
            "val_bold_acc": round(bold_acc, 4),
            "val_italic_acc": round(ital_acc, 4),
        }
        print(f"[Epoch {epoch:02d}/{epochs}] val_family={fam_acc:.4f} val_bold={bold_acc:.4f} val_italic={ital_acc:.4f}")
        if progress_cb:
            progress_cb(epoch, epochs, epoch_metrics)
        if score > best_score:
            best_score = score
            best_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
            best_metrics = epoch_metrics

    dest = output_path or DEFAULT_MODEL_PATH
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".pt.tmp")
    torch.save(best_state, str(tmp))
    tmp.replace(dest)

    elapsed = round(time.perf_counter() - t0, 1)
    summary = {
        **best_metrics,
        "epochs": epochs,
        "train_samples": len(train_ds),
        "val_samples": len(val_ds),
        "elapsed_sec": elapsed,
        "device": str(device),
        "size_mb": round(dest.stat().st_size / (1024 * 1024), 2),
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }
    DEFAULT_METRICS_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[PDF2R FontClassifier] Saved:", dest, summary)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--samples-per-class", type=int, default=1200)
    ap.add_argument("--batch-size", type=int, default=96)
    args = ap.parse_args()
    train_font_classifier(epochs=args.epochs, samples_per_class=args.samples_per_class, batch_size=args.batch_size)
