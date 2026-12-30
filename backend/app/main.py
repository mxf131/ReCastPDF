"""FastAPI application entrypoint for ReCastPDF Workbench."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import fonts as fonts_api, maintenance as maintenance_api, pages, projects, search as search_api, settings as settings_api, tasks
from app.api.deps import worker
from app.config import enforce_e_drive_caches, settings
from app.db.database import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    enforce_e_drive_caches()
    init_db()
    worker.events.bind_loop(asyncio.get_running_loop())
    yield
    worker.shutdown()


app = FastAPI(title="ReCastPDF — 扫描 PDF 高清矢量重铸工作台", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(projects.router)
app.include_router(pages.router)
app.include_router(search_api.router)
app.include_router(tasks.router)
app.include_router(settings_api.router)
app.include_router(fonts_api.router)
app.include_router(maintenance_api.router)


@app.get("/api/health")
def health_check():
    gpu_info = {"cuda_available": False, "gpu_name": None}
    try:
        import torch

        if torch.cuda.is_available():
            gpu_info = {"cuda_available": True, "gpu_name": torch.cuda.get_device_name(0)}
    except Exception:
        pass
    return {"status": "ok", "app": settings.app_name, "gpu": gpu_info}


# Serve built React SPA when present
if settings.frontend_dist_root.exists() and (settings.frontend_dist_root / "index.html").exists():
    assets_dir = settings.frontend_dist_root / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return {"detail": "Not Found"}
        candidate = settings.frontend_dist_root / full_path
        if candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(settings.frontend_dist_root / "index.html"))
