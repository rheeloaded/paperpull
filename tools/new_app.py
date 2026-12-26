"""Make a disabled document app. See docs/contribute/decision-guide.md.

Run from the checkout on the Python setup-all made. For example,

    python tools/new_app.py "Cedar Harbor" CA www.cedar.example --group bills --years yes

The answers narrow the reading list only. They never turn on site behavior.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "core"))
import paperpull
from paperpull_core import countries, ports
from tools import make_unix_launchers

# Only these reviewed public files. In particular a repair
# that turns Progressive into a downloader must never turn new shells into
# downloaders. Review the substitutions and the refusal tests before updating.
FILES = ("progressive_docs.py", "progressive_site.py", "storage.py", "config.example.json",
         "requirements.txt", "login.bat", "setup.bat", "tests/test_spec.py",
         "tests/test_a_shell_reads_nothing.py")
REVIEWED = "bb78eefc20876751e793bc3bfa37755d1e06ea268e827a54f288d3052d077bb0"

QUESTIONS = {
    "pdf": "Is there a Download PDF button?",
    "years": "Are documents split by year?",
    "pages": "Is there a Next page button?",
    "new-tab": "Does opening a document create another tab?",
    "print-only": "Is Print the only way to save it?",
    "accounts": "How many accounts can you choose from?",
    "marks-read": "Does opening a message mark it read?",
}

# Each example contributes one site, one engine and one test.
EXAMPLES = {
    "marcus": ("docs", "test_download_path"),
    "wellsfargo": ("docs", "test_statements_and_documents_page"),
    "starlink": ("docs", "test_invoices"),
    "costco": ("receipts", "test_download_path"),
    "ing": ("docs", "test_the_postbox_is_read_as_it_shows"),
}


def reading(answers):
    tags = {"navigation": ["in-place"], "history": [], "delivery": []}
    if answers.years == "yes":
        tags["history"].append("periods")
    if answers.pages == "yes":
        tags["history"].append("pages")
    if answers.accounts == "many":
        tags["history"].append("multiple-accounts")
    if answers.marks_read == "yes":
        tags["postbox"] = ["skip-unread"]
        return "ing", tags
    if answers.print_only == "yes":
        tags["delivery"] = ["print"]
        return "costco", tags
    if answers.new_tab == "yes":
        tags["delivery"] = ["new-tab"]
        return "wellsfargo", tags
    if answers.pdf == "yes":
        tags["delivery"] = ["download-event"]
        return "marcus", tags
    if answers.pages == "yes":
        return "starlink", tags
    return ("ing" if answers.accounts == "many" else "marcus"), tags


def instructions(catalog, slug, args):
    ref, tags = reading(args)
    entry = next(r for r in catalog["representatives"] if r["name"] == ref)
    engine, test = EXAMPLES[ref]
    lines = ["# Reading for " + slug, "", "Not built. These are leads to check, never permission to press.",
             "Leave unread messages alone even when the effect is unknown.", ""]
    for key, question in QUESTIONS.items():
        lines.append(f"- {question} {getattr(args, key.replace('-', '_'))}")
    lines.extend(["", "## From docs/app-patterns.json", ""])
    for pattern in catalog["patterns"]:
        if set(tags.get(pattern["dimension"], ())).intersection(pattern["values"]):
            lines.append(f"- {pattern['name']} ({pattern['helper']})")
    lines.extend(["", entry["reason"], "", f"- apps/{ref}/{ref}_site.py",
                  f"- apps/{ref}/{ref}_{engine}.py", f"- apps/{ref}/tests/{test}.py", "",
                  "## Focused checks", "", "Use the setup-all environment from the checkout root.", "",
                  "```", f"cd apps/{slug}", "python -m pytest -q tests", "cd ../..",
                  f"python -m pytest -q core/tests/test_every_app_url_guard.py -k {slug}",
                  f"python -m pytest -q core/tests/test_every_app_login_needs_the_list.py -k {slug}",
                  "```", "", "Follow docs/contribute/assistant.md for the named app lists, safety",
                  "review, full suites and live checks. Do not submit the starter as working.", ""])
    return "\n".join(lines)


def key(name):
    plain = unicodedata.normalize("NFKD", name.casefold())
    return re.sub("[^a-z0-9]", "", plain)


def check_inputs(args, apps, providers):
    slug = key(args.name)
    if slug == "list" or slug in {key(command) for command in paperpull.COMMANDS}:
        raise SystemExit("That name is a PaperPull command. Use a more specific provider name.")
    # The dispatcher ignores entry scripts with 'test' in their names.
    if (not re.fullmatch(r"[^\W_][\w .&'’-]{0,58}[^\W_]", args.name)
            or not re.fullmatch("[a-z][a-z0-9]{1,49}", slug) or "test" in slug
            or re.fullmatch("con|prn|aux|nul|com[0-9]|lpt[0-9]", slug)):
        raise SystemExit("Use a short public provider name starting with a letter.")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    for host in args.hosts:
        if len(host) > 253 or not re.fullmatch(rf"(?:{label}\.)+[a-z]{{2,63}}", host):
            raise SystemExit("Use plain public host names only, without paths or personal identifiers.")
    occupied = {key(s) for s in providers}
    for directory in apps.iterdir():
        occupied.add(key(directory.name))
        script = paperpull.entry_script(directory)
        if script:
            occupied.add(key(script.stem.rsplit("_", 1)[0]))
        source = directory / "storage.py"
        if source.is_file():
            occupied.update(key(m) for _, m in re.findall(
                r"""\bprovider\s*=\s*(["'])(.*?)\1""", source.read_text(encoding="utf-8")))
    if slug in occupied:
        raise SystemExit("That provider or folder already exists. Check its issue and app.")
    used = [ports.port_of(json.loads(p.read_text(encoding="utf-8"))["cdp_url"])
            for p in apps.glob("*/config.example.json")]
    if not used or None in used or max(used) + 1 >= ports.PEOPLE_PORTS:
        raise SystemExit("Ask a maintainer to check the example ports before adding another provider.")
    return slug, max(used) + 1


