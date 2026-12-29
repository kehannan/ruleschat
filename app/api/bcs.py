"""BCS Ruleschat site: landing page, quick start, evals.

Lives at /bcs/ here and is served at bcs.ruleschat.com, where nginx maps / to
/bcs/ (deployment/nginx.conf). Page links in templates/bcs/ are relative so
they work under both addresses; the app never routes by host.
"""
import json
from pathlib import Path

from fastapi import APIRouter, Request

from app.templating import templates

router = APIRouter(prefix="/bcs")

# The 20-question comparison of Dec 29, 2026 ("on"/"off" = Save tokens).
EVALS = json.loads((Path(__file__).resolve().parent.parent / "bcs_evals.json").read_text(encoding="utf-8"))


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


@router.get("/", name="bcs_home")
async def bcs_home(request: Request):
    return templates.TemplateResponse("bcs/home.html", {"request": request, "summary": SUMMARY})


@router.get("/quick-start", name="bcs_quick_start")
async def bcs_quick_start(request: Request):
    return templates.TemplateResponse("bcs/quick_start.html", {"request": request})


@router.get("/evals", name="bcs_evals")
async def bcs_evals(request: Request):
    return templates.TemplateResponse("bcs/evals.html", {"request": request, "rows": EVALS, "summary": SUMMARY})
