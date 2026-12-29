"""BCS Ruleschat pages at /bcs/ (served at bcs.ruleschat.com by nginx)."""
import re

import pytest
from fastapi.testclient import TestClient

from app.api.bcs import EVALS, SUMMARY
from app.main import app

client = TestClient(app)
PAGES = ["/bcs/", "/bcs/quick-start", "/bcs/evals"]


@pytest.mark.parametrize("path", PAGES)
def test_page_loads_and_its_links_resolve(path):
    page = client.get(path)
    assert page.status_code == 200
    for link in set(re.findall(r'(?:href|src)="([^"]+)"', page.text)):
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