def replace_section(text, start, end, new):
    return text[:text.index(start)] + new + text[text.index(end, text.index(start)):]


def shell(apps, slug, port, args):
    files = {f: (apps / "progressive" / f).read_text(encoding="utf-8") for f in FILES}
    if hashlib.sha256("".join(files.values()).encode()).hexdigest() != REVIEWED:
        raise SystemExit("The starter source changed. Have a maintainer review it before generating.")
    site = files["progressive_site.py"]
    site = replace_section(site, '"""', "from __future__", '''"""Not built. Sign in yourself and use Record steps only after sign-in.

TODO Check the public hosts, sign-in and challenge markers. Prove a list
and document identity before implementing either of the two refusals.
"""
''')
    site = replace_section(site, "# Every host", "BASE =", "ALLOWED_HOSTS = @HOSTS@\n\n")
    site = site.replace("_host_allows(url, ALLOWED_HOSTS)", "_host_allows(url, ALLOWED_HOSTS, subdomains=False)")
    site = replace_section(site, "# HARD SAFETY", "FORBIDDEN_CONTROL_RE =",
                           "# TODO Survey labels only. This shell never presses even a matching control.\n"
                           "# Tune the blocklist to the provider before removing this app from CLICK_NOTHING.\n"
                           "# Review every label, surrounding action and destination before any press.\n")
    site = replace_section(site, "    # Claims and policies", r'    r"\bapply\b',
                           r'''    r"\bredeem|\bclose\s+(?:[\w'-]+\s+){0,3}?accounts?\b|"''' "\n")
    site = replace_section(site, "SAFE_DOC_CONTROL_RE =", "def is_safe_control",
                           r'SAFE_DOC_CONTROL_RE = re.compile(r"\ADownload PDF\Z", re.I)' "\n\n\n")
    files["progressive_site.py"] = site.replace("the cards list", "on the list")
    engine = files["progressive_docs.py"]
    engine = replace_section(engine, '"""', "from __future__", '''"""Not built. This shell presses nothing and downloads nothing.

TODO Verify the key and duplicate rules, list completeness, expiry,
account and document checks, safe delivery and retry before enabling.
"""
''')
    engine = replace_section(engine, "Category, date, title and account.", '"""\n        acct',
                             "TODO Distinguish even two documents of one account on one day.")
    engine = replace_section(engine, "# An insurer", "prefer_real=True", "# Prefer the person's browser.\n            ")
    engine = engine.replace("site.collect_documents(page)", "site.collect_documents(\n"
                            "                    page, keep=scope.period_filter(self.args, self.config), config=self.config)")
    engine = engine.replace("notes=str(e)", "notes=type(e).__name__")
    engine = engine.replace("Read it through, then attach it to a new issue on GitHub.",
                            "Keep the file private and describe the step that stopped.")
    files["progressive_docs.py"] = replace_section(engine, 'print("  That is the detailed file,', 'sv = info.get',
                                                   'print("  Keep the detailed file private.")\n        ')
    files["storage.py"] = replace_section(files["storage.py"], "# The kind", 'INSURANCE =',
                                         "# TODO Check kinds, routes and naming before a first install.\n")
    files["document_rules.json"] = '{\n  "_comment": "TODO Check document kinds and title rules."\n}\n'
    files["README.md"] = """# Progressive

**Not built.** Only sign-in, Record steps and Diagnose are available.
This shell presses nothing and cannot list or download documents.

Follow [the recording guide](../../docs/testing-a-provider.md), then check
the recording for private details and attach it to the provider's issue on GitHub.
TODO Verify the site, kinds, accounts, history, safe actions, file identity
and repeat behavior before enabling downloads.
"""
    files["tests/test_spec.py"] += '''
def test_only_the_named_hosts_and_the_exact_survey_label():
    import progressive_site as site
    for host in site.ALLOWED_HOSTS:
        assert site.is_safe_url("https://" + host + "/")
        assert not site.is_safe_url("https://" + host + ".elsewhere.invalid/")
    assert site.is_safe_control("Download PDF")
    for label in ("Pay now", "Transfer", "Change address", "Submit", "Confirm", "Mark read"):
        assert not site.is_safe_control("Download PDF | " + label)
'''
    replacements = {
        "@HOSTS@": repr(tuple(args.hosts)),
        "www.progressive.com": args.hosts[0], "WWW.progressive.COM": args.hosts[0].upper(),
        "account.progressive.com": args.hosts[0], "progressive.com": args.hosts[0],
        "progressive": slug, "9343": str(port), 'countries=("US",)': f'countries=("{args.country}",)',
        "'Insurance Documents', 'Logs', 'Manual Review'": "'Logs', 'Manual Review', 'Statements'",
        "Insurance Documents": "Statements", "Insurance Document": "Statement",
        "insurance_documents": "statements", "INSURANCE": "STATEMENT", "Policy 1111": "Account 1111",
        "issue #369": "the provider's issue on GitHub", "files or changes a claim, or changes": "or changes",
        "'Progressive'": f'"{args.name}"', "Progressive": args.name,
    }
    # Substitute once. A name or host that contains a token is still literal.
    pattern = re.compile("|".join(map(re.escape, replacements)))
    for path, text in files.items():
        if path.endswith(".bat"):
            replacements["Progressive"] = args.name.replace("&", "^&")
        else:
            replacements["Progressive"] = args.name
        yield path.replace("progressive", slug), pattern.sub(lambda m: replacements[m[0]], text)


