"""What makes the 1&1 app different. Everything else is paperpull_core.

This file holds 1&1's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair 1&1's *page* behavior, edit `oneandone_site.py` instead.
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

# Invoices are all this app downloads. The core's word for a bill is
# "Statement", and the folder and the file names say Rechnung, as 1&1 does.
STATEMENT = "Statement"
ALL_KINDS = [STATEMENT]
INVOICE = "Rechnung"
# The one kind the first shell wrote in every config, before any was known.
OTHER = "Other Document"

SPEC = AppSpec(
    provider="1&1",
    countries=("DE",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("statements", "Rechnungen"),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={STATEMENT: "statements"},
    default_route="statements",
    csv_files=[
        CsvSpec("document_index_csv", "1&1 Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        "document_types": list(ALL_KINDS),
    },
    base_url="https://control-center.1und1.de/",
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
