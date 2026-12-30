"""OpenAI-compatible multimodal Cloud VLM service for region-level and full-page refinement."""

from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Any, Optional

import cv2
import httpx
from pydantic import BaseModel, Field

from app.models.ir import BBox, BlockType
from app.parsers.base import RawBlock, RawBlockKind
from app.pipeline.figures import crop_normalized_bbox


CLOUD_PROVIDER_PRESETS: list[dict[str, str]] = [
    {
        "id": "dashscope",
        "label": "阿里云百炼 (Qwen-VL)",
        "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-vl-max",
    },
    {
        "id": "siliconflow",
        "label": "硅基流动 (SiliconFlow)",
        "api_base": "https://api.siliconflow.cn/v1",
        "default_model": "Qwen/Qwen2.5-VL-72B-Instruct",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "api_base": "https://api.openai.com/v1",
        "default_model": "gpt-4o",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "api_base": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-pro",
    },
    {
        "id": "custom",
        "label": "自定义 OpenAI 兼容端点",
        "api_base": "http://127.0.0.1:8000/v1",
        "default_model": "qwen2.5-vl",
    },
]


class CloudVLMConfig(BaseModel):
    api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    api_key: str = ""
    model: str = "qwen-vl-max"
    timeout_sec: float = Field(default=120.0, ge=5.0, le=600.0)


def _encode_bgr_to_data_url(img_bgr, max_side: int = 1800) -> str:
    h, w = img_bgr.shape[:2]
    longest = max(h, w)
    if longest > max_side:
        scale = max_side / float(longest)
        img_bgr = cv2.resize(img_bgr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img_bgr)
    if not ok:
        raise RuntimeError("Failed to encode image to PNG for Cloud VLM request")
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def extract_json_payload(raw_text: str) -> Any:
    """Robustly extract JSON object/array from VLM responses (handles ```json fences)."""
    s = (raw_text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.IGNORECASE)
    if fence:
        s = fence.group(1).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # Fallback: locate outermost {...} or [...]
        m_obj = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", s)
        if m_obj:
            return json.loads(m_obj.group(1))
        raise ValueError(f"Cloud VLM returned non-JSON content: {raw_text[:240]}")


def _build_region_prompt(target_type: str) -> str:
    t = target_type.lower()
    if t == "table":
        return (
            "你是中国国家标准(GB/T)高精度数字化校对专家。请严格逐字逐数识别图片中的表格，"
            "严禁篡改小数点、正负号(±)、单位、大于等于(≥/≤)和合并单元格结构。\n"
            "仅输出合法 JSON（不要附加解释）：\n"
            '{"caption": "表题(若无则空字符串)", "html": "<table>...</table>(精确保留rowspan与colspan)", "notes": ["表注1"]}'
        )
    if t == "formula":
        return (
            "你是中国国家标准数学公式与化学方程式识别专家。请严格识别图片中的公式，"
            "数学公式用标准 LaTeX，化学方程式用标准 LaTeX（如 \\mathrm{2H_2O_2} \\xrightarrow{\\mathrm{MnO_2}} \\mathrm{2H_2O + O_2 \\uparrow} 或 \\ce{...}），"
            "不要包含外层 $$ 符号。\n"
            "仅输出合法 JSON：\n"
            '{"latex": "LaTeX表达式", "formula_kind": "math或chemical", "formula_number": "右侧编号如(1)，若无则空"}'
        )
    if t in ("cover", "cover_meta"):
        return (
            "你是中国国家标准与行业标准封面识别专家。请提取图片中的标准封面元数据，严格按原文转录日期与编号。\n"
            "仅输出合法 JSON：\n"
            '{"banner_title": "", "standard_code": "", "replaces_code": "", "ics_code": "", "ccs_code": "", '
            '"title_cn": "", "title_en": "", "issue_date": "", "implement_date": "", "issuing_body": ""}'
        )
    return (
        "你是中国国家标准高精度文字与印刷字体校对专家。请严格逐字逐标点转录图片中的所有文字内容，"
        "保留原有段落换行、编号、上下标数字、小数点和符号，严禁改写、省略或臆造；"
        "同时判断字体大类(songti/heiti/fangsong/kaiti/yahei/mono)、是否加粗(bold)、是否斜体(italic)和对齐方式(left/center/right/justify)。\n"
        '仅输出合法 JSON：{"text": "逐字转录后的文本", "font_slot": "songti", "bold": false, "italic": false, "align": "left"}'
    )


FULL_PAGE_PROMPT = (
    "你是中国国家标准(GB/T)整页版面解析与校对专家。请按从上到下的阅读顺序提取整页所有元素，"
    "所有坐标 bbox 使用归一化范围 [0, 1]（[x0, y0, x1, y1]）。严禁篡改数值、小数点、单位或条款编号。\n"
    "每个元素的 kind 取值限定为: title, text, table, formula, figure, code, header, footer, page_number, footnote。\n"
    "仅输出合法 JSON 数组：\n"
    '[{"kind": "title", "bbox": [0.1, 0.1, 0.6, 0.14], "text": "1 范围", "html": "", "latex": "", "caption": "", "notes": []}]'
)


