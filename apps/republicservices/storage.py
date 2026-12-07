"""What makes the Republic Services app different. Everything else is paperpull_core.

This file holds Republic Services' own facts, the folders it files into, how
a document routes to one, its CSV columns, and its config defaults.

To repair Republic Services' *page* behavior, edit `republicservices_site.py` instead.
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

# The kind the request asks for, the monthly invoices, filed as bills the
# way Starlink and SimpliSafe file theirs. Whatever else Republic Services'
# pages hold waits on the recording (#286) and files under Other Documents.
# Both are here from the first build because an install keeps the
# document_types it was set up with, and a kind added later would be left
# out of every run. The core knows "Statement".
STATEMENT = "Statement"
OTHER = "Other Document"
ALL_CATEGORIES = [STATEMENT]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    STATEMENT: "Invoice",
}

SPEC = AppSpec(
    provider="Republic Services",
    countries=("US",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("bills", "Bills"),
        Folder("other_documents", "Other Documents", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        STATEMENT: "bills",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "Republic Services Document Index.csv",
                DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.republicservices.com/",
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
