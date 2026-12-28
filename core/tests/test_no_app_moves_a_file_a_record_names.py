"""No app moves or deletes a file because a record names it, unless the
file is one the account holds.

A record names its file, and a history imported from another computer, or
a progress.json edited by hand, can name any file on this one. AT&T's
repair at start, American Family's same-PDF check and NetBenefits' held
statements each moved the file a record named, so such a history moved a
file of this computer's into Manual Review (a private report of
2026-11-10). Each asks renaming.held_document first now, which holds only a
document in a folder the account files in once links and ".." are
followed, and is never a link.

This reads every function of every app that reads a record's path or the
account's records, and moves, renames or deletes a file, and asks for that
check in it. A function that moves only the file its own run just wrote is
listed here with that reason. On 2b761d6c it flagged the three above.
"""
import ast
import os
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Never into a virtual environment a checkout keeps beside an app's code,
# nor a copy a build or an install made (test_no_census_reads_a_copy_a_build_made).
SKIP = {"tests", ".venv", "venv", "__pycache__", "node_modules", "build", "dist",
        "site-packages"}
RECORD_KEYS = {"pdf_path", "file"}
# Path.replace and Path.rename take one argument, where str.replace takes two.
MOVES = {"replace": 1, "rename": 1, "unlink": None, "remove_unkept": None}
CALLS = {"os.replace", "os.rename", "os.renames", "os.remove", "os.unlink", "shutil.move",
         "shutil.rmtree", "receipt_pdf.move_to_review"}
CHECKS = {"held_document", "held_row"}

# Functions that move only what their own run just wrote. Reviewed 2026-11-14.
JUST_WRITTEN = {
    "amfam/amfam_docs.py:download_one": "the download it just wrote, or its quarantine",
    "anthem/anthem_docs.py:_save_collected": "the PDF and companions it just wrote",
    "bilt/bilt_docs.py:download_one": "the download it just wrote, or its quarantine",
    "hanseatic/hanseatic_docs.py:_set_aside_if_stray": "the file this run saved last, kept "
                                                       "in memory (_last_saved) when it "
                                                       "was written, never read off a record",
    "netbenefits/netbenefits_docs.py:_own_or_combined": "out_path, a download or a held file "
                                                       "_judge_held checked with held_document",
    "robinhood/robinhood_docs.py:_settle_tax_form": "the tax form download_one just wrote",
    "spectrum/spectrum_docs.py:download_one": "the download it just wrote, or its quarantine",
}


def _sources(root=None):
    for top, dirs, files in os.walk(root or REPO / "apps"):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.endswith("browser-profile"))
        for name in sorted(files):
            if name.endswith(".py"):
                yield Path(top) / name


def _reads_records(fn) -> bool:
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                and n.args and isinstance(n.args[0], ast.Constant)
                and n.args[0].value in RECORD_KEYS):
            return True
        if (isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant)
                and n.slice.value in RECORD_KEYS):
            return True
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and (
                n.attr == "pdf_path" or (n.attr == "progress" and ast.unparse(n.value) == "self")):
            return True
    return False


def _moves(fn) -> list:
    out = []
    for n in ast.walk(fn):
        if not isinstance(n, ast.Call):
            continue
        if ast.unparse(n.func) in CALLS:
            out.append(n.lineno)
        elif isinstance(n.func, ast.Attribute) and n.func.attr in MOVES:
            want = MOVES[n.func.attr]
            if want is None or (len(n.args) == want and not n.keywords):
                out.append(n.lineno)
    return out


def _checks(fn) -> bool:
    return any(isinstance(n, ast.Call) and ast.unparse(n.func).split(".")[-1] in CHECKS
               for n in ast.walk(fn))


def _flagged() -> dict:
    found = {}
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        where = path.relative_to(REPO / "apps").as_posix()
        for fn in ast.walk(tree):
            if (isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and _reads_records(fn)
                    and _moves(fn) and not _checks(fn)):
                found["%s:%s" % (where, fn.name)] = _moves(fn)
    return found


def test_a_file_a_record_names_is_moved_only_once_the_account_is_found_to_hold_it():
    found = _flagged()
    unchecked = {k: v for k, v in found.items() if k not in JUST_WRITTEN}
    assert not unchecked, ("these move or delete a file and read the records, with no "
                           "renaming.held_document in them: %s" % unchecked)


def test_every_function_listed_as_moving_what_it_just_wrote_is_still_there():
    """So the list is the review it says it is, never a list of names gone."""
    gone = set(JUST_WRITTEN) - set(_flagged())
    assert not gone, gone

