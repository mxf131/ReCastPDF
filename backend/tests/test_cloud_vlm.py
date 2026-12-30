"""Unit tests for Phase 4 OpenAI-compatible Cloud VLM service using httpx.MockTransport."""

import json
from pathlib import Path
import cv2
import httpx
import numpy as np
import pytest

from app.models.ir import BBox
from app.services.cloud_vlm import CloudVLMConfig, CloudVLMService


def _make_mock_transport(reply_content: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers.get("Authorization") == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": reply_content}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_cloud_vlm_connection_and_region_refinement(tmp_path: Path):
    img_path = tmp_path / "page.png"
    img = np.full((600, 500, 3), 255, dtype=np.uint8)
    cv2.putText(img, "TABLE 1", (50, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    cv2.imwrite(str(img_path), img)

    cfg = CloudVLMConfig(api_base="https://mock.example/v1", api_key="test-key", model="qwen-vl-max")

    # Test connection
    svc_ok = CloudVLMService(transport=_make_mock_transport("OK"))
    conn = await svc_ok.test_connection(cfg)
    assert conn["ok"] is True
    assert conn["reply"] == "OK"

    # Test fenced JSON table refinement
    table_reply = (
        "```json\n"
        + json.dumps(
            {
                "caption": "表 2 化学成分",
                "html": "<table><tr><th>元素</th><th>含量/%</th></tr><tr><td>C</td><td>≤0.20</td></tr></table>",
                "notes": ["注：质量分数。"],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    svc_tbl = CloudVLMService(transport=_make_mock_transport(table_reply))
    res = await svc_tbl.refine_region(img_path, BBox(x0=0.05, y0=0.1, x1=0.95, y1=0.5), "table", cfg)
    assert res["result"]["caption"] == "表 2 化学成分"
    assert "≤0.20" in res["result"]["html"]


@pytest.mark.asyncio
async def test_cloud_vlm_full_page_refinement(tmp_path: Path):
    img_path = tmp_path / "full.png"
    cv2.imwrite(str(img_path), np.full((800, 600, 3), 255, dtype=np.uint8))

    cfg = CloudVLMConfig(api_base="https://mock.example/v1", api_key="test-key", model="qwen-vl-max")
    page_reply = json.dumps(
        [
            {"kind": "title", "bbox": [0.1, 0.08, 0.6, 0.13], "text": "3 术语和定义"},
            {"kind": "formula", "bbox": [0.2, 0.2, 0.8, 0.28], "latex": r"\eta = \frac{P_2}{P_1} \times 100\%"},
        ],
        ensure_ascii=False,
    )
    svc = CloudVLMService(transport=_make_mock_transport(page_reply))
    blocks, meta = await svc.refine_full_page(img_path, cfg)
    assert len(blocks) == 2
    assert blocks[0].kind == "title"
    assert blocks[1].kind == "formula"
    assert "latency_ms" in meta
