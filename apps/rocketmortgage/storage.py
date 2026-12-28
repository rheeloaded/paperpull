"""What makes the Rocket Mortgage app different. Everything else is paperpull_core.

This file holds Rocket Mortgage's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair Rocket Mortgage's *page* behavior, edit `rocketmortgage_site.py` instead.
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

STATEMENT = "Statement"
TAX = "Tax Document"
OTHER = "Other Document"

SPEC = AppSpec(
    provider="Rocket Mortgage",
    countries=("US",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("statements", "Statements"),
        Folder("tax_documents", "Tax Documents"),
        # Made only when a notice or another document is asked for.
        Folder("other_documents", "Other Documents", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={STATEMENT: "statements", TAX: "tax_documents"},
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "Rocket Mortgage Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads. Privacy notices and the like are
        # Other Document, left out unless added here.
        "document_types": [STATEMENT, TAX],
    },
    base_url="https://www.rocket.com/",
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
