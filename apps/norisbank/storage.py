"""What makes the norisbank app different. Everything else is paperpull_core.

This file holds norisbank's own facts, the folders it files into, how a
document routes to one, its CSV columns, and its config defaults.

To repair norisbank's *page* behavior, edit `norisbank_site.py` instead.
"""
from __future__ import annotations

import re
from collections import Counter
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

# Include the document kinds requested in #294 from the first install.
STATEMENT = "Statement"
CARD = "Credit Card Statement"
SECURITIES = "Securities Document"
TAX = "Tax Document"
CONTRACT = "Contract Information"
MESSAGE = "Message"
OTHER = "Other Document"
ALL_CATEGORIES = [STATEMENT, CARD, SECURITIES, TAX, CONTRACT, MESSAGE]

# The words a file name carries when document_rules.json has no better
# ones for a title.
FALLBACK_SUMMARY = {
    STATEMENT: "Kontoauszug",
    CARD: "Kreditkartenabrechnung",
    SECURITIES: "Wertpapierdokument",
    TAX: "Steuerbescheinigung",
    CONTRACT: "Vertragsinformation",
    MESSAGE: "Mitteilung",
}

SPEC = AppSpec(
    provider="norisbank",
    countries=("DE",),
    project_dir=Path(__file__).resolve().parent,
    kind=DOCUMENT,
    folders=[
        Folder("statements", "Kontoauszuege"),
        Folder("card_statements", "Kreditkartenabrechnungen"),
        Folder("securities_documents", "Wertpapierdokumente"),
        Folder("tax_documents", "Steuerbescheinigungen"),
        Folder("contract_information", "Vertragsinformationen", precreate=False),
        Folder("messages", "Mitteilungen", precreate=False),
        Folder("other_documents", "Sonstige Dokumente", precreate=False),
        *INFRASTRUCTURE_FOLDERS,
    ],
    routes={
        STATEMENT: "statements",
        CARD: "card_statements",
        SECURITIES: "securities_documents",
        TAX: "tax_documents",
        CONTRACT: "contract_information",
        MESSAGE: "messages",
    },
    default_route="other_documents",
    csv_files=[
        CsvSpec("document_index_csv", "norisbank Document Index.csv", DOCUMENT_INDEX_COLUMNS),
    ],
    config_defaults={
        "pilot_count": 1,
        "document_types": list(ALL_CATEGORIES) + [OTHER],
    },
    base_url="https://meine.norisbank.de/olb/",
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


# The ISO currency codes a norisbank account's name may end in. Only what is
# shown in a file's path loses it. The account itself, which is part of a
# document's identity, is never changed.
CURRENCIES = frozenset(
    "EUR USD GBP CHF JPY CAD AUD NZD SEK NOK DKK PLN CZK HUF RON BGN TRY CNY "
    "HKD SGD ZAR AED".split())
_ENDS_IN_CURRENCY = re.compile(r"^(.*\S)\s+([A-Z]{3})$")


def without_currency(account: str) -> str:
    """The account without a currency code standing alone at its end."""
    found = _ENDS_IN_CURRENCY.match(account or "")
    return found.group(1) if found and found.group(2) in CURRENCIES else account


def names_in_paths(accounts, own: dict) -> dict:
    """What {account} shows for each account, by account name, as
    naming.account_aliases takes it. `own` is the person's own
    account_aliases, which always win.

    The currency is left off. It stays for two accounts that would then
    share a folder, and for one whose short name a person's alias already
    uses, so no two accounts are mixed in one folder."""
    full = sorted({name for name in map(_core.account_name, accounts) if name})
    short = {account: without_currency(account) for account in full}
    count = Counter(name.casefold() for name in short.values())
    taken = {alias.casefold() for alias in own.values()}
    shown = {}
    for account in full:
        if account in own:
            continue
        name = short[account]
        if (count[name.casefold()] > 1 or name.casefold() in taken
                or _core.account_folder_name(name) != name):
            name = account
        shown[account] = name
    return shown
