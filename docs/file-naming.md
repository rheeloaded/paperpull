# Naming files with a template

The design for #50, before any of it is built. A person chooses how their
files are named from named fields, in the control panel, and a pattern can
skip what a provider does not know without leaving a stray separator
behind.

## What was decided

* **The engine is a small pattern language of our own**, named fields,
  optional sections, and a first-that-has-a-value choice. Not Jinja2. A
  template can never run code, an error names the field it is about, and
  a live preview is simple to build. Anything starting `{{` or `{%` is
  kept free for a Jinja mode later, if somebody ever needs one.
* **The settings page is a builder**, fields picked from a list and put in
  order, separators chosen, "skip if empty" ticked, with the pattern text
  shown beneath it for anybody who would rather type.
* **Two patterns, one for receipts and one for statements**, because they
  know different things. Any app can override its own.

## The syntax, draft

```
{date:yyyymmdd}[ - {provider}][ -- {number|kind}]
```

| Written | Means |
|---|---|
| `{field}` | the field's value |
| `{date:yyyy-mm-dd}` | a date in that shape, from `yyyy yy mm m dd d` and a month name `mmm` or `mmmm` |
| `[ ... ]` | an optional section, dropped whole, separators and all, when any field inside it is empty |
| `{a\|b\|c}` | the first of these that has a value |
| `/` | a folder, as in `{provider}/{year}/{date} {summary}` |

Everything else is written as it stands. The result is always made safe
for the file system the way names are today, cut to the path limit, and
given `.pdf`. A clash with an existing file is still told apart by the
order number, as it is today.

## Folders from a pattern

