"""What makes the ottonova app different. Everything else is paperpull_core.

This file holds ottonova's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair ottonova's *page* behavior, edit `ottonova_site.py` instead.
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

SETTLEMENT_INDEX_COLUMNS = [
    "Settlement Number", "Settlement Date", "Settlement Kind", "Settlement File",
    "Claim ID", "Claim Status", "Invoice Amount EUR", "Refund Amount EUR", "Payout Amount EUR",
    "Invoice Title", "Invoice Uploaded", "Invoice Document ID",
    "Settlement Document ID",
]

# Settlements are all this app downloads.
STATEMENT = "Statement"
ALL_CATEGORIES = [STATEMENT]

# 2026_04_24-Service settlement 2026-067.pdf, the style of the settlements
# already filed by hand, with the insurer's own number.
FILENAME_PATTERN = "{date:yyyy_mm_dd}-Service settlement[ {summary}]"


# A report built again from the site's lists, not a ledger of what was saved,
# so it is not one of the csv_files the core keeps.
SETTLEMENT_INDEX_NAME = "ottonova Settlement Index.csv"


SPEC = AppSpec(
    provider="ottonova",
    countries=("DE",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("statements", "Leistungsabrechnungen"),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={STATEMENT: "statements"},
    default_route="statements",
    csv_files=[
        CsvSpec("document_index_csv", "ottonova Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        "document_types": list(ALL_CATEGORIES),
        "filename_pattern": FILENAME_PATTERN,
    },
    base_url="https://www.ottonova.de/",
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
