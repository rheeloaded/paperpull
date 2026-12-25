"""Diagnose must remain read-only."""
from pathlib import Path
import atruvia_site as site

def test_diag_never_collects_or_downloads():
    import ast
    from atruvia_docs import App
    import inspect, textwrap
    node = ast.parse(textwrap.dedent(inspect.getsource(App.cmd_diagnose)))
    calls = {x.func.attr for x in ast.walk(node) if isinstance(x,ast.Call)
             and isinstance(x.func,ast.Attribute)}
    assert not calls.intersection({"collect_documents","download_document","click","fill","goto"})
    assert "survey" in calls

def test_configure_clears_previous_bank_session():
    site._mailbox = object()
    site.configure("https://www.example-bank.de")
    assert site._mailbox is None
