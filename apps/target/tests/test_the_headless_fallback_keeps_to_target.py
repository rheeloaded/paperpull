"""The headless fallback prints only from Target's own hosts.

When the ordinary print fails, the receipt's address is printed again in a
headless browser of the core's (receipt_pdf.render_url_headless). It used
to check that first address and nothing after it. The core now asks the
app's guard about every page, every redirect and everything the page
loads, and lets the app name the static hosts its pages are drawn from,
which may serve only scripts, styles, fonts and pictures, and leaves
its browser an address for the hosts the app names and no other. These
hold Target to handing all three over, and its static hosts to exactly two.
"""
import ast
import inspect
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import target_receipts
import target_site as site


def _fallback_calls():
    tree = ast.parse(textwrap.dedent(inspect.getsource(target_receipts.App._save_receipt)))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == "render_url_headless"]


def test_the_fallback_hands_over_targets_guards_and_hosts():
    calls = _fallback_calls()
    assert len(calls) == 1
    given = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert given == {"is_safe_url": "site.is_safe_url",
                     "is_asset_url": "site.is_print_asset_url",
                     "hosts": "site.PRINT_HOSTS"}


def test_only_targets_two_static_hosts_are_asset_hosts():
    for url in ("https://assets.targetimg1.com/webui/app.js",
                "https://target.scene7.com/is/image/x"):
        assert site.is_print_asset_url(url), url
    for url in ("http://assets.targetimg1.com/app.js",
                "https://x.assets.targetimg1.com/app.js",
                "https://targetimg1.com/app.js",
                "https://scene7.com/is/image/x",
                "https://other.scene7.com/is/image/x",
                "https://assets.targetimg1.com.evil.example/app.js",
                "https://www.target.com/app.js",
                "https://client.px-cloud.net/main.js",
                "https://assets.targetimg1.com:8443/app.js",
                "", None):
        assert not site.is_print_asset_url(url), url


def test_no_asset_host_is_one_of_targets_own_pages():
    """The static hosts are never pages, and the guard for pages does not
    take them either, so a redirect to one prints nothing."""
    for host in site.PRINT_ASSET_HOSTS:
        assert not site.is_safe_url("https://%s/" % host), host


def test_the_hosts_the_browser_may_reach_are_the_ones_the_guards_take():
    """Every host either guard accepts is named, so the page is not cut off
    from its own, and nothing else is, so the browser reaches no other."""
    from paperpull_core import receipt_pdf
    receipt_pdf._resolver_rules(site.PRINT_HOSTS)
    for host in site.PRINT_HOSTS:
        probe = "https://%s/x" % host.replace("*.", "www.", 1)
        assert site.is_safe_url(probe) or site.is_print_asset_url(probe), host
    for host in site.ALLOWED_HOSTS:
        assert host in site.PRINT_HOSTS and "*." + host in site.PRINT_HOSTS, host
    for host in site.PRINT_ASSET_HOSTS:
        assert host in site.PRINT_HOSTS, host
    assert len(site.PRINT_HOSTS) == 2 * len(site.ALLOWED_HOSTS) + len(site.PRINT_ASSET_HOSTS)


def test_ubuntu_asks_to_save_a_receipt_manually_when_primary_print_fails(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    app = target_receipts.App.__new__(target_receipts.App)
    app.paths = SimpleNamespace(folder_for=lambda kind: tmp_path)
    app.config = {"max_path_length": 240}
    app.stats = {"failed": 0}
    recorded = []
    app._record_state = lambda purchase, state, **kw: recorded.append(kw)
    purchase = SimpleNamespace(order_number="test", purchase_date="2026-01-01",
                               summary="synthetic", purchase_type="online")
    page = object()

    def failed(*args):
        raise ValueError("invented failure")

    def headless(*args, **kwargs):
        raise AssertionError("the Ubuntu package has no headless fallback")

    app._capture_document = failed
    monkeypatch.setattr(target_receipts.ubuntu, "installed", lambda: True)
    monkeypatch.setattr(target_receipts, "build_pdf_filename", lambda *args, **kw: "test.pdf")
    monkeypatch.setattr(target_receipts.receipt_pdf, "render_url_headless", headless)
    monkeypatch.setattr(target_receipts.receipt_pdf, "restore_print", lambda page: None)
    monkeypatch.setattr(site, "open_receipt_section", lambda page: True)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "wait_for_receipt_content", lambda page: "receipt")
    monkeypatch.setattr(site, "find_print_receipt_controls", lambda page: site.Controls())
    monkeypatch.setattr(site, "not_this_purchase", lambda page, number: "")
    assert app._save_receipt(page, purchase) is False
    assert app.stats["failed"] == 1
    assert recorded[-1]["notes"] == "Open the receipt in your sign-in window and save it manually."
    assert recorded[-1]["notes"] in capsys.readouterr().out
