"""Optional integration using the real upstream 0.81.0 native account tool.

Set PAPERPULL_SOURCE_ROOT to the unmodified checkout (or a directory
containing its genuine paperpull.py and tools/add_account.py).
Only temporary synthetic configurations are created.
"""
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

SOURCE = Path(__file__).resolve().parents[1]


def test_native_add_account_separation(tmp_path, monkeypatch):
    root = Path(os.environ.get("PAPERPULL_SOURCE_ROOT", str(SOURCE.parents[1])))
    script = root / "tools" / "add_account.py"
    if not script.is_file() or not (root / "paperpull.py").is_file():
        pytest.skip("Set PAPERPULL_SOURCE_ROOT to the native PaperPull 0.81.0 checkout")
    monkeypatch.syspath_prepend(str(root))
    spec = importlib.util.spec_from_file_location("native_add_account", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app_dir = tmp_path / "Atruvia Statements"
    app_dir.mkdir()
    (app_dir / "atruvia_docs.py").touch()
    cfg = json.loads((SOURCE / "config.example.json").read_text())
    cfg.update(base_url="https://www.example-bank.de", owner="Synthetic")
    primary = app_dir / "config.json"
    primary.write_text(json.dumps(cfg))
    original = primary.read_bytes()
    a = mod.make_config(app_dir, "other_bank", owner="Synthetic")
    b = mod.make_config(app_dir, "third_bank", owner="Synthetic")
    configs = [cfg, json.loads(a.read_text()), json.loads(b.read_text())]
    for field in ("output_dir", "profile_dir", "cdp_url"):
        assert len({c[field] for c in configs}) == 3
    assert a.name == "config.other_bank.json"
    assert b.name == "config.third_bank.json"
    assert primary.read_bytes() == original
    assert all(c["base_url"] == cfg["base_url"] for c in configs)
    # Native account creation copies base_url; user explicitly edits the new
    # config before signing in. The shared source, primary and third stay put.
    configs[1]["base_url"] = "https://www.other-bank.example"
    a.write_text(json.dumps(configs[1]))
    assert json.loads(a.read_text())["base_url"] != cfg["base_url"]
    assert primary.read_bytes() == original
    assert json.loads(b.read_text())["base_url"] == cfg["base_url"]
    for c in configs[1:]:
        assert (app_dir / c["output_dir"]).resolve().is_dir()
        assert not (app_dir / c["output_dir"] / "progress.json").exists()

    # Launch both native configs with the real adapter's App initializer,
    # sequentially, as separate GUI runs do. Use no browser or bank requests.
    monkeypatch.syspath_prepend(str(SOURCE))
    monkeypatch.chdir(app_dir)
    from atruvia_docs import App, Document, build_parser
    import atruvia_site as site
    from atruvia_mailbox import Mailbox
    from paperpull_core.models import State
    def populate(path):
        instance = App(build_parser().parse_args(["--config", str(path), "--discover"]))
        mailbox = Mailbox(object(), site)
        row = dict(holder="123", holder_name="Test", item_id=json.dumps(["document", "123", "456"]),
                   title="Kontoauszug", date="2024-01-02", account="account",
                   source="ARCHIV", kind="Kontoauszug")
        monkeypatch.setattr(mailbox, "execute", lambda *a, **k: dict(
            ok=True, rows=[row], summary=dict(customers=1, documents=1, attachments=0,
            messages=0, text_only_messages=0, other_attachments=0, pages=1)))
        doc = Document(**mailbox.collect()[0])
        doc.state = State.COMPLETED.value
        doc.downloaded_ok = True
        instance.progress.update(doc.key, doc.to_dict())
        return instance.paths.progress_json.resolve(), doc.key
    first_path, first_key = populate(primary)
    first_bytes = first_path.read_bytes()
    second_path, second_key = populate(a)
    assert first_path != second_path and first_key != second_key
    assert first_path.read_bytes() == first_bytes
    assert set(json.loads(second_path.read_text())) == {second_key}
    assert set(json.loads(first_path.read_text())) == {first_key}
    # Reopening the original config reuses the original completion key.
    first = App(build_parser().parse_args(["--config", str(primary)]))
    assert set(first.progress.data) == {first_key}
