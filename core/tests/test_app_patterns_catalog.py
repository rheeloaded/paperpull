"""Keep the app survey at e5423dc547f0b0a7ac4b860671474c801f8cf633 checkable."""
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"

# Keep the survey at its audited commit. Account for later additions by
# name until the next audit, without inferring a working route for them.
AFTER_AUDIT = [
    "rushmoreservicing",
    "welcomelink",
    "municipalonlinepayments",
    "huntington",
    "oneandone",
    "ottonova",
]


@pytest.fixture(scope="module")
def catalog():
    return json.loads((DOCS / "app-patterns.json").read_text(encoding="utf-8"))


def test_the_survey_names_every_app_once(catalog):
    assert re.fullmatch("[0-9a-f]{40}", catalog["audited_commit"])
    date.fromisoformat(catalog["generated"])
    folders = sorted(p.name for p in (REPO / "apps").iterdir() if p.is_dir())
    assert sorted([a["name"] for a in catalog["apps"]] + AFTER_AUDIT) == folders
    assert all(type(a["test_count"]) is int and a["test_count"] > 0 for a in catalog["apps"])


def values(field):
    value = field["value"]
    return value if isinstance(value, list) else [value]


def test_each_app_answers_every_question(catalog):
    dimensions = catalog["dimensions"]
    panel = json.loads((REPO / "gui" / "providers.json").read_text(encoding="utf-8"))
    for dimension in dimensions.values():
        assert dimension["definition"] and dimension["allowed"]
    for app in catalog["apps"]:
        assert app["display_name"]
        assert app["dimensions"].keys() == dimensions.keys(), app["name"]
        for key, field in app["dimensions"].items():
            answers = values(field)
            assert answers and len(answers) == len(set(answers))
            assert set(answers) <= set(dimensions[key]["allowed"]), (app["name"], key)
            assert field["evidence"]
            if isinstance(field["value"], list):
                assert len(field["evidence"]) == len(answers)
        for key in ("business_category", "maturity"):
            assert app[key] in catalog["metadata"][key]
        card = panel["providers"][app["name"]]
        assert app["business_category"] == card["group"]
        assert (app["maturity"] == "shell") == card.get("shell", False)
        assert (app["maturity"] == "supported") == card.get("tested", True)
        assert app["live_validation"]["value"] in catalog["metadata"]["live_validation"]
        assert app["live_validation"]["evidence"]
        assert app["sources"].keys() == {"display_name", "business_category", "maturity", "test_count"}
        config = REPO / "apps" / app["name"] / "config.example.json"
        example = json.loads(config.read_text(encoding="utf-8"))
        assert app["configured_kinds"] == example.get("document_types", [])


def evidence(catalog):
    for app in catalog["apps"]:
        yield from app["sources"].values()
        yield from app["live_validation"]["evidence"]
        for field in app["dimensions"].values():
            yield from field["evidence"]
    for group in catalog["repeated_work"]:
        yield from group["evidence"]


def test_each_source_says_what_the_survey_quotes(catalog):
    files = {}
    for source in evidence(catalog):
        assert source.keys() == {"path", "contains"}
        path = (REPO / source["path"]).resolve()
        assert path.is_relative_to(REPO) and path.is_file(), path
        if path not in files:
            files[path] = path.read_text(encoding="utf-8")
        assert source["contains"].strip() and source["contains"] in files[path], source


def test_patterns_count_the_apps_that_use_them(catalog):
    names = [p["name"] for p in catalog["patterns"]]
    assert names and len(names) == len(set(names))
    for pattern in catalog["patterns"]:
        key = pattern["dimension"]
        assert set(pattern["values"]) <= set(catalog["dimensions"][key]["allowed"])
        expected = sorted(a["name"] for a in catalog["apps"]
                          if set(pattern["values"]).intersection(values(a["dimensions"][key])))
        assert expected and sorted(pattern["apps"]) == expected, pattern["name"]
        assert pattern["count"] == len(expected)
        assert pattern["helper"]
    apps = {a["name"] for a in catalog["apps"]}
    for group in catalog["repeated_work"]:
        assert set(group["apps"]) <= apps
        assert group["count"] == len(set(group["apps"])) == len(group["apps"])
        assert 0 < group["duplicate_lines"] < group["lines"]


def combination(app, keys):
    return tuple(frozenset(values(app["dimensions"][key])) for key in keys)


def test_combinations_count_each_built_app_once(catalog):
    built = [a for a in catalog["apps"] if a["maturity"] != "shell"]
    text = (DOCS / "app-patterns.md").read_text(encoding="utf-8")
    comparisons = catalog["combinations"]
    assert comparisons["capture"]["dimensions"] == ["sources", "delivery"]
    assert set(comparisons["all"]["dimensions"]) == catalog["dimensions"].keys()
    for group in comparisons.values():
        counts = Counter(combination(app, group["dimensions"]) for app in built)
        single = sum(n == 1 for n in counts.values())
        assert group["distinct"] == len(counts)
        assert group["singletons"] == single
        assert f"| {len(counts)} | {single} | {len(built) - single} |" in text


def test_starting_app_uses_the_combination_it_illustrates(catalog):
    apps = {a["name"]: a for a in catalog["apps"]}
    keys = catalog["combinations"]["capture"]["dimensions"]
    counts = Counter(combination(app, keys) for app in apps.values() if app["maturity"] != "shell")
    covered = set()
    for choice in catalog["representatives"]:
        app = apps[choice["name"]]
        assert app["maturity"] == "supported" and choice["reason"]
        assert {"sources", "delivery"} <= choice["combination"].keys()
        for key, value in choice["combination"].items():
            assert app["dimensions"][key]["value"] == value, (app["name"], key)
        covered.add(combination(app, keys))
    assert covered and {key for key, n in counts.items() if n >= 4} <= covered


def test_the_tables_agree_with_the_inventory(catalog):
    text = (DOCS / "app-patterns.md").read_text(encoding="utf-8")
    assert catalog["audited_commit"] in text
    rows = re.findall(r"^\| ([^|]+?) \| (\d+)/([0-9]+) \|", text, re.M)
    counts = [(p["name"], str(p["count"]), str(len(catalog["apps"]))) for p in catalog["patterns"]]
    assert rows and sorted(rows) == sorted(counts)
    table = re.findall(r"^\| `(\w+)` \| (\d+) \|", text, re.M)
    assert Counter(table) == Counter((a["name"], str(a["test_count"])) for a in catalog["apps"])
    for group in catalog["repeated_work"]:
        assert (f"| `{group['function']}()` | {group['count']} | "
                f"{group['lines']:,} | {group['duplicate_lines']:,} |") in text
