"""An imported account_aliases map this computer would refuse is left out
and said once, by count, never by a name (#281)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
gui = pytest.importorskip("app")


def test_a_refused_map_is_left_out_and_said():
    said = gui._left_out_note(["account_aliases"])
    assert said.startswith("Its account_aliases map was left out"), said
    assert "every run that saves or moves documents would stop" in said
    assert "address" not in said


def test_two_refused_maps_are_said_once_by_count():
    said = gui._left_out_note(["account_aliases", "base_url", "account_aliases"])
    assert said.count("account_aliases") == 1 and "2 account_aliases maps were" in said, said
    assert "Its base_url was left out" in said


def test_nothing_left_out_says_nothing():
    assert gui._left_out_note([]) == ""


def _migrate():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "tools" / "migrate.py"
    spec = importlib.util.spec_from_file_location("migrate_for_aliases", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("aliases, said", [
    ({"Card 1234": "Everyday", "Checking 5678": "everyday"}, True),
    ({"Card 1234": "COM¹"}, True),
    ({}, False),
    ({"Card 1234": "Everyday"}, False),
])
def test_the_import_notes_a_map_it_did_not_write(tmp_path, aliases, said):
    migrate = _migrate()
    install = tmp_path / "Testco Statements"
    install.mkdir()
    (install / "config.example.json").write_text(json.dumps({"owner": ""}), encoding="utf-8")
    left = []
    got = migrate.settings_to_apply(install, {}, {"account_aliases": aliases}, left_out=left)
    assert left == (["account_aliases"] if said else [])
    assert got == ({} if said or not aliases else {"account_aliases": aliases})
    assert "Everyday" not in json.dumps(left) and "Card" not in json.dumps(left)