A `/` in a pattern puts files in folders (#101). The folders go inside the
folder each kind of document is already filed in, so with
`{provider}/{year}/{date:yyyy-mm-dd} {summary}` a Chase statement lands in
`Statements/Chase/2026/` and a tax form in `Tax Documents/Chase/2026/`.
Manual Review stays one flat folder whatever the pattern says.

* **Only the pattern's own `/` makes a folder.** A `/` inside a value, an
  account written `Joint/Savings` or a date written `{date:yyyy/mm}`, stays
  in that folder's or that file's name and is taken out when the name is
  made safe, as it always was. Nothing a provider writes can make a folder.
* **Each folder is made safe the way a file name is.** Characters Windows
  refuses come out, and so do dots and spaces at either end, so `..` is
  nothing and a masked account like `...1234` is the folder `1234`. A
  folder is at most 60 characters.
* **A folder whose fields are empty is left out.** With
  `{provider}/[{account}/]{date} {summary}` a document with no account is
  filed one folder up rather than in a folder with no name.
* **A pattern goes at most three folders deep, and every folder names a
  field.** A pattern that starts or ends with `/`, has two `/` in a row,
  has a folder of plain text such as `Statements/{date}`, or has a name
  after the last `/` with no field in it is refused with a message saying
  which, on the settings page and when a run starts.
* **The folders count toward the path limit.** A name is cut to fit
  `max_path_length` under its folders. Folders so deep that no name would
  fit, a folder that cannot be made because a file of that name is in the
  way, or a folder that would lead outside the folder of its kind through
  a link all leave the file in the folder of its kind with no folders. A
  folder never stops a download.

### Without a folder for each kind

A document is filed in the folder of its kind, and the folders a pattern
makes go inside it. An account with a documents folder of its own
(`documents_dir`) can leave that folder out with `"kind_folders": false`
in its config.json (#201), so with `{year}/{date:yyyy-mm-dd} {kind}`

```
9 Utilities/PG&E/Statements/2026/2026-10-07 Statement.pdf
```

becomes

```
9 Utilities/PG&E/2026/2026-10-07 Statement.pdf
```

* **Only the documents folder changes.** A download is still written and
  checked in the folder of its kind in the provider's own folder, a file
  that fails its check is still put aside in Manual Review there, and
  Logs, Diagnostics, Backups and the records stay where they are.
* **The Move brings documents out of their kind folders,** in the
  provider's own folder and in the documents folder alike, keeping the
  folders the pattern made. A folder of a kind it leaves empty in the
  documents folder is removed. When the documents folder changes, each
  document the account's records name that was filed this way in the one
  used before comes along to the new one, its pattern's folders kept, and
  any other file stays. The Documents
  settings count the documents still to move and offer the Move.
* **Every kind shares one folder, so the name has to say which kind a
  document is.** For a statements provider the pattern needs `{kind}`,
  which is the document's category, Statement or Tax Document. For a
  receipts provider it needs `{type}`, the purchase type, such as Online
  or In-Store, and `{kind}` too when the provider files invoices apart, as
  Target and Walmart do. A pattern folder named like a folder of a kind,
  as `{type}` folders are, is left where the pattern puts it.
  The field has to stand on its own, as a folder or in the name, not as
  one of a field's alternatives (`{number|kind}` is the number when there
  is one) and not in an optional section with another field. The usual
  names do not carry the kind for a statements provider, so they are not
  enough. A provider that files some kinds by name, as Anthem files ID
  cards and letters, keeps its kind folders.
* **A run stops before saving or moving anything** when the setting is
  not `true` or `false`, when the account has no documents folder of its
  own (documents would sit loose beside its records), or when the pattern
  does not say which kind a document is. The message names the kinds and
  the field the pattern needs. Login and the Support report still run,
  with documents in folders of their kind, and say why the setting was
  not taken.
* **Only what PaperPull filed there is touched.** The documents folder
  may be a broad one, such as your Documents folder, so Rename, the Move
  and a repair touch a file in it only when the Move filed it there.
  The Move writes down each document it files, by its size and a
  fingerprint of its bytes and never by its name, in
  `documents-filed-flat.json` in the provider's own folder, before it moves
  anything, so a document is still known after Rename gives it a new
  name. Beside each it notes which documents folder it filed the document
  in, by a fingerprint of the folder's path and never the path, once the
  document is there. Rename and the Move both go by that note, so they
  agree on where a document belongs after you change the documents folder,
  an account's folder or a pattern, even when one of those folders is
  inside another. A document filed by an earlier version has no note until
  a Move files it again, and its folder is read from where it is. Only the
  Move without kind folders writes a note. When Rename or a Move into kind
  folders files a noted document somewhere else, or the Move leaves it
  where it is as one in its own account's folder, the note is removed
  before anything moves, so a note never names a folder the document is no
  longer filed in. ING keeps no notes, since its Rename files by its own
  account folder rules, and reads the folders as before.
  Any other file there is left alone, even when a record names it.
  Documents filed this way by 0.69.0, before that file existed, are
  written down from the account's own saved records, and again on each
  run until each one there is read or found gone.
  An exact copy of a filed document counts as filed, and a filed document
  you edit no longer does, except while those records are still being
  read. A folder named like a folder of a kind,
  `Statements` or `Tax Documents` say, inside the documents folder is
  still the account's as before, whoever made it, so keep files of your
  own out of those.
* A folder of a kind that is a link or a junction is never removed when
  the Move empties it, only a real empty folder.
* Setting it back to `true` does not move documents back into folders of
  their kind. They stay where they are and are still found.
* Import history leaves `"kind_folders": false` out, and says so, since
  the documents folder it needs is not carried to the new computer. Set
  a documents folder there first, then set it again.

### A documents folder for each account

One sign-in often holds accounts of different kinds, checking and credit
cards at one bank say. An account with a documents folder of its own
(`documents_dir`) can send each of them to a folder of its own with
`"account_documents_dirs"` in its config.json (#201), each account named
as the site shows it, the way the Account column of the document index
has it. A name typed with a composed or a decomposed accent is one name.

```json
{
  "documents_dir": "D:/Documents/Banking/Testbank",
  "account_documents_dirs": {
    "Blue Card 1111": "D:/Documents/Credit Cards/Testbank",
    "Green Card 2222": "D:/Documents/Credit Cards/Testbank"
  }
}
```

* **Every account the map leaves out goes to `documents_dir`,** and so
  does every document whose account cannot be told. Without
  `documents_dir` the map is not used, and the run says so.
* **Each folder is held to the rules `documents_dir` is.** A full path,
  no browser profile, no folder holding the provider's own folder, and
  none of its Manual Review, Logs, Diagnostics or Backups. It may not sit
  inside the documents folder or another entry's folder, or hold one,
  since a document there would be in two accounts' folders at once.
  Several accounts may name the same folder. With `"kind_folders": false`
  it may not be the provider's own folder either, nor a link or junction
  to it, and neither may `documents_dir`. An entry that breaks a
  rule is said by its place in the map, entry 2 say, and never by the
  account's name, and that account's documents go to `documents_dir`.
  On PaperPull Server each folder has to be inside the data folder.
* **The control panel sees the map.** It refuses a folder for another
  provider or person that an entry names, sits inside or holds, and a
  download run or a Move of an account whose map names such a folder, or
  another one's documents folder, does not start and says which entry.
  The count of documents left to move sees where each account's go.
* **The Move takes each account's documents to its folder,** with the
  folders of its kind unless `"kind_folders": false`, and the index and
  the run state follow. Taking an entry out brings its documents back to
  `documents_dir` on the next Move.
* **A run says when an entry names no account the provider has listed,**
  by how many and never by name. A site that renamed an account is the
  most likely reason, and that account's documents go to `documents_dir`
  until the name in the map is changed. An entry for an account whose old
  name is still in the provider's records is not caught this way.
* **A run says when it lists an account name for the first time that the
  map does not name,** by how many and never by name. A rename shows this
  way, since the renamed account's new documents carry the new name, and so
  does a newly opened account. A name is new when it was not known at the
  end of the last listing read to its end, so a name a listing that
  stopped gave is still said on the next whole one. It is said on three
  runs at most, and no more once the map names it, so a closed or quiet
  account never draws it, and a first run with no history says nothing.
  The names known are kept in `account-names.json` in the output folder,
  each as a digest salted for that folder, never as the name.
* The map stays on the computer it was written on. Import history leaves
  it out, and a person added with Add a person starts without it.

### A name of your own for each account

Providers write an account's name each in their own way, `Blue Card
(...1111)` at one and `Green Card ...2222` or plain `Red Card` at another.
`"account_aliases"` in a config.json (#281) gives each account the name
`{account}` writes in file and folder names, each account named as the
site shows it, the way the Account column of the document index has it.
Spaces around a name do not count, and a name typed with a composed or a
decomposed accent is one name.

```json
{
  "filename_pattern": "{account}/{year}/{date} {summary}",
  "account_aliases": {
    "Blue Card (...1111)": "Blue Card 1111",
    "Green Card ...2222": "Green Card 2222",
    "Red Card": "Red Card 3333"
  }
}
```

* **Only the name changes.** The records, the index and the run state
  keep the account as the site lists it, so adding or changing an alias
  never downloads a document again. **Rename** moves the files already
  saved to their new names and folders, and back again when an entry is
  taken out.
* **An account the map leaves out keeps the name the site gives it.**
  The usual names carry no `{account}`, so the map changes a name only
  under a pattern that has it.
* **The map is used whole or not at all.** A run that may save or move a
  document stops before it does anything when an entry cannot be used,
  and says which by its place in the map, entry 2 say, never by an
  account's name or its alias. An alias has to be a folder's name as it
  stands, not empty, on one line, with no `/ \ : * ? " < > |`, no dot or
  space at either end, no name Windows keeps for a device (`CON`, `PRN`,
  `AUX`, `NUL`, `CONIN$`, `CONOUT$`, `COM0` to `COM9` and `LPT0` to
  `LPT9`, and those with a superscript ¹ ² or ³), no invisible character
  that changes how text is shown, such as a right-to-left mark, and no
  longer than 60 characters. Two accounts may not share one alias,
  however its capitals are written, since their files would share a
  folder, and one account written twice may not have two aliases, not
  even two that differ only in their capitals. Login and the Support
  report still run, without the map, and say so. The File names page and
  the Documents page say so too.
* **A run says when an entry names no account the provider has listed,**
  by how many and never by name. A site that renamed an account is the
  most likely reason, and that account's files carry the site's new name
  until the name in the map is changed. An entry for an account whose old
  name is still in the provider's records is not caught this way.
* **A run says when it lists an account name for the first time that the
  map does not name,** by how many and never by name, as the account map's
  notice does and from the same names known, so a name a listing that
  stopped gave is still said on the next whole one. It is said on three
  runs at most, and no more once the map names it. A rename shows this
  way, since the renamed account's new documents carry the new name, and so
  does a newly opened account.
* **A run says when an alias is also the name the site gives another
  account the map leaves out,** however its capitals are written, by how
  many and never by name. The two accounts' files then share a folder.
  Each file keeps a name of its own and nothing is lost, but giving that
  account a name in the map too keeps them apart.
* **It is not `account_labels`.** Ally, Capital One, Chase, Discover,
  Discover Bank, Interactive Brokers, Schwab, U.S. Bank and Vanguard read
  `account_labels`, which names an account when the list is read, into
  what the records keep, so Rename does not move files for a label
  changed later. The two stack. `account_aliases` is applied last, to the
  account as the records have it, the Account column of the index, so
  where an app writes its label there, the label is the alias's key.
* **`{summary}` keeps the site's name.** Many apps write the account, its
  label or its last digits into the summary as well, when the list is
  read, so two accounts' statements of one day have names of their own.
  An alias renames `{account}` and never the summary. These apps do it,
  1822direkt, AAFMAA, ADP Workforce Now, Affirm, Ally, Amazon Visa,
  American Express, American Family, Anthem, Apple Card, AT&T, Bank of
  America, BBVA, Capital One, Cetera, Charles Schwab, Chase, Chase
  Business, Citi, Coinbase, Consorsbank, DFAS myPay, Discover, Discover
  Bank, DKB, Dominion Energy, E-ZPass Virginia, ETRADE, Fairfax Water,
  FedEx, Fidelity, Golden 1, ING, Interactive Brokers, Invest529, M&T
  Bank, Marcus, MILITARY STAR, Navy Federal, Nelnet, NetBenefits, Newrez,
  PayPal, Renault Bank direkt, Robinhood, SBA, SMUD, Sparkasse Pforzheim
  Calw, State Farm, Stripe, T-Mobile, Target Circle Card, TSP, U.S. Bank,
  UKG, UPS, USAA, Vanguard, Verizon, Verizon Mobile, Wealthfront, Wells
  Fargo and Ziply Fiber. A pattern that leaves `{summary}` out of a name
  with `{account}` in it shows only the alias.
* **A folder of an account's own is kept by its site name.**
  `account_documents_dirs` names each account as the site shows it, alias
  or not. ING's folder for each Postbox tab is the tab's own and no alias
  renames it.
* **The map travels with the file naming pattern.** Import history
  carries it to the new computer, since aliases are names and not paths,
  and only a map a run there would use whole. A person added with Add a
  person starts without it. The control panel has no page for it, so it
  is written in config.json by hand, and the File names preview shows
  each alias.

### A name of your own for each kind

`{kind}` writes a document's kind in English, `Statement`, `Tax
Document`, `Other Document`, `Receipt` or `Invoice`, whatever language
the site is in. `"kind_aliases"` in a config.json (#300) gives each kind
the name `{kind}` writes instead, each kind written as `{kind}` writes it
now. Capitals and the spaces around and between its words do not count.

```json
{
  "filename_pattern": "{account}/{year}/{kind}/{date} {summary}",
  "kind_aliases": {
    "Statement": "Kontoauszüge",
    "Tax Document": "Steuerbescheinigungen",
    "Other Document": "Sonstige Dokumente"
  }
}
```

The names can be set once for every provider. On the **File names** page,
**Your own names for each kind** has a box for each kind, and **Every
provider** or **Only** the one chosen. A box left empty keeps the usual
name. The preview above shows the names while they are typed. **Save these
names** writes them to every account's config.json as
`"shared_kind_aliases"`, receipts and statements providers alike, or to
the chosen provider's as `"kind_aliases"`, with a copy of each config it
changes in that app's `Backups` folder first. Both hold the same kind of
map, and everything below is true of both.

* **A provider's own names win over the shared ones,** as its own
  `filename_pattern` does. They win whole. A kind its own map leaves out
  keeps its usual name and does not take the shared one, since two maps
  mixed could give two kinds one name. Emptying every box under **Only**
  the provider takes its own map out, and the shared names are used
  again. An own map that cannot be used stops the run, and the shared
  names are not used in its place.
* **Saving renames nothing.** The page then offers the same **1. Preview**
  and **2. Rename** as after a pattern is saved, for the providers whose
  names the save changed, and a provider with names of its own is left out
  of a shared change. Another save, during the preview or after it, needs a
  new preview before **2. Rename** is offered, and nothing can be saved
  there while files are being renamed.
* **A provider set up later does not have the shared names yet,** nor a
  shared pattern. Open the page on a provider that has them and press
  **Save these names** again, and the new one gets them.
* **Only the name changes.** The records keep the kind as the app knows
  it, so adding or changing a name never downloads a document again, and
  **Rename** moves the files already saved to their new names and
  folders, and back again when an entry is taken out.
* **The folder of each kind is not renamed.** A document is still filed
  in the app's folder for its kind, `Statements` say, or, with
  `"kind_folders": false`, straight in the documents folder. The map
  renames only what `{kind}` writes inside it.
* **The usual names change too, where they carry a kind.** A receipt's
  usual name ends in `Receipt` or `Invoice`, and a tax form's in `Tax
  Document`, and those take the name in the map. A statement's usual
  name carries no kind and stays as it is.
* **A kind the map leaves out keeps its name.**
* **The map is used whole or not at all,** held to the rules an
  account's alias is held to above, and said the same way, by its place
  in the map. Two kinds may not share one name, however its capitals are
  written, since a pattern that tells kinds apart by `{kind}` would put
  them in one folder. One kind written twice may not have two names. Two
  kinds may swap names, since each file is still named for its own
  record, but a name that is another kind's English name is easy to
  misread. Login and the Support report still run, without the map, and
  say so.
* **The map travels with the file naming pattern.** Import history
  carries both maps, and only one a run there would use whole. Unlike
  `account_aliases`, a person added with Add a person keeps it, since it
  names no account of anyone's. The File names preview shows each name.
* **What a shared failure file or recording keeps of a name.** A word of
  a kind's name that is also an ordinary English word the app knows,
  `Family` say, reads in a shared copy like any other word, and a word
  the app does not know, `Familie` say, is left out of it. A name made
  only of common English words can therefore be read in what you share.

**Rename** moves files into the folders a pattern names and back out of
them, the same way a download would file them now. Changing back to a
pattern with no `/` moves every file back to the folder of its kind. The
index and the run state follow every file, so nothing is downloaded again.
A folder left empty by a rename is removed, and a folder of a kind, such
as `Statements`, or a folder that still holds anything, never is. If a
ledger cannot be written after files moved, every file goes back where it
was and any folder made for it is removed. **Review Names** files each
receipt it renames the same way. A file is never moved to another folder
of a kind, and never over another file. When another file already has
its name in the folder it moves to, it is told apart as a download tells
it apart, by its order number or the end of its document id, and by `(2)`
when it has neither.

The order history carries a file's name and no path. Where a rename gives
two files of one name in two folders two new names, the order history row
of that name keeps the name it had rather than take the wrong one. The
bank transactions spreadsheet reads every statement by its full path and
names each with its folders, so two statements of one name are told apart
there.

## What each app actually knows

`tools/naming_fields.py` reads each app's record from its source, and with
`--installs` measures real archives, printing field names and counts and
never a value. The table below is from the maintainer's own thirty
archives on 2026-09-25. A percentage is how many of that app's records
fill the field. "yes" means the record has the field and there is no
archive to measure it against. Blank means the app's record has no such
field.

The columns map onto record fields as follows. **number** is an order
number or a document id, **kind** is the document type or category, and
**store** is the store or warehouse.

| app | records | date | kind | summary | title | number | account | period | total | store | purchase type | fulfillment |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| aafmaa | 60 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| adp | 22 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| affirm | 2 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| ally |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| amazon | 820 | 100% | 100% | 100% |  | 100% |  |  | 97% | 0% | 100% | 16% |
| amex | 128 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| amfam |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| anthem |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| applecard |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| att |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| capitalone |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| chase | 185 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| citi | 24 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| costco | 7 | 100% | 100% | 100% |  | 100% |  |  | 100% | 100% | 100% | 100% |
| discoverbank |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| discovercard |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| dominion | 43 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| ebay | 47 | 100% | 100% | 100% |  | 100% |  |  | 98% | 100% | 100% | 0% |
| etrade |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| fairfaxwater | 5 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| fidelity | 24 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| gap | 4 | 100% | 100% | 100% |  | 100% |  |  | 100% | 100% | 100% | 0% |
| github |  | yes | yes | yes |  | yes |  |  | yes | yes | yes | yes |
| golden1 |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| kroger |  | yes | yes | yes |  | yes |  |  | yes | yes | yes | yes |
| meijer |  | yes | yes | yes |  | yes |  |  | yes | yes | yes | yes |
| mtb | 93 | 100% | 100% | 100% | 100% | 100% | 0% | 0% |  |  |  |  |
| mypay | 35 | 100% | 100% | 100% | 100% | 100% | 0% | 0% |  |  |  |  |
| navyfederal | 64 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| netbenefits | 39 | 100% | 100% | 100% | 100% | 0% | 100% | 0% |  |  |  |  |
| newrez |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| paylocity | 12 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| pge |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| redcard | 26 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| robinhood | 99 | 99% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| sba |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| schwab |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| smud |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| statefarm |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| target | 140 | 100% | 100% | 100% |  | 100% |  |  | 100% | 76% | 100% | 23% |
| tmobile | 4 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| tsp | 25 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| ukg | 32 | 100% | 100% | 100% | 100% | 0% | 0% | 0% |  |  |  |  |
| usaa | 254 | 100% | 100% | 100% | 100% | 100% | 81% | 0% |  |  |  |  |
| usbank |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| verizon |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| verizonmobile |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |
| walmart | 61 | 100% | 100% | 100% |  | 100% |  |  | 100% | 0% | 100% | 3% |
| wealthfront | 115 | 100% | 100% | 100% | 100% |  | 100% | 7% |  |  |  |  |
| wellsfargo |  | yes | yes | yes | yes | yes | yes | yes |  |  |  |  |

### What it says

* **Every app fills date, kind and summary**, and provider and owner come
  from the app and its config. A default pattern can use only these and be
  right everywhere.
* **Receipts know much more.** Order number is filled in every one
  measured and total in nearly every receipt. Store is filled where the
  provider has stores and is empty for Amazon and Walmart, whose orders
  here are online.
* **Statements know little beyond the basics.** An account is filled
  where a provider holds several (Chase, Citi, Navy Federal, Fidelity,
  NetBenefits, USAA at 81 percent). A document number exists in three apps
  only, M&T, myPay and USAA. AAFMAA's showed 100 percent when this was
  measured, but it was the name of a control on the page, not a number,
  and AAFMAA no longer keeps it. A period is almost never filled, 7
  percent in Wealthfront and nothing anywhere else.
* **That is why the first-that-has-a-value choice matters.** A statements
  pattern that wants a number has to fall back to something, or it names
  most statements with a hole in them.

### One thing the audit found

**Amex fills no account in 128 statements**, where every other card
provider with several accounts fills it in all of them. Harmless with one
card, and a naming clash waiting to happen with two.

## The fields, first version

| Field | Receipts | Statements | From |
|---|---|---|---|
| `date` | yes | yes | the document's date |
| `year`, `month` | yes | yes | the same date |
| `provider` | yes | yes | the app |
| `owner` | yes | yes | the config, when set |
| `kind` | yes | yes | Receipt, Invoice, Statement, Tax Document |
| `summary` | yes | yes | what the app calls the document today |
| `number` | yes | four apps | order number, document id |
| `account` | where there are several | where there are several | the label the app shows, already masked |
| `total` | yes | no | the order total |
| `store` | where there is one | no | store or warehouse |
| `type` | yes | no | Online, In-Store |
| `part` | yes | yes | "2 of 3", when a document is split |

The preview shows beside each field how often this provider fills it, from
the person's own archive, so nobody builds a pattern on a field that is
always empty for them.

## Defaults that change nothing

One default pattern, for both kinds, reproduces today's names exactly, so
upgrading renames nothing.

```
{date:yyyy-mm-dd}[ {owner}] {provider} {summary}[ {kind}][ ({part})]
```

The first draft had a statements default without `{kind}`, and the test
that renders names both ways caught it. Statements carried whatever kind
the app passed too, usually nothing and sometimes Tax Document, so leaving
it out would have renamed those. Under the default, `{kind}` is exactly
what the app passed and nothing the record adds, because a statement's
record carries a category the old names never used.

`core/tests/test_naming.py` holds the default to a frozen copy of the old
builder across thousands of awkward inputs, empty dates, forbidden
characters, reserved names, owners and split documents, for both kinds.
Before it was committed the same comparison ran over every record in the
maintainer's thirty real archives, 18,908 names, and none differed.

## Setting a pattern

The control panel's **File names** tab builds one. Pick an app, click the
parts you want in order, choose a separator and a date shape, and tick
"skip if empty" for a part some documents lack. The preview shows what
the three newest files you already have would be called, and each part
shows how many of your files from that app have it. Save writes it to
every receipts app or every statements app, every account's config in
each, or to the chosen app alone. A copy of each config it changes goes
in that app's `Backups` folder first. Saving renames nothing.

After a save that changed something, the page offers to rename the files
you already have, in every app and every account the save changed. An
app with its own pattern is left out of a shared change, because the
shared pattern does not name its files. **1. Preview** runs each
app's `--rename` in turn and lists every file that would change, below
the buttons. **2. Rename** is offered only once that preview has
finished, and runs `--rename --apply` the same way. If
any app does not finish, the rest are not started and the page says
which one stopped.

A pattern can also be written into an app's config.json by hand.

```
"filename_pattern_receipts": "{date:yyyymmdd} - {provider}[ -- {number}]",
"filename_pattern_statements": "{date:yyyy-mm-dd} {provider}[ {account}] {kind}",
"filename_pattern": "..."
```

An app uses its own `filename_pattern` if it has one, then the one for
its kind, then the default. A pattern that cannot be used is reported
once when the run starts, with what is wrong and where, and the run goes
on with the default, because a typo in a setting must never be why a
download stops. `--rename` names files the same way a download does, so
running it after setting a pattern brings files already on disk into
line, preview first.

## What building it takes

All five steps are built.

1. `core/paperpull_core/naming.py`, the parser and renderer, with its
   tests, including every example on #50 and a pattern of every error.
2. `build_pdf_filename` takes the whole record. It is called in 74 places
   across the apps with the date, the summary and the kind only, so each
   call hands over the record as well, and a guard across every app holds
   it.
3. The patterns live in config, `filename_pattern_receipts` and
   `filename_pattern_statements`, with an app's own `filename_pattern`
   winning over both. `ensure_settings` adds nothing, since an absent
   pattern means the default.
4. The panel's settings page, the builder, the text box, and the preview
   on the three newest real files of the chosen app, with each field's
   fill rate.
5. On a change, the panel offers "rename existing files to match", which
   is `--rename`'s preview and then its apply. It was expected to need
   nothing new, and it needed one fix. `--rename` built a name from the
   ledger row alone, so under a pattern using a number, account, total,
   store or type it would have named a file differently from a download.
   It now hands the name builder the app's own record, found by the same
   key on both sides, which also let apps known by a document id find
   their records for the first time. The "(1 of 3)" of a split order is
   kept.

## Not in the first version

Changing case. Any logic beyond an optional section and a fallback.
Folders from a pattern came later, in the section above.
