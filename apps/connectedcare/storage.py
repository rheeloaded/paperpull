"""What makes the Connected Care app different. Everything else is paperpull_core.

This file holds Connected Care's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair Connected Care's *page* behavior, edit `connectedcare_site.py` instead.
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

# Each claim on the Claims page gives two documents. The original EOB the
# portal keeps for most medical claims files as an Insurance Document under
# EOBs, as Anthem's do. The claim's own details, drawn from the page, file as
# a Statement under Claim Details, so a pharmacy claim, which has no EOB, is
# kept too.
INSURANCE = "Insurance Document"
STATEMENT = "Statement"
OTHER = "Other Document"
ALL_CATEGORIES = [INSURANCE, STATEMENT]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    INSURANCE: "Explanation of Benefits",
    STATEMENT: "Claim Details",
}

SPEC = AppSpec(
    provider="Connected Care",
    countries=("US",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("eobs", "EOBs"),
        Folder("claim_details", "Claim Details"),
        Folder("other_documents", "Other Documents", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        INSURANCE: "eobs",
        STATEMENT: "claim_details",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "Connected Care Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.connectedcarehealth.com/",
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
