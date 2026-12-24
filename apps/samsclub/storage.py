"""What makes the Sam's Club app different. Everything else is paperpull_core.

This file holds Sam's Club's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair Sam's Club's *page* behavior, edit `samsclub_site.py` instead.
"""
from __future__ import annotations

from pathlib import Path

from paperpull_core import storage as _core
from paperpull_core.spec import (AppSpec, CsvSpec, DOCUMENT, Folder,
                                 INFRASTRUCTURE_FOLDERS)

DOCUMENT_INDEX_COLUMNS = [
    "Account Holder",
    "Document Date", "Category", "Document Summary", "Document Title",
    "Period", "PDF Filename", "PDF Full Path", "PDF File Size",
    "PDF Page Count", "Source URL", "Classification Confidence",
    "Downloaded At", "Verified At", "Processing Status", "Notes",
]

# The core's classifier has no kind for a receipt, so everything this shell
# may file is an Other Document, and the folder it lands in is Receipts. A
# receipt kind of its own waits on the recording (#371), when the real build
# knows what the receipts look like. The kind is here from the first build
# because an install keeps the document_types it was set up with, and a kind
# added later would be left out of every run.
OTHER = "Other Document"
ALL_CATEGORIES = []

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    OTHER: "Receipt",
}

SPEC = AppSpec(
    provider="Sam's Club",
    countries=("US",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("receipts", "Receipts"),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={},
    default_route="receipts",
    csv_files=[
        CsvSpec("document_index_csv", "Sam's Club Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.samsclub.com/",
    rules_filename="document_rules.json",
)

_core.bind(SPEC)

PROJECT_DIR = SPEC.project_dir

# The shared API, re-exported so the orchestrator's imports read as they always did.
from paperpull_core.storage import (  # noqa: E402  (must follow bind)
    CsvFile, JsonStore, Paths, atomic_write_json, atomic_write_text,
    backup_file, build_pdf_filename, ensure_owner, load_config, now_iso,
    sanitize_component, set_filename_owner, title_case, unique_path,
)
