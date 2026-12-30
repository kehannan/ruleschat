"""Bug reports from the BCS Ruleschat VASSAL plugin.

The plugin's "Report a bug" window posts here; players have no account, so the
route is open and guarded by a size limit, limits per sender and per day, and a
cap on what is stored. Each report is one file, data/bcs_reports/<id>.json.
Only admins can read them. The sender's IP address is counted in memory and
never stored. BCS_REPORTS_EMAIL, if set, gets a copy of each.
"""
import json
import logging
import os
import re
import smtplib
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from typing import Deque, Tuple

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from app.api.ask_cases import _admin_page_user, _context
from app.api.scenarios import _client
from app.core.auth import get_current_user
from app.models.user import User
from app.services.user_service import is_admin
from app.templating import templates

router = APIRouter()

REPORTS_DIR = Path(os.getenv("BCS_REPORTS_DIR", "data/bcs_reports"))
MAX_BODY = 512 * 1024
MAX_STORED = 2000
PER_SENDER_HOUR = 10
PER_DAY = 200
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{8}$")
# (time, sender) of the last day's reports; a restart forgets them.
_recent: Deque[Tuple[float, str]] = deque()


def _check_rate(sender: str) -> None:
    now = time.time()
    while _recent and _recent[0][0] < now - 86400:
        _recent.popleft()
    mine = sum(1 for t, s in _recent if s == sender and t > now - 3600)
    if mine >= PER_SENDER_HOUR or len(_recent) >= PER_DAY:
        raise HTTPException(status_code=429, detail="Too many reports for now. Please try again later.")


async def _body(request: Request) -> dict:
    # JSON only: a page elsewhere cannot post that from a visitor's browser unasked.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(status_code=415, detail="Send JSON.")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise HTTPException(status_code=413, detail="This report is too long.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Not a report.")
    return data


def _text(data: dict, key: str, limit: int) -> str:
    value = data.get(key)
    # A lone surrogate is valid JSON but cannot be written as UTF-8.
    return value.strip()[:limit].encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else ""


def _email(report: dict) -> None:
    """Email a copy to BCS_REPORTS_EMAIL, with the MAIL_* settings invitations use.

    Failures are only logged: the report is already stored, and the player
    cannot do anything about our mail server.
    """
    to = os.getenv("BCS_REPORTS_EMAIL")
    if not to:
        return
    try:
        username, password = os.environ["MAIL_USERNAME"], os.environ["MAIL_PASSWORD"]
        msg = EmailMessage()
        msg["From"] = formataddr((os.getenv("MAIL_FROM_NAME", "Ruleschat"), os.getenv("MAIL_FROM") or username))
        msg["To"] = to
        # split() also drops line breaks, which a header must not have.
        msg["Subject"] = "BCS bug report: " + " ".join(report["happened"].split())[:80]
        words = (f"What happened:\n{report['happened']}\n\nWhat they expected:\n{report['expected'] or '(not filled in)'}\n\n"
                 f"Plugin version: {report['plugin_version'] or '?'}\n")
        site = os.getenv("PUBLIC_URL", "https://ruleschat.com").rstrip("/")
        msg.set_content(f"{words}\nThe logs are attached. On the site: {site}/admin/bcs-reports/{report['id']}\n")
        msg.add_attachment(f"{words}\n{report['details']}\n", filename=f"bcs-report-{report['id']}.txt")
        with smtplib.SMTP(os.getenv("MAIL_SERVER", "smtp.gmail.com"), int(os.getenv("MAIL_PORT", "587")),
                          timeout=30) as smtp:
            if os.getenv("MAIL_STARTTLS", "True").lower() in ("1", "true", "yes"):
                smtp.starttls()
            smtp.login(username, password)
            smtp.send_message(msg)
        logging.info("bcs report %s emailed", report["id"])
    except Exception as e:
        logging.error("bcs report %s not emailed: %r", report["id"], e)


@router.post("/bcs/report")
async def save_report(request: Request, background: BackgroundTasks):
    """Store one report: {happened, expected, details, plugin_version}."""
    sender = _client(request)
    _check_rate(sender)
    data = await _body(request)
    happened = _text(data, "happened", 20_000)
    if not happened:
        raise HTTPException(status_code=400, detail="Please say what happened.")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in REPORTS_DIR.glob("*.json")) >= MAX_STORED:
        logging.error("bcs report refused: %s already holds %d", REPORTS_DIR, MAX_STORED)
        raise HTTPException(status_code=503, detail="The site cannot take more reports right now.")
    now = datetime.now(timezone.utc)
    report = {
        "id": f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}",
        "created_at": now.isoformat(),
        "plugin_version": _text(data, "plugin_version", 40),
        "happened": happened,
        "expected": _text(data, "expected", 20_000),
        "details": _text(data, "details", 200_000),
    }
    (REPORTS_DIR / f"{report['id']}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    _recent.append((time.time(), sender))
    logging.info("bcs report saved: %s", report["id"])
    background.add_task(_email, report)
    return {"id": report["id"]}


def _path(report_id: str) -> Path:
    path = REPORTS_DIR / f"{report_id}.json"
    if not _ID.match(report_id) or not path.exists():
        raise HTTPException(status_code=404, detail="No such report")
    return path


@router.get("/admin/bcs-reports", name="admin_bcs_reports", response_class=HTMLResponse)
async def list_reports(request: Request, user: User = Depends(get_current_user)):
    redirect = _admin_page_user(user)
    if redirect:
        return redirect
    reports = []
    for path in sorted(REPORTS_DIR.glob("*.json"), reverse=True)[:200]:
        try:
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return templates.TemplateResponse(
        "admin_bcs_reports.html", _context(request, user, reports=reports, report=None))


@router.get("/admin/bcs-reports/{report_id}", name="admin_bcs_report", response_class=HTMLResponse)
async def view_report(report_id: str, request: Request, user: User = Depends(get_current_user)):
    redirect = _admin_page_user(user)
    if redirect:
        return redirect
    report = json.loads(_path(report_id).read_text(encoding="utf-8"))
    return templates.TemplateResponse(
        "admin_bcs_reports.html", _context(request, user, reports=None, report=report))


@router.get("/api/admin/bcs-reports/{report_id}")
async def report_file(report_id: str, user: User = Depends(get_current_user)):
    if not user or not is_admin(user):
        raise HTTPException(status_code=403, detail="Admin only")
    return FileResponse(_path(report_id), filename=f"bcs-report-{report_id}.json")
