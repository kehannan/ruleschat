"""Bug reports from the BCS plugin (/bcs/report + admin pages)."""
import json

import pytest
from fastapi.testclient import TestClient

from app.api import bcs_reports
from app.core.auth import get_current_user
from app.main import app
from app.models import Group, User

REPORT = {"happened": "It broke <b>badly</b> ö", "expected": "It works", "details": "log line",
          "plugin_version": "0.11.1"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(bcs_reports, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.delenv("BCS_REPORTS_EMAIL", raising=False)
    bcs_reports._recent.clear()
    yield TestClient(app)
    app.dependency_overrides.clear()
    bcs_reports._recent.clear()


def _sign_in(group):
    user = User(id=1, email="a@example.com", group=Group(name=group))
    app.dependency_overrides[get_current_user] = lambda: user


def _files():
    return list(bcs_reports.REPORTS_DIR.glob("*.json"))


def test_a_player_can_send_and_only_an_admin_can_read(client):
    sent = client.post("/bcs/report", json=REPORT)
    assert sent.status_code == 200, sent.text
    report_id = sent.json()["id"]
    stored = json.loads(_files()[0].read_text(encoding="utf-8"))
    assert {k: stored[k] for k in REPORT} == REPORT
    assert set(stored) == set(REPORT) | {"id", "created_at"}  # no IP address
    pages = ["/admin/bcs-reports", f"/admin/bcs-reports/{report_id}"]
    file = f"/api/admin/bcs-reports/{report_id}"

    app.dependency_overrides[get_current_user] = lambda: None
    assert [client.get(p, follow_redirects=False).status_code for p in pages] == [303, 303]
    assert client.get(file).status_code == 403
    _sign_in("users")
    assert [client.get(p, follow_redirects=False).status_code for p in pages] == [303, 303]
    assert client.get(file).status_code == 403

    _sign_in("admin")
    for p in pages:
        page = client.get(p)
        assert page.status_code == 200
        assert "It broke &lt;b&gt;badly" in page.text and "<b>badly" not in page.text
    assert client.get(file).json()["details"] == "log line"
    assert client.get("/admin/bcs-reports/nope").status_code == 404
    assert client.get("/api/admin/bcs-reports/..%2f..%2fx").status_code == 404


def test_refuses_what_is_not_a_report(client):
    for body in (b"", b"[]", b"{", b"null", b"\xff", b"[" * 100_000, b'{"happened": "  "}', b'{"happened": 5}'):
        r = client.post("/bcs/report", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 400, body[:20]
    form = client.post("/bcs/report", content=json.dumps(REPORT), headers={"Content-Type": "text/plain"})
    assert form.status_code == 415
    big = client.post("/bcs/report", json={"happened": "x" * bcs_reports.MAX_BODY})
    assert big.status_code == 413
    assert not _files()


def test_odd_text_is_stored(client):
    r = client.post("/bcs/report", content=b'{"happened": "half \\ud83d", "expected": 5}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 200
    assert json.loads(_files()[0].read_text(encoding="utf-8"))["expected"] == ""


def test_limits(client, monkeypatch):
    def send(ip):
        return client.post("/bcs/report", json=REPORT, headers={"X-Real-IP": ip}).status_code

    assert [send("1.1.1.1") for _ in range(11)] == [200] * 10 + [429]
    assert send("2.2.2.2") == 200
    monkeypatch.setattr(bcs_reports, "PER_DAY", 11)
    assert send("3.3.3.3") == 429
    monkeypatch.setattr(bcs_reports, "PER_DAY", 200)
    monkeypatch.setattr(bcs_reports, "MAX_STORED", 11)
    assert send("3.3.3.3") == 503


class FakeSmtp:
    sent = []

    def __init__(self, server, port, timeout):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self):
        pass

    def login(self, username, password):
        if password == "wrong":
            raise OSError("refused")

    def send_message(self, msg):
        self.sent.append(msg)


def test_emails_a_copy(client, monkeypatch):
    FakeSmtp.sent.clear()
    monkeypatch.setattr(bcs_reports.smtplib, "SMTP", FakeSmtp)
    monkeypatch.setenv("MAIL_USERNAME", "site@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "right")
    report = dict(REPORT, happened="It broke\r\nBcc: other@example.com\nö")
    assert client.post("/bcs/report", json=report).status_code == 200
    assert not FakeSmtp.sent  # no address set, no email

    monkeypatch.setenv("BCS_REPORTS_EMAIL", "author@example.com")
    report_id = client.post("/bcs/report", json=report).json()["id"]
    [msg] = FakeSmtp.sent
    assert msg["To"] == "author@example.com" and msg["Bcc"] is None
    assert msg["Subject"] == "BCS bug report: It broke Bcc: other@example.com ö"
    assert f"https://ruleschat.com/admin/bcs-reports/{report_id}" in msg.get_body().get_content()
    [attached] = msg.iter_attachments()
    assert "log line" in attached.get_content()
    assert msg.as_bytes()

    # The report is kept when the mail server says no, and the player still gets a number.
    monkeypatch.setenv("MAIL_PASSWORD", "wrong")
    assert client.post("/bcs/report", json=report).status_code == 200
    assert len(_files()) == 3 and len(FakeSmtp.sent) == 1