class CloudVLMService:
    """Client for OpenAI-compatible multimodal chat completion endpoints."""

    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self._transport = transport

    def _endpoint(self, cfg: CloudVLMConfig) -> str:
        base = cfg.api_base.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    async def _post_chat(self, cfg: CloudVLMConfig, messages: list[dict[str, Any]], max_tokens: int = 4096) -> tuple[str, dict[str, Any]]:
        if not cfg.api_key.strip():
            raise ValueError("未配置云端 API Key，请先在工作台设置中填写有效的 API Key")
        headers = {
            "Authorization": f"Bearer {cfg.api_key.strip()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": cfg.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": max_tokens,
        }
        async with httpx.AsyncClient(timeout=cfg.timeout_sec, transport=self._transport) as client:
            resp = await client.post(self._endpoint(cfg), headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"云端 VLM 接口返回 HTTP {resp.status_code}: {resp.text[:400]}")
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"云端 VLM 返回空 choices: {data}")
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        usage = data.get("usage") or {}
        return str(content), usage

    async def test_connection(self, cfg: CloudVLMConfig) -> dict[str, Any]:
        t0 = time.perf_counter()
        messages = [{"role": "user", "content": "请回复 OK 两个字母。"}]
        reply, usage = await self._post_chat(cfg, messages, max_tokens=16)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "model": cfg.model,
            "reply": reply.strip()[:80],
            "latency_ms": elapsed_ms,
            "usage": usage,
        }

    async def refine_region(
        self,
        image_path: Path,
        bbox: BBox,
        target_type: str,
        cfg: CloudVLMConfig,
    ) -> dict[str, Any]:
        img_bgr = cv2.imread(str(image_path))
        if img_bgr is None:
            raise FileNotFoundError(f"无法读取页面图像: {image_path}")
        crop = crop_normalized_bbox(img_bgr, bbox, pad_px=12)
        data_url = _encode_bgr_to_data_url(crop, max_side=1600)
        prompt = _build_region_prompt(target_type)

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ]
        t0 = time.perf_counter()
        raw_reply, usage = await self._post_chat(cfg, messages, max_tokens=4096)
        parsed = extract_json_payload(raw_reply)
        if not isinstance(parsed, dict):
            raise ValueError("局部精修返回值不是 JSON 对象")
        return {
            "result": parsed,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "usage": usage,
        }

    async def refine_full_page(
        self,
        image_path: Path,
        cfg: CloudVLMConfig,
    ) -> tuple[list[RawBlock], dict[str, Any]]:
        img_bgr = cv2.imread(str(image_path))
        if img_bgr is None:
            raise FileNotFoundError(f"无法读取页面图像: {image_path}")
        data_url = _encode_bgr_to_data_url(img_bgr, max_side=1800)

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": FULL_PAGE_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ]
        t0 = time.perf_counter()
        raw_reply, usage = await self._post_chat(cfg, messages, max_tokens=6144)
        items = extract_json_payload(raw_reply)
        if isinstance(items, dict) and "blocks" in items:
            items = items["blocks"]
        if not isinstance(items, list):
            raise ValueError("整页精修返回值不是 JSON 数组")

        valid_kinds = {"title", "text", "table", "formula", "figure", "code", "header", "footer", "page_number", "footnote", "caption"}
        blocks: list[RawBlock] = []
        for idx, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            raw_kind = str(it.get("kind") or "text").lower()
            kind: RawBlockKind = raw_kind if raw_kind in valid_kinds else "text"  # type: ignore[assignment]
            bb = it.get("bbox") or [0.08, min(0.9, idx * 0.08), 0.92, min(0.98, (idx + 1) * 0.08)]
            if len(bb) < 4:
                bb = [0.08, 0.08, 0.92, 0.2]
            x0, y0, x1, y1 = [max(0.0, min(1.0, float(v))) for v in bb[:4]]
            x0, x1 = sorted((x0, x1))
            y0, y1 = sorted((y0, y1))
            bbox = BBox(x0=x0, y0=y0, x1=max(x1, min(1.0, x0 + 0.01)), y1=max(y1, min(1.0, y0 + 0.01)))
            blocks.append(
                RawBlock(
                    kind=kind,
                    bbox=bbox,
                    text=str(it.get("text") or ""),
                    html=str(it.get("html") or ""),
                    latex=str(it.get("latex") or ""),
                    caption=str(it.get("caption") or ""),
                    notes=[str(n) for n in (it.get("notes") or [])],
                    confidence=0.98,
                )
            )
        meta = {"latency_ms": int((time.perf_counter() - t0) * 1000), "usage": usage}
        return blocks, meta