# All remaining moves outside Manual Review. Count each call in its function,
# including the successful invoice branch of Amazon and Target. Looking at
# moves first also finds one whose destination has an unfamiliar name.
OTHER_MOVES = {
    "amazon_receipts.py _place_invoice if kept, shared_folder.move(staged, out)": 1,
    "capture.py take_download shared_folder.move_in(src, out_path)": 1,
    "capture.py take_download shared_folder.place_new(staged, out_path)": 1,
    "capture.py take_new_pdf shared_folder.move_in(src, out_path)": 1,
    "delivery.py _finish shared_folder.place_new(staged, out_path)": 1,
    "meijer_receipts.py _second_capture second.replace(out_path)": 1,
    "netbenefits_docs.py _judge_held at.replace(back)": 1,
    "newrez_site.py from_folder shared_folder.move_in(os.path.join(dl_dir, new[0]), out_path)": 1,
    "pdf_reader.py _trim os.replace(beside, path)": 1,
    "shared_folder.py move_to_review move_new(source, target, staged=False, review=True)": 1,
    "receipt_pdf.py open_zip os.replace(tmp, zip_path)": 1,
    "renaming.py _moved_across part.rename(target)": 1,
    "renaming.py _retried_rename source.rename(target)": 1,
    "renaming.py _write_review_list os.replace(part, where)": 1,
    "renaming.py review_names old_path.rename(new_path)": 1,
    "renaming.py review_names sibling.rename(target)": 1,
    "robinhood_docs.py _settle_tax_form path.replace(final)": 1,
    "robinhood_site.py keep_fetched tmp.replace(out_path)": 1,
    "shared_folder.py _rename_refusing os.rename(src, dst)": 1,
    "shared_folder.py copy_new place_new(tmp, path)": 1,
    "shared_folder.py move os.replace(src, dst)": 3,
    "shared_folder.py move shutil.move(str(src), str(dst))": 1,
    "shared_folder.py move_in place_new(src, path)": 1,
    "shared_folder.py move_in place_new(tmp, path)": 1,
    "shared_folder.py move_new os.replace(src, dst)": 1,
    "shared_folder.py place_new move_new(staged, path)": 1,
    "shared_folder.py write_new place_new(tmp, path)": 1,
    "shared_folder.py write_print move_new(path, aside)": 1,
    "shared_folder.py write_print move_new(aside, path)": 1,
    "shared_folder.py write_print place_new(tmp, path)": 1,
    "shared_folder.py write_whole os.replace(tmp, path)": 1,
    "spectrum_site.py take_mobile part.replace(out_path)": 1,
    "storage.py atomic_write_text os.replace(tmp, path)": 1,
    "storage.py free_to_write os.replace(path, path)": 1,
    "storage.py refile shared_folder.move_new(path, target, staged=False)": 1,
    "strike_docs.py write_bytes os.replace(part, path)": 1,
    "target_receipts.py _place_invoice if kept, staged.replace(out)": 1,
    "target_receipts.py _take_invoice again.replace(staged)": 1,
    "tualatin_site.py _fetch tmp.replace(out_path)": 1,
    "wealthfront_docs.py _save_companions shared_folder.move(held, extra_path)": 1,
}


def test_every_move_into_manual_review_uses_the_shared_move():
    found = Counter()
    paths = list(_sources()) + list(_sources(REPO / "core" / "paperpull_core"))
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        aliases = {}
        for statement in ast.walk(tree):
            if isinstance(statement, ast.Import):
                aliases.update({a.asname: a.name for a in statement.names if a.asname})
            elif isinstance(statement, ast.ImportFrom):
                for a in statement.names:
                    aliases[a.asname or a.name] = f"{statement.module}.{a.name}"
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            func = call.func
            name = ast.unparse(func)
            first, dot, rest = name.partition(".")
            name = aliases.get(first, first) + dot + rest
            method = name.rsplit(".", 1)[-1]
            if method not in ("replace", "rename", "renames", "move", "move_new",
                              "move_in", "place_new"):
                continue
            if name == "page.mouse.move":
                continue
            if method == "replace" and name not in ("os.replace", "pathlib.Path.replace") and not (
                    len(call.args) == 1 and not call.keywords
                    or any(k.arg in ("target", "dst") for k in call.keywords)):
                continue  # str.replace, date.replace and dataclasses.replace
            what = ast.unparse(call)
            node = call
            while node in parents and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parents[node]
                if isinstance(parent, ast.If) and node in parent.body and ast.unparse(parent.test) == "kept":
                    what = "if kept, " + what
                node = parent
            found[f"{path.name} {getattr(node, 'name', '')} {what}"] += 1
    allowed = Counter(OTHER_MOVES)
    assert not found - allowed, found - allowed
    assert not allowed - found, ("remove obsolete moves", allowed - found)