def registrations(root, panel, slug, args):
    card = dict(gets="Documents", group=args.group, tested=False, shell=True,
                note="Not built yet, it opens the site for you to sign in and nothing more")
    path = root / "gui/providers.json"
    start = '  "providers": {\n'
    if panel.count(start) != 1:
        raise SystemExit("Check the panel card format before adding a provider.")
    result = {path: panel.replace(start, start + f'    "{slug}": {json.dumps(card)},\n')}
    row = f"| [`{slug}`](apps/{slug}) | {args.name} | {countries.name(args.country)} | Documents"
    for name, tail in (("README.md", " | **Untested, a first shell.** Nothing downloads yet. |"),
                       ("PROVIDERS.md", ". UNTESTED, a first shell that downloads nothing yet. | "
                        + json.loads(panel)["groups"][args.group] + " |")):
        path = root / name
        text = path.read_text(encoding="utf-8")
        rows = list(re.finditer(r"^\| \[`(\w+)`\].*\n", text, re.M))
        if not rows or any(key(m[1]) == slug or key(m[0].split("|")[2]) == slug for m in rows):
            raise SystemExit("Check for an existing provider in the two provider tables.")
        index = next((m.start() for m in rows if m[1] > slug), rows[-1].end())
        result[path] = text[:index] + row + tail + "\n" + text[index:]
    # These censuses deliberately name apps independently of their code.
    # Add one entry to each, never derive an exemption from a panel flag.
    names = {
        "core/tests/test_app_patterns_catalog.py": "AFTER_AUDIT = [",
        "core/tests/test_every_app_guard.py": "CLICK_NOTHING = {",
        "core/tests/test_signin_watch.py": "CANNOT_TELL = {",
        "core/tests/test_every_app_stops_when_its_list_stops_while_it_downloads.py": "NOT_A_LIST = {",
        "gui/tests/test_a_first_shell_in_the_panel.py": "SHELLS = {",
    }
    for file, start in names.items():
        path = root / file
        text = path.read_text(encoding="utf-8")
        if text.count("\n" + start) != 1:
            raise SystemExit("The shell lists changed. Ask a maintainer to check their format.")
        entry = f'    "{slug}",'
        if start.startswith("NOT_A_LIST"):
            entry = f'    ("{slug}", "NotBuilt"): "a first shell that lists and downloads nothing",'
        index = text.index("\n", text.index("\n" + start) + 1)
        result[path] = text[:index] + "\n" + entry + text[index:]
    return result


