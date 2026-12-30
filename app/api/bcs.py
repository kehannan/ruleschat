"""BCS Ruleschat site: landing page, quick start, evals.

Lives at /bcs/ here and is served at bcs.ruleschat.com, where nginx maps / to
/bcs/ (deployment/nginx.conf). Page links in templates/bcs/ are relative so
they work under both addresses; the app never routes by host.
"""
import json
import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.templating import templates

router = APIRouter(prefix="/bcs")

# The 20-question comparison of Dec 29, 2026 ("on"/"off" = Save tokens).
EVALS = json.loads((Path(__file__).resolve().parent.parent / "bcs_evals.json").read_text(encoding="utf-8"))


# The plugin is downloaded from here, not GitHub (its repository is private).
# The files are kept only on the server, out of this public repository:
#   BcsRuleschat-<version>.vmdx         the newest version is the one offered
#   BcsRuleschat-<version>-source.zip   optional; linked beside the same version
DOWNLOADS_DIR = Path(os.getenv("BCS_DOWNLOADS_DIR", "data/bcs_downloads"))
_DOWNLOAD = re.compile(r"BcsRuleschat-(\d+(?:\.\d+)+)(\.vmdx|-source\.zip)")


def current_download() -> dict | None:
    """The newest plugin in DOWNLOADS_DIR, or None while there is none."""
    plugins = [(m[1], path) for path in DOWNLOADS_DIR.glob("*.vmdx") if (m := _DOWNLOAD.fullmatch(path.name))]
    if not plugins:
        return None
    version, path = max(plugins, key=lambda p: [int(n) for n in p[0].split(".")])
    source = f"BcsRuleschat-{version}-source.zip"
    return {
        "version": version,
        "file": path.name,
        "mb": f"{path.stat().st_size / 1_000_000:.1f}",
        "source": source if (DOWNLOADS_DIR / source).is_file() else None,
    }


def eval_summary(rows: list) -> dict:
    """Averages and slip counts for the results table and the bars."""
    def side(key):
        answers = [row[key] for row in rows]
        return {
            "tokens": round(sum(a["tokens"] for a in answers) / len(answers)),
            "seconds": round(sum(a["seconds"] for a in answers) / len(answers)),
            "slips": sum(a["slip"] for a in answers),
        }
    on, off = side("on"), side("off")
    again = [row["again"] for row in rows if row["again"]]
    return {
        "total": len(rows),
        "on": on,
        "off": off,
        "with_slip": sum(row["on"]["slip"] or row["off"]["slip"] for row in rows),
        "fewer_pct": round(100 * (1 - on["tokens"] / off["tokens"])),
        "bar_pct": round(100 * on["tokens"] / off["tokens"], 1),
        "again_total": len(again),
        "again_fixed": sum(not a["slip"] for a in again),
    }


SUMMARY = eval_summary(EVALS)


def _page(request: Request, template: str, **context):
    return templates.TemplateResponse(template, {"request": request, "download": current_download(), **context})


@router.get("/", name="bcs_home")
async def bcs_home(request: Request):
    return _page(request, "bcs/home.html", summary=SUMMARY)


@router.get("/quick-start", name="bcs_quick_start")
async def bcs_quick_start(request: Request):
    return _page(request, "bcs/quick_start.html")


@router.get("/evals", name="bcs_evals")
async def bcs_evals(request: Request):
    return _page(request, "bcs/evals.html", rows=EVALS, summary=SUMMARY)


@router.api_route("/download/{name}", methods=["GET", "HEAD"], name="bcs_download")
async def bcs_download(name: str):
    path = DOWNLOADS_DIR / name
    if not _DOWNLOAD.fullmatch(name) or not path.is_file():
        raise HTTPException(status_code=404, detail="No such download.")
    return FileResponse(path, filename=name, media_type="application/octet-stream")
