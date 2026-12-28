"""What makes the Rushmore Servicing app different. Everything else is paperpull_core.

This file holds Rushmore Servicing's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair Rushmore Servicing's *page* behavior, edit `rushmoreservicing_site.py` instead.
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

# The Monthly, Escrow, Tax and Miscellaneous tabs, in that order.
STATEMENT = "Statement"
ESCROW = "Escrow Statement"
TAX = "Tax Document"
OTHER = "Other Document"
ALL_CATEGORIES = [STATEMENT, ESCROW, TAX]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    STATEMENT: "Statement",
    ESCROW: "Escrow Statement",
    TAX: "Tax Form",
}

SPEC = AppSpec(
    provider="Rushmore Servicing",
    countries=("US",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("statements", "Statements"),
        Folder("escrow_statements", "Escrow Statements"),
        Folder("tax_documents", "Tax Documents"),
        Folder("other_documents", "Other Documents", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        STATEMENT: "statements",
        ESCROW: "escrow_statements",
        TAX: "tax_documents",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "Rushmore Servicing Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.rushmoreservicing.com/",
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