def main(argv=None, root=ROOT):
    panel = (root / "gui/providers.json").read_text(encoding="utf-8")
    cards = json.loads(panel)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("country", type=str.upper, choices=countries.NAMES)
    parser.add_argument("hosts", nargs="+", type=str.lower, help="Public front page host first")
    parser.add_argument("--group", required=True, choices=cards["groups"])
    for question, help_text in QUESTIONS.items():
        choices = ["one", "many"] if question == "accounts" else ["yes", "no"]
        parser.add_argument("--" + question, choices=choices + ["unknown"], default="unknown", help=help_text)
    args = parser.parse_args(argv)
    apps = root / "apps"
    slug, port = check_inputs(args, apps, cards["providers"])
    app = apps / slug
    notes = root / ".paperpull-contrib" / (slug + "-starter.md")
    if notes.exists() or notes.is_symlink() or notes.parent.is_symlink():
        raise SystemExit("The private starter notes already exist or are linked. Keep them and check the app.")
    catalog = json.loads((root / "docs/app-patterns.json").read_text(encoding="utf-8"))
    package = instructions(catalog, slug, args)
    updates = registrations(root, panel, slug, args)
    if any(path.resolve() != path.absolute() for path in [apps, notes.parent, *updates]):
        raise SystemExit("Use a checkout without links in the app or registration paths.")
    files = dict(shell(apps, slug, port, args))
    try:
        notes.parent.mkdir(exist_ok=True)
    except OSError:
        raise SystemExit("Could not create the .paperpull-contrib folder. Check the notes path.") from None
    app.mkdir()
    (app / "tests").mkdir()
    for name, text in files.items():
        newline = "\r\n" if name.endswith(".bat") else "\n"
        (app / name).write_text(text, encoding="utf-8", newline=newline)
    make_unix_launchers.build(app)
    with notes.open("x", encoding="utf-8") as output:
        output.write(package)
    for path, text in updates.items():
        path.write_text(text, encoding="utf-8")
    print(f"Created apps/{slug}. Not built. Read .paperpull-contrib/{notes.name} before continuing.")


if __name__ == "__main__":
    main()
