"""Record and Diagnose read nothing from an address the app's allowlist
refuses (#431). Record read the JSON a signed-in page fetched from its own
host on another port, and Diagnose surveyed a tab that had left the
provider. Every value here is invented.
"""
import ast
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from paperpull_core import failure
from paperpull_core.recorder import Recorder
from paperpull_core.urls import is_safe_url

APPS = Path(__file__).resolve().parents[2] / "apps"
HOME = "https://bank.example/documents"
AWAY = "https://elsewhere.test/page"


def safe(url):
    return is_safe_url(url, ("bank.example",), subdomains=False)


class Frame:
    parent_frame = None

    def __init__(self):
        self.url = HOME
        self.page = self

    def locator(self, sel):
        return type("L", (), {"count": lambda self: 0})()


class Answer:
    status = 200
    headers = {"content-type": "application/json"}

    def __init__(self, url):
        self.url = url
        self.request = type("R", (), {"method": "GET", "resource_type": "fetch",
                                      "frame": Frame(), "url": url,
                                      "post_data_buffer": None, "headers": {}})()
        self.read = False

    def json(self):
        self.read = True
        return {"documents": []}


@pytest.mark.parametrize("url", ["https://bank.example:8443/api/docs",
                                 "http://bank.example/api/docs",
                                 "https://api.bank.example:8443/api/docs"])
def test_record_does_not_read_the_providers_host_at_a_refused_address(url):
    rec = Recorder(Frame(), is_safe_url=safe, provider="Bank")
    answer = Answer(url)
    rec._on_response(answer)
    assert not answer.read and rec.requests == []
    assert rec.dropped["off_host_request"] == 1


class Tab:
    """A tab that counts what is asked of it, and may leave when asked."""

    def __init__(self, url, leaves_for=""):
        self.url, self.leaves_for, self.asked = url, leaves_for, 0

    def evaluate(self, js):
        self.asked += 1
        self.url = self.leaves_for or self.url
        return {"ready": "complete", "visible_elements": 7} if "ready" in js else 0

    def locator(self, sel):
        self.asked += 1
        return type("L", (), {"count": lambda self: 0})()


def survey(tmp_path, tab, **given):
    said = []
    out = failure.write_survey(tmp_path, page=tab, selectors={"row": "tr"},
                               provider="Bank", say=said.append, **given)
    return json.loads(Path(out).read_text(encoding="utf-8")), "\n".join(said)


def watched():
    return type("Requests", (), {"_is_safe": staticmethod(safe),
                                 "report": lambda self: {}})()


@pytest.mark.parametrize("url", [AWAY, "https://bank.example:8443/documents"])
def test_diagnose_reads_nothing_from_a_tab_that_has_left(tmp_path, url):
    tab = Tab(url)
    report, said = survey(tmp_path, tab, requests=watched())
    assert tab.asked == 0
    assert "page" not in report and "selectors" not in report
    assert report["extra"]["tab_off_the_providers_site"] is True
    assert "did not read the open tab" in said


def test_diagnose_reads_a_tab_on_the_providers_site(tmp_path):
    report, said = survey(tmp_path, Tab(HOME), requests=watched())
    assert report["page"]["visible_elements"] == 7 and "selectors" in report
    assert "did not read" not in said


def test_the_apps_own_check_is_asked_before_the_one_its_requests_hold(tmp_path):
    report, _ = survey(tmp_path, Tab(HOME), requests=watched(), is_safe_url=lambda u: False)
    assert "page" not in report


def test_diagnose_keeps_nothing_of_a_tab_that_leaves_while_it_is_read(tmp_path):
    report, said = survey(tmp_path, Tab(HOME, leaves_for=AWAY), requests=watched())
    assert "page" not in report and "selectors" not in report
    assert "did not read the open tab" in said


def test_diagnose_reads_no_tab_it_has_no_check_for(tmp_path):
    tab = Tab(HOME)
    report, _ = survey(tmp_path, tab)
    assert tab.asked == 0 and "page" not in report


def test_every_app_gives_its_survey_the_check_its_pages_pass():
    missing = []
    for path in sorted(APPS.glob("*/*.py")):
        source = path.read_text(encoding="utf-8")
        if "failure.write_survey(" not in source:
            continue
        calls = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)]
        watches = [ast.unparse(n) for n in calls
                   if ast.unparse(n.func).endswith("Requests") and len(n.args) == 2]
        by_requests = watches and all("is_safe_url" in w for w in watches)
        for call in calls:
            if ast.unparse(call.func) != "failure.write_survey":
                continue
            given = {k.arg: ast.unparse(k.value) for k in call.keywords}
            if not (given.get("is_safe_url") == "site.is_safe_url"
                    or (by_requests and given.get("requests") == "self._requests")):
                missing.append(path.parent.name)
    assert not missing
