"""What makes the CHECK24 app different. Everything else is paperpull_core.

This file holds CHECK24's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair CHECK24's *page* behavior, edit `check24_site.py` instead.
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

# The kinds the request lists (#290), contracts and their confirmations,
# insurance policies, invoices, loan documents, and what the portal's own
# mailbox may hold. Which kinds the Kundenbereich really sorts its documents
# into is not known. The recording shows a type, a name and a description for
# each, and no word of them. They are all here from the first build because
# an install keeps the document_types it was set up with, and a kind added
# later would be left out of every run. The core knows "Statement",
# "Tax Document" and "Insurance Document". The folders carry German names,
# as the other German apps' do.
CONTRACT = "Contract Information"
INSURANCE = "Insurance Document"
STATEMENT = "Statement"
LOAN = "Loan Agreement"
TAX = "Tax Document"
MESSAGE = "Message"
OTHER = "Other Document"
ALL_CATEGORIES = [CONTRACT, INSURANCE, STATEMENT, LOAN, TAX, MESSAGE]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    CONTRACT: "Vertragsunterlagen",
    INSURANCE: "Versicherungsunterlagen",
    STATEMENT: "Rechnung",
    LOAN: "Kreditunterlagen",
    TAX: "Steuerbescheinigung",
    MESSAGE: "Mitteilung",
}


SPEC = AppSpec(
    provider="CHECK24",
    countries=("DE",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("contract_information", "Vertragsunterlagen"),
        Folder("insurance_documents", "Versicherungsunterlagen"),
        Folder("statements", "Rechnungen"),
        Folder("loan_documents", "Kreditunterlagen", precreate=False),
        Folder("tax_documents", "Steuerbescheinigungen", precreate=False),
        Folder("messages", "Mitteilungen", precreate=False),
        Folder("other_documents", "Sonstige Dokumente", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        CONTRACT: "contract_information",
        INSURANCE: "insurance_documents",
        STATEMENT: "statements",
        LOAN: "loan_documents",
        TAX: "tax_documents",
        MESSAGE: "messages",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "CHECK24 Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 5,
        # Which kinds a run downloads, once it can download anything. A
        # person who only wants Vertragsunterlagen and Rechnungen drops the
        # rest.
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://www.check24.de/",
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
