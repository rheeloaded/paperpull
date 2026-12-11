"""What makes the AOK app different. Everything else is paperpull_core.

This file holds AOK's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair AOK's *page* behavior, edit `aok_site.py` instead.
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

# The kinds a statutory health insurer's postbox usually holds, for the
# request's "all documents in the postbox" (#303): certificates of
# membership and insurance, contribution statements and notices, the
# certificate of contributions for the tax return, and letters. Which kinds
# the postbox really sorts its documents into waits on the recording. They
# are all here from the first build because an install keeps the
# document_types it was set up with, and a kind added later would be left
# out of every run. The core knows "Statement", "Tax Document" and
# "Insurance Document". The folders carry German names, as the other German
# apps' do.
INSURANCE = "Insurance Document"
STATEMENT = "Statement"
TAX = "Tax Document"
MESSAGE = "Message"
OTHER = "Other Document"
ALL_CATEGORIES = [INSURANCE, STATEMENT, TAX, MESSAGE]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    INSURANCE: "Bescheinigung",
    STATEMENT: "Bescheid",
    TAX: "Steuerbescheinigung",
    MESSAGE: "Schreiben",
}


SPEC = AppSpec(
    provider="AOK",
    countries=("DE",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("insurance_documents", "Bescheinigungen"),
        Folder("statements", "Bescheide und Abrechnungen"),
        Folder("tax_documents", "Steuerbescheinigungen", precreate=False),
        Folder("messages", "Schreiben"),
        Folder("other_documents", "Sonstige Dokumente", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        INSURANCE: "insurance_documents",
        STATEMENT: "statements",
        TAX: "tax_documents",
        MESSAGE: "messages",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "AOK Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything. A
        # person who only wants Bescheinigungen drops the rest.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://meine.aok.de/",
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
