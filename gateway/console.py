from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, PlainTextResponse

from .admin import admin

web = Path(__file__).resolve().parent.parent / "web"
router = APIRouter()


@router.get("/admin/status", dependencies=[Depends(admin)])
def status(request: Request):
    simulated = all(p.url.startswith("mock://") for p in request.app.state.providers)
    if request.app.state.providers[0].name == "qubrid":
        return {"mode": "Qubrid trial"}
    return {"mode": "Simulation" if simulated else "Live providers"}


@router.get("/", include_in_schema=False)
def index():
    if not (web / "dist/app.js").is_file():
        return PlainTextResponse(
            "Build web/ with npm install and npm run build. API docs: /docs"
        )
    return FileResponse(web / "index.html")


@router.get("/dist/app.js", include_in_schema=False)
def script():
    return FileResponse(web / "dist/app.js", media_type="text/javascript")


@router.get("/style.css", include_in_schema=False)
def styles():
    return FileResponse(web / "style.css", media_type="text/css")
