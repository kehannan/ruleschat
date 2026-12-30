"""BCS Ruleschat pages at /bcs/ (served at bcs.ruleschat.com by nginx)."""
import re

import pytest
from fastapi.testclient import TestClient

from app.api import bcs
from app.api.bcs import EVALS, SUMMARY
from app.main import app

client = TestClient(app)
PAGES = ["/bcs/", "/bcs/quick-start", "/bcs/evals"]


@pytest.fixture(autouse=True)
def downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(bcs, "DOWNLOADS_DIR", tmp_path)
    return tmp_path


@pytest.mark.parametrize("files", [[], ["BcsRuleschat-1.2.0.vmdx"],
                                   ["BcsRuleschat-1.2.0.vmdx", "BcsRuleschat-1.2.0-source.zip"]])
@pytest.mark.parametrize("path", PAGES)
def test_page_loads_and_its_links_resolve(path, files, downloads):
    for name in files:
        (downloads / name).write_bytes(b"x")
    page = client.get(path)
    assert page.status_code == 200
    for link in set(re.findall(r'(?:href|src)="([^"]+)"', page.text)):
        assert "github.com" not in link  # the plugin's repository is private
        if link.startswith("https://"):
            continue
        # A root-relative page link would break on bcs.ruleschat.com.
        assert link.startswith("/static/") or not link.startswith("/"), link
        target = link if link.startswith("/") else "/bcs/" + link.removeprefix("./")
        assert client.get(target).status_code == 200, link


def test_summary_matches_the_published_comparison():
    assert len(EVALS) == 20
    assert (SUMMARY["on"]["slips"], SUMMARY["off"]["slips"]) == (5, 2)
    assert (SUMMARY["on"]["tokens"], SUMMARY["off"]["tokens"]) == (68176, 151820)
    assert (SUMMARY["again_fixed"], SUMMARY["again_total"]) == (3, 5)


def test_evals_page_lists_every_question():
    text = client.get("/bcs/evals").text
    assert text.count("<details") == 20
    assert text.count("<details data-slip") == 7


def test_no_download_is_offered_before_there_is_one():
    for path in PAGES:
        text = client.get(path).text
        assert 'href="download/' not in text
        assert "open source" not in text


def test_newest_version_is_offered_with_its_own_source(downloads):
    (downloads / "BcsRuleschat-0.9.0.vmdx").write_bytes(b"old")
    (downloads / "BcsRuleschat-0.9.0-source.zip").write_bytes(b"old source")
    (downloads / "BcsRuleschat-0.14.2.vmdx").write_bytes(b"new")
    text = client.get("/bcs/quick-start").text
    assert 'href="download/BcsRuleschat-0.14.2.vmdx"' in text
    assert "-source.zip" not in text
    (downloads / "BcsRuleschat-0.14.2-source.zip").write_bytes(b"new source")
    assert 'href="download/BcsRuleschat-0.14.2-source.zip"' in client.get("/bcs/quick-start").text

    got = client.get("/bcs/download/BcsRuleschat-0.14.2.vmdx")
    assert got.content == b"new"
    assert got.headers["content-disposition"] == 'attachment; filename="BcsRuleschat-0.14.2.vmdx"'


def test_only_plugin_files_can_be_downloaded(downloads):
    (downloads / "notes.txt").write_text("private")
    for name in ["notes.txt", "BcsRuleschat-9.9.9.vmdx", "..%2F..%2F.env", "%2e%2e/%2e%2e/.env"]:
        assert client.get(f"/bcs/download/{name}").status_code == 404
