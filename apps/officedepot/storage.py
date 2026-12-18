"""What makes the Office Depot app different. Everything else is paperpull_core.

This file holds Office Depot's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair Office Depot's *page* behavior, edit `officedepot_site.py` instead.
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
# receipt kind of its own waits on the recording (#370), when the real build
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
    provider="Office Depot",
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
        CsvSpec("document_index_csv", "Office Depot Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.officedepot.com/",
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
