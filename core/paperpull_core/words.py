"""What a page's words may become in a file somebody posts.

A recording, a Diagnose file, a download attempt and a failure file are
all written to be attached to a public issue. Each used to take what a
page said and run it through redaction, which removes the shapes
somebody thought of, a long run of digits, an email, an amount, a
greeting, the owner's name. A word is none of those. An account's id
made mostly of letters goes straight through in a downloaded file's
name, and so do a street address and a vehicle in the samples a
Diagnose file keeps.

So nothing here removes anything. A file is built from this list of
words. A word on it is kept as the page wrote it. Any other word is
written as its shape, every letter as a and every digit as 9, so a link
reading "Statement for Zorvex 0400" comes out as "Statement for aaaaaa
9999". A maintainer still sees which control it was, how long the rest
was and where its numbers sat, and nothing that was only the account's.

    from paperpull_core.words import shape, shape_label, words_for, write_shaped

    words = words_for(provider="Example Bank", site=site)
    label = shape_label(text, words)
    write_shaped(path, info, words)

WHAT MAY LEAVE

    a word on the list         KNOWN below, written in this file
    the app's own name         from what its source calls it, words_for
    a shape                    a for a letter, 9 for a digit
    punctuation                one character at a time, as it was
    a fixed string             Fixed, for a sentence or a time we wrote
    a count or a yes or no     bounded, in shape_tree

A card's product name is spelled in words of the list too, "Citi Custom
Cash", and the list alone kept it (#103). So a string a page wrote that
can name something, a title, a row, a control, an option, keeps only
KINDS, the words that say what kind of document, when, and what part of
the page. shape_label does that for one string, and shape_tree does it
for every string of a file except beneath a key of MACHINERY, an address
or the field names of an answer, where the whole list stays.

The account holder's own name, as the app was given it, is never kept,
even when a part of it is a word on the list. A greeting's name, an
email address and an amount are written as words of ours before
anything else is looked at, so that their length does not leave either.

ADDING A WORD

A word goes on the list when it is the kind of word a provider writes
on a page or in an address for every customer alike. Never a name, a
place, a street, a vehicle, a merchant or a product, and never because
one recording needed it. A word left off costs a maintainer one round of
asking. A word that should not be there costs somebody their privacy,
and it cannot be taken back once posted.
"""
from __future__ import annotations

import functools
import json
import re
import string
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------
# Lowercase, split on whitespace. A word of one letter is never on it, so
# an initial always leaves as its shape.

_GRAMMAR = """
about above across after again against ago all almost along already also although
always am among an and another any anybody anyone anything anywhere are around as at
away back be became because become becomes been before behind being below beside
besides between beyond both but by can cannot could did do does doing done down
during each either else enough even ever every everyone everything few for from
further get gets getting give given gives giving go goes going gone got had has have
having he her here hers herself him himself his how however if in inside instead into
is it its itself just last least less let lets like likely many may me might mine more
most much must my myself near nearly need needed needs neither never new next no
nobody none nor not nothing now of off often on once one only onto or other others
otherwise our ours ourselves out outside over own per please rather same see seen
several shall she should since so some someone something sometimes soon still such
than that the their theirs them themselves then there therefore these they this those
though through thus till to together too toward towards under unless until up upon us
very via was way ways we well were what whatever when whenever where whether which
while who whoever whole whom whose why will with within without would yet you your
yours yourself yourselves don doesn didn isn wasn aren weren won wouldn couldn
shouldn
"""

_NUMBERS = """
zero one two three four five six seven eight nine ten eleven twelve thirteen
fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty
seventy eighty ninety hundred thousand million billion first second third fourth
fifth sixth seventh eighth ninth tenth half quarter double single multiple twice
number numbers numbered nbr num no
"""

_TIME = """
year years yearly annual annually month months monthly week weeks weekly biweekly
semimonthly semiannual day days daily date dates dated time times timed timing today
yesterday tomorrow tonight now current currently recent recently latest newest
oldest earliest previous prior past future period periods cycle cycles season
seasonal ytd mtd qtd fiscal calendar am pm morning afternoon evening night hour hours
hourly minute minutes min mins second seconds sec secs ms millisecond milliseconds
timestamp timezone utc gmt est edt cst cdt mst mdt pst pdt since thru through until
till start started starting starts end ended ending ends begin beginning begins began
early earlier late later lately due expires expiry expiration
january february march april may june july august september october november december
jan feb mar apr jun jul aug sep sept oct nov dec
monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur
thurs fri sat sun weekday weekend
"""

_PAGE = """
home homepage menu menus main nav navigation navbar header footer sidebar breadcrumb
breadcrumbs back forward next previous prev more less show shows showing shown hide
hides hidden view views viewing viewed viewer open opens opening opened close closes
closing closed cancel canceled cancelled ok okay yes submit submitted continue
continued done save saves saved saving edit edits editing delete deleted remove
removed add added create created update updated updates change changed changes manage
managed managing select selected selection choose chosen choice choices option
options apply applied reset clear cleared refresh reload retry try tried again search
searched searching filter filters filtered sort sorted sorting order ordered
ascending descending asc desc expand expanded collapse collapsed toggle toggled
details detail summary summaries overview settings setting preferences preference
profile help support contact contacts faq faqs learn info information tips tip guide
center centre page pages paging pagination pager top bottom left right link links
linked button buttons btn tab tabs tabbed list lists listed listing item items row
rows column columns col cols table tables cell cells grid card cards panel panels
dialog dialogs modal modals popup popups popover window windows frame frames iframe
icon icons image images img logo label labels labeled labelled title titles text
texts heading headings section sections content contents container wrapper body
field fields input inputs form forms checkbox checkboxes radio dropdown dropdowns
picker pickers selector selectors listbox combobox textbox textarea menuitem tooltip
banner alert alerts notice notices message messages notification notifications inbox
mailbox mail mailed mailing email emails print prints printable printer printing
printed preview download downloads downloading downloaded upload uploads uploaded
export exports exported import imported share shared sharing send sending sent
request requests requested go goto visit visited find found get got access accessed
login logon logoff logout logged signin signon signout sign signed signing register
registered registration enroll enrolled enrollment unenroll unenrolled activate
activated deactivate enable enabled disable disabled verify verified verifying
verification confirm confirmed confirming accept accepted agree agreed decline
declined proceed finish finished complete completed incomplete pending processing
processed loading loaded load ready error errors warning warnings success successful
successfully failed failure failures fail unavailable available unable denied
expired invalid valid required optional step steps action actions click clicked
clicking press pressed tap fill filled check checked uncheck unchecked skip skipped
stop stopped wait waited waiting begin opening closing new old other more all
welcome hello hi hey good thanks thank sorry standard basic advanced simple quick
merchant merchants seller sellers vendor vendors partner partners
any each every none select ok
"""

_PEOPLE = """
account accounts acct accts user username usernames users member members membership
customer customers client clients owner owners holder holders cardholder cardmember
accountholder primary secondary joint authorized authorised beneficiary
beneficiaries spouse dependent dependents personal business businesses individual
family household employer employers employee employees company companies
organization organisation password passwords passcode passkey pin code codes otp mfa
sso twofactor factor security secure secured question questions answer answers
device devices trust trusted remember session sessions timeout token tokens key keys
id ids identity identification challenge captcha robot human nickname nicknames name
names middle full preferred address addresses street phone phones mobile cell
contact person people you your yours
"""

_DOCUMENTS = """
document documents doc docs edoc edocs edocument edocuments statement statements
stmt stmts estatement estatements ebill ebills bill bills billing billed invoice
invoices receipt receipts ereceipt ereceipts letter letters notice correspondence
report reports reporting form forms tax taxes taxform taxforms taxable confirmation
confirmations confirms trade trades traded agreement agreements disclosure
disclosures prospectus prospectuses policy policies declaration declarations decs
proof coverage coverages claim claims eob eobs explanation benefit benefits
paperless paper electronic digital archive archived archives history historical
record records file files filename filenames pdf pdfs copy copies original duplicate
attachment attachments enclosure certificate certificates contract contracts terms
conditions schedule schedules yearend summary notices supplement supplemental
amendment amended corrected correction form1099 consolidated composite
"""

_MONEY = """
payment payments pay pays paid paying payer payee payees payable payout payouts
payoff autopay recurring scheduled overdue balance balances amount amounts total
totals subtotal minimum maximum max fee fees charge charges charged credit credits
credited debit debits debited deposit deposits deposited withdrawal withdrawals
withdraw transfer transfers transferred wire wires ach eft check checks checking
cheque cheques chequing
savings saving money market cd cds ira iras roth rollover hsa fsa brokerage
retirement pension annuity annuities investment investments invest investing
investor investors portfolio portfolios position positions holding holdings asset
assets fund funds funding mutual stock stocks share shares bond bonds dividend
dividends interest principal escrow mortgage loan loans lending lend borrow borrower
lender line lines rate rates apr apy cash cashback reward rewards point points mile
miles bonus offer offers dispute disputes fraud visa mastercard wallet bank banks
banking online atm branch routing transaction transactions txn txns activity
activities posted post cleared purchase purchases purchased refund refunds refunded
return returns returned sale sales sold buy bought sell order orders shipment
shipments shipping shipped ship delivery deliveries delivered tracking track package
packages store stores warehouse pickup curbside instore cart checkout price prices
pricing quantity qty product products withholding withholdings deduction deductions
deductible earnings earning gross net wage wages salary paycheck paychecks paystub
paystubs stub stubs payslip payslips payroll direct employment job jobs hours
overtime pto leave insurance insured insurer premium premiums copay coinsurance plan
plans policyholder auto home homeowners renters life health
pharmacy provider providers network vehicle vehicles
car cars property utility utilities energy electric electricity gas water sewer
trash usage meter service services outage phone wireless internet tv cable data
toll tolls tag tags transponder violation violations usd dollar dollars cent cents
currency estimated estimate estimates actual budget budgets goal goals spending spend
contribution contributions contribute allocation allocations distribution
distributions vesting vested match matched financial finance finances gift gifts
coupon coupons discount discounts membership subscription subscriptions renewal
renew renewed premium income expense expenses year balance due paid trip trips ride
rides eats delivery fare fares
"""

_WEB = """
http https www com net org gov mil edu io co uk api apis rest graphql gql json xml
html htm xhtml csv tsv txt ajax svc static assets asset js css app apps application
applications web webapp site sites portal portals auth oauth saml callback redirect
redirects returnurl url urls uri href src path paths host hosts query params param
parameter parameters fragment hash index default root base version versions status
state states data result results response responses kind kinds type types value
values uuid guid count counts size sizes limit offset per range ranges modified
fetch init config meta metadata cookie cookies headers header length encoding
charset utf gzip octet stream binary plain blob png jpg jpeg gif svg webp zip docx xls
xlsx xlsm ods odt rtf ofx qfx qbo qif eml ics myaccount myaccounts dashboard desktop
browser browsers chrome edge firefox safari mobile secure login www2 cdn
"""

# The words the files themselves are written in. The keys of a recording, a
# failure file and a Diagnose file, an element's kind, a role, the names of
# attributes the page shapes are built from, and the phrases the apps use
# for what they were doing. A word of ours that was not here would come out
# as its shape, which loses nothing private and makes the file harder to
# read, and core/tests/test_words.py fails on it.
_OURS = """
paperpull recording recorded survey surveyed diagnose diagnostics failure kind
provider schema command note notes extra postmortem journal entries entry dropped
discover pilot resume rename
oldest limit seen counts bodies read too large unreadable elsewhere matched visible
counted evaluation engine declared playwright css syntax invalid nodes node signal
classes has testid box display visibility position len on screen ready overflow graphics gpu software
scroll height width anything largest errors rejections saved bytes expected least
kept candidates accepted rejected identity outcome refused unverified checked
verified unknown chars requests method methods query keys shape shapes path step
steps action locator how role roles tag tags marked where unresolved structure root
truncated children child other attrs attr data shadow roots iframes in frame opened tab new effect
navigated landed download printed requests guard allows providers own site repeat
malformed print without stamp fill submit click select check value redacted at
waits winner elapsed strategy strategies attempts already late satisfied while
waiting phase phases operation ordinal chose collection selector precondition
attached result route change same unnamed wait sign documents rows recognized
collect collected samples category period error timestamp signed out challenge row table
pdf links download attrs found title survey pages responses opened from off
followed bill controls safe headings url status type method post keys query shape
control tab role text href category summary period date kind has link landed
discovery trace attempt attempts cards became empty missing years offered history entries
customer notes isolated isolation answered unanswered reach reached raised render
rendered renders validate validated validation capture captured capturing archive
opened deliver delivered fetch fetched list listed menu named neither nor nothing
partway pass passed place placed prints refused record session show showed stopped
take taken trip trips twice went appear asked call came carried checks could
different gave hand looked made pickers query raise searched store survey tab tabs
when would year twice span spans display block inline flex contents none
static relative absolute fixed sticky visible hidden collapse scroll auto clip
loading interactive complete same hash host unknown timeout navigation detached
selector not_found blocked spinner skeleton placeholder backdrop scrim lightbox fade
shown invisible inactive active expand enabled container wrapper inner outer
column item cell print printable noprint screen only
accordion drawer overlay sheet elements facts flow dom idle locked parse parser
patch put reason restored settled test watching string bool boolean null float int
str list nonetype more key keys item items bytes kept nested deep deeper example
area run runs shell tile tiles
aborted agrees ahead alone ambiguous appeared arrived assignments authorization
batch batches calls carrying channel characters charitable clusters connected dataset
datasets demand description discovered distance distinct drawn duration ease
element eligible events expression external extracted finishing folder food
free frequency fuel fulfillment generic grocery hint holds include insert known layout
legacy locale longest look looks manual mapped marketplace markets masked matches
media mobility mode moved naming occurrence opener openers origin originating
origins parent parsed pattern photo pump purchaser quarterly raw readable
received redirected redrawn ref refetch reloaded resource review sample say says said
scheme screenshot scrolled scrolling segments selects self serve station super
supermarkets system ticked travel turned turns ui unchanged unfinished unit units
unread unsure upcoming variables verdict walked want wanted wash words written wrong
country language categories workflow crypto reference lookup alias care msg uid csrf
seq januar februar juni oktober dezember okt dez kilobytes source sources
switcher layer maintainer repair repairs repaired built public ran
answering carries census clickable crowded decides embedded false fits hold land
listened mechanism reads refuses sits stand sure trying unlabeled unrecognized viewers
walk word side stayed proxy flight gal gallon gallons regular plus diesel unleaded
approved minus symbol
covered unheard
v1 v2 v3 v4 v5 v6 v7 v8 v9 1xx 2xx 3xx 4xx 5xx
"""

# Kinds of element, the ARIA roles and the attribute names a page's shape is
# built from, so the recorder's structure lists come through whole.
_MARKUP = """
html head body title meta link script style div span section article aside nav main
header footer form fieldset legend label input button select option optgroup
textarea output details summary dialog menu ul ol li dl dt dd table caption thead
tbody tfoot tr th td col colgroup iframe img picture svg canvas video audio source
track figure figcaption pre code blockquote address abbr em strong small sub sup b i
u s q br hr wbr time noscript object progress meter template slot frameset
search custom other text a h1 h2 h3 h4 h5 h6
alert alertdialog application banner cell checkbox columnheader combobox
complementary contentinfo definition directory document feed grid gridcell group
heading list listbox listitem log marquee math menubar menuitem menuitemcheckbox
menuitemradio navigation note presentation progressbar radio radiogroup region row
rowgroup rowheader scrollbar searchbox separator slider spinbutton status switch tab
tablist tabpanel term textbox timer toolbar tooltip tree treegrid treeitem
aria testid automation qa cy labelledby describedby controls expanded haspopup
modal live pressed owns sort tabindex readonly colspan rowspan placeholder rel alt
src href target action lang scope multiple disabled checked selected required
hidden open download value values id class name type role for method
"""

# German, since amazon.de is supported and a recording there reads in it.
_GERMAN = """
rechnung rechnungen bestellung bestellungen konto kontoauszug kontoauszüge
herunterladen drucken anzeigen ansehen übersicht zahlung zahlungen datum jahr monat
bestellt geliefert versand lieferung rücksendung rücksendungen details mein meine
alle weitere zurück weiter suchen
"""

KNOWN = frozenset(
    w for w in " ".join((_GRAMMAR, _NUMBERS, _TIME, _PAGE, _PEOPLE, _DOCUMENTS,
                         _MONEY, _WEB, _OURS, _MARKUP, _GERMAN)).lower().split()
    if len(w) >= 2)

# What follows an apostrophe in a contraction, kept after a word so that
# "don't" is not written "don'a". A possessive's s is one of these, and the
# name before it is shaped like any other word.
_AFTER_APOSTROPHE = frozenset(("s", "t", "d", "m", "re", "ve", "ll"))
_APOSTROPHES = frozenset(("'", chr(0x2019)))

# A file's own kind, kept after its last dot in lowercase. Anything else
# after a dot is a word like any other.
EXTENSIONS = frozenset("""
pdf csv tsv txt zip gz xls xlsx xlsm ods doc docx odt rtf html htm xml json ofx qfx
qbo qif png jpg jpeg gif tif tiff bmp webp heic eml msg ics
""".split())

# ---------------------------------------------------------------------------
# The words a name may keep
# ---------------------------------------------------------------------------
# The list above is the words a site writes for every customer, and a card's
# product name is made of those too. "Citi Custom Cash" kept Custom and Cash,
# and a Diagnose file posted publicly said which cards its owner held (#103).
# No list of single words can tell an ordinary word from one standing in a
# name, so a string that can name something, a document's title, a row, a
# control, an account picker's option, a heading, keeps only these. They say
# what kind of document it is, when, and what part of the page, and none is
# a word a product, a merchant, a person or an account is named with. The
# app's own name is kept with them.
#
# A word goes here only when it is already on KNOWN, and never one that
# names a kind of account (checking, savings, credit, card, loan, brokerage)
# or that a product is named with (cash, custom, double, rewards, preferred,
# select, plus, one, gold, travel, business, premium, home, go). A word left
# off makes a maintainer read a shape. A word that should not be here puts
# somebody's cards in a public issue.

_LABEL_DOCUMENTS = """
document documents doc docs edoc edocs statement statements stmt stmts estatement
estatements ebill ebills bill bills billing invoice invoices receipt receipts
ereceipt ereceipts letter letters notice notices correspondence report reports form
forms tax taxes taxform taxforms confirmation confirmations agreement agreements
disclosure disclosures declaration declarations claim claims eob eobs explanation
benefit benefits paperless electronic archive archived archives history record
records file files pdf pdfs copy copies yearend summary supplement supplemental
amended corrected correction composite
escrow earnings wage wages paystub paystubs stub stubs payslip payslips
contribution contributions distribution distributions withholding coverage policy
policies insurance account accounts activity transaction transactions payment
payments pay due
"""

_LABEL_PAGE = """
page pages download downloads downloaded view views print printable preview save
show hide more less next prev previous back close expand expanded collapse
collapsed search filter sort apply cancel continue menu link links button buttons
tab tabs row rows table tables list item items column columns cell cells heading
headings header footer dialog modal frame control controls option options picker
pickers dropdown section sections panel panels label labels title titles text
field fields sign signed signin signout login logout session expired timeout found
not none no yes unread unknown error errors failed refused read could be number
numbers id url urls http https www com online html htm json api application octet
stream email amount div span ul ol li nav main aside article iframe img svg input
textarea tr td th thead tbody alert region presentation settings profile
overview support messages inbox notifications preferences status shown showed never
covered pressed clicked opened closed empty missing skipped stopped ready pending done
kept turned off on type types kind kinds relative absolute
"""

# Words of the grammar and of time a name could be spelled with, or a payee
# named, and the short names of days, "Sun" among them.
_NOT_IN_A_LABEL = frozenset("""
one go goes going gone way ways well own up upon together beyond near nearly very
everyone everything anybody anyone nobody someone something whoever whatever
mon tue tues wed thu thur thurs fri sat sun season seasonal future
anywhere more everywhere somewhere
""".split())

KINDS = frozenset(
    w for w in " ".join((_GRAMMAR, _TIME, _LABEL_DOCUMENTS, _LABEL_PAGE)).lower().split()
    if len(w) >= 2 and w not in _NOT_IN_A_LABEL) & KNOWN

# Where a file holds the provider's own machinery, a web address, the field
# names of an answer, the method and status of a request, or a sentence of
# ours, every word on KNOWN stays, since a repair is read from those words
# and a page does not write its names there. Everywhere else in a file built
# by shape_tree, a page's string keeps only KINDS. A key added tomorrow is
# held to KINDS until somebody puts it here.
MACHINERY = frozenset("""
url urls landed_on landed href hrefs path paths endpoint query documents_route
href_shape origins shape shapes fields top_keys
key_shape post_keys request_keys row_keys item_fields headers headers_kept
variables method status accept note notes row_counts selectors step reason why verdict
state stop address addresses
""".split())

# What an answer held, rather than its fields, under a key of MACHINERY, a
# sample of a field's values or a record read whole. Back to KINDS, since
# a nickname or a product is one of those values.
VALUES = frozenset("""
distinct_sample sample samples sample_records records values example examples
example_clusters option_sample
""".split())

# A key written the way a program names a field, lowercase with underscores,
# is one of ours or a field of an answer. A key with a space or a capital is
# how a page writes a name, "Custom Cash ...1234", and is held to KINDS like
# any other string a page wrote. Inside the machinery a key in camel case,
# statementsByYear, is an answer's field too.
_OUR_KEY = re.compile(r"[a-z][a-z0-9_]*")
_FIELD_KEY = re.compile(r"[a-z][A-Za-z0-9_]*")

# Everything that is neither a letter nor a digit nor a space, and is
# written as itself. A character outside these leaves as "?".
_MARKS = frozenset(string.punctuation) | frozenset(chr(c) for c in (
    0x2022, 0x00b7, 0x2026, 0x2013, 0x2014, 0x2018, 0x2019, 0x201c, 0x201d,
    0x00ab, 0x00bb, 0x00a9, 0x00ae, 0x2122, 0x00b0, 0x00a7, 0x00b6, 0x20ac,
    0x00a3, 0x00a5, 0x00a2, 0x00d7, 0x00f7, 0x00bf, 0x00a1
))

# Written in place of what they stand for before anything else is looked
# at, so their length does not leave either. Both words are on the list.
EMAIL = "<email>"
AMOUNT = "<amount>"


class Fixed(str):
    """A string this program wrote, a sentence in its source or a time off
    its own clock, which shape_tree leaves as it is. Never a page's."""
    __slots__ = ()


def _fixed_fields(**fields) -> dict:
    """Mark field names written by the program. The values still get shaped."""
    return {Fixed(key): value for key, value in fields.items()}


# ---------------------------------------------------------------------------
# One string
# ---------------------------------------------------------------------------

_RUN = re.compile(r"[^\W_]+|\s+|.", re.S)
# An address, a part before an @ of letters, digits and . + - _, and a host of
# two labels or more after it. _emails finds what this pattern's sub would, an
# address at the first place one can begin after the last one, without trying
# the pattern from every character of a long run, which took seconds.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EMAIL_HOST_RE = re.compile(r"[\w-]+(?:\.[\w-]+)+")
_EMAIL_LOCAL_RE = re.compile(r"[\w.+-]")


def _emails(text: str) -> str:
    """Every address as EMAIL, the same as _EMAIL_RE.sub. A match can begin
    only in the run of address characters right before an @, and from any
    place in that run it reaches the same @ and the same host, so the first
    place in the run not already taken by the last address is where it
    begins. Each @ is read once and each character a few times at most."""
    out = []
    done = 0          # where the text not yet written begins
    at = text.find("@")
    while at != -1:
        begin = at
        while begin > done and _EMAIL_LOCAL_RE.match(text[begin - 1]):
            begin -= 1
        host = _EMAIL_HOST_RE.match(text, at + 1) if begin < at else None
        if host:
            out.append(text[done:begin])
            out.append(EMAIL)
            done = host.end()
            at = text.find("@", done)
        else:
            at = text.find("@", at + 1)
    out.append(text[done:])
    return "".join(out)


_MONEY_RE = re.compile("[$%s%s]" % (chr(0x20ac), chr(0x00a3))
                       + r"\s?-?\d[\d,]*(?:\.\d+)?")


@functools.lru_cache(maxsize=128)
def _declared_hosts(path: str) -> tuple:
    """The hosts a site module's source lists in ALLOWED_HOSTS, read from
    the file and never from the module. An app can add to that list while
    it runs, and Golden 1 adds its vendor's host when that tab opens, so
    what the module holds then is partly a page's."""
    import ast
    from pathlib import Path
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return ()
    named = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            named[node.targets[0].id] = node.value.value
    hosts = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "ALLOWED_HOSTS" for t in node.targets):
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == "ALLOWED_HOSTS" and node.value is not None:
            value = node.value
        else:
            continue
        for part in ast.walk(value):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                hosts.append(part.value)
            elif isinstance(part, ast.Name) and part.id in named:
                hosts.append(named[part.id])
    return tuple(hosts)


def words_for(provider: str = "", site=None) -> frozenset:
    """The app's own words, from what its source calls it.

    The provider's name as the app writes it, the name of its site module
    and the hosts that module's source lists, so "American Family" and
    amfam_site give american, family and amfam, and Golden 1 its vendor's
    host. All of it is written in the app's source. Nothing here is read
    from a page, a config or a host learned at run time."""
    found = set()
    module = str(getattr(site, "__name__", "") or "").rsplit(".", 1)[-1]
    if module.endswith("_site"):
        module = module[:-len("_site")]
    path = getattr(site, "__file__", None)
    hosts = _declared_hosts(str(path)) if path else ()
    for source in (provider, module) + hosts:
        # A run of letters, and a run of letters and digits whole, so the
        # host golden1.com and the module golden1_site read as golden1 and
        # not as golden9. A digit on its own is never one of these.
        for run in re.findall(r"[^\W_]+", str(source or "")):
            if len(run) >= 2 and not run.isdigit():
                found.add(run.lower())
        for run in re.findall(r"[^\W\d_]+", str(source or "")):
            if len(run) >= 2:
                found.add(run.lower())
    return frozenset(found)


@functools.lru_cache(maxsize=64)
def _vocabulary(words: frozenset, private: tuple, base: frozenset = KNOWN,
                alias: tuple = ()) -> frozenset:
    """The list, the app's own words, and never the owner's, nor the words of
    a name the person gave a kind (redact.alias_words), except one that is
    among the app's own words, the provider's name or its host, which the
    app writes in every file it shares."""
    return (base | words) - frozenset(private) - (frozenset(alias) - words)


def _private(include_owner=True) -> tuple:
    from .redact import private_words
    return tuple(sorted({w.lower() for w in private_words(include_owner=include_owner)}))


def _owner() -> tuple:
    from .redact import owner_words
    return tuple(sorted({w.casefold() for w in owner_words()}))


def _alias() -> tuple:
    from .redact import alias_words
    return tuple(sorted({w.lower() for w in alias_words()}))


# The only words of two letters a run may be split into. Any word of the
# list could be, and "Mayon" read as may and on, a surname kept whole.
_JOINERS = frozenset(("my", "id", "of", "to", "on", "in", "by", "at", "or"))


def _splits(low: str, vocab: frozenset) -> bool:
    """Whether a run of letters is words of the list written together,
    myaccount or statementsandtaxes. Three letters at least a piece, or
    one of the few short words such a run is joined with."""
    n = len(low)
    if n < 5 or n > 40:
        return False
    ok = [True] + [False] * n
    for i in range(2, n + 1):
        for j in range(max(0, i - 24), i - 1):
            piece = low[j:i]
            if ok[j] and piece in vocab and (len(piece) >= 3 or piece in _JOINERS):
                ok[i] = True
                break
    return ok[n]


def _camel(run: str) -> list:
    """statementDate as statement and Date, PDFFile as PDF and File."""
    pieces, start = [], 0
    for i in range(1, len(run)):
        a, b = run[i - 1], run[i]
        after = run[i + 1] if i + 1 < len(run) else ""
        if (a.islower() and b.isupper()) or (a.isupper() and b.isupper() and after.islower()):
            pieces.append(run[start:i])
            start = i
    pieces.append(run[start:])
    return pieces


def _known(piece: str, vocab: frozenset, private: tuple) -> bool:
    """A word of the list, in any case. Words written together are looked
    for only in lowercase, the way an address or a key joins them, since a
    capitalized word is how a page writes a name."""
    low = piece.lower()
    if low in private:
        return False
    if low in vocab:
        return True
    if not piece.islower():
        return False
    # ebusiness, eservices, the electronic prefix on one word of the list.
    if len(low) >= 5 and low[0] == "e" and low[1:] in vocab:
        return True
    return _splits(low, vocab)


# Inside a token that is not all words of the list, a word of the list is
# kept only when it is at least this long. An id of thirteen letters and
# digits kept some short word ("AT", "NO", "PDF") in one case in twenty
# when every word was kept, and in one in five hundred with this.
_ALONE = 4


_HEX = frozenset("0123456789abcdefABCDEF")

# Three or more groups of hex characters joined by - or _, a GUID whole,
# cut short or with something glued to one end. When a group holds a digit
# every group is shaped whole, since a group with none ("cafe", "dead",
# "feed") can be words of the list too.
_HEX_CHAIN_RE = re.compile(r"(?<![^\W_])[0-9A-Fa-f]+(?:[-_][0-9A-Fa-f]+){2,}(?![^\W_])")


def _hex_chains(text: str) -> list:
    """Where the chains with a digit and a hex letter stand. A chain of
    digits alone, a date, is all 9s anyway and is left out. Shaping again
    can shape a little more (add-fee-x2 is a chain once its x is an a),
    never less."""
    return [m.span() for m in _HEX_CHAIN_RE.finditer(text)
            if any(c.isdigit() for c in m.group()) and any(c.isalpha() for c in m.group())]


def is_hex_id(tok: str) -> bool:
    """Letters and digits mixed, every one a hex digit, 3f2a or be99. An
    identifier, never a word, so none of its letters may be read as one
    (#254, "be" of a GUID kept as a word of the list)."""
    return (set(tok) <= _HEX and any(c.isdigit() for c in tok)
            and any(c.isalpha() for c in tok))


def _whole(text: str) -> str:
    """Every digit as 9 and every other letter or numeral as a, a Roman
    numeral or a fraction too, and any other character kept."""
    return "".join("9" if c.isdigit() else "a" if c.isalnum() else c for c in text)


# A word kept beside a number in an identifier's place is three letters at
# least. A word of two (be, on, at, id) turns up inside an id by chance, and
# ON12AT34 kept both of its words.
_WORD_BESIDE_A_NUMBER = 3

# A run of digits this long is an account's or a document's number. Glued to
# a word, statement12345678, the whole token is that number's.
_LONG_DIGITS = 6

# A run of letters this long in mixed case, cut by its capitals into short
# pieces and not all words of the list, is a token, base64 or one like it,
# and is shaped whole however many long words it happens to spell.
_LONG_LETTERS = 16

# Base64 and its URL form, joined by + - or _ and ending in = at most twice,
# with a capital, a small letter and a digit somewhere in it.
_BASE64_RE = re.compile(r"(?<![A-Za-z0-9+=_-])[A-Za-z0-9+_-]{16,}={0,2}(?![A-Za-z0-9+=_-])")

# Runs of letters and digits joined by one - _ or . each, a reference, a
# file's name without its kind, a host, a GUID of any group sizes.
_CHAIN_RE = re.compile(r"(?<![^\W_])[^\W_]+(?:[-_.][^\W_]+)+(?![^\W_])")


def _base64_spans(text: str, vocab: frozenset) -> list:
    """Where the base64 tokens stand. A span whose every part between its
    + - and _ is plain (_plain_part) is words and a number written as a
    constant, YEAR_ENDING_STATEMENT_v1, and is left to the rest."""
    return [m.span() for m in _BASE64_RE.finditer(text)
            if any(c.isupper() for c in m.group()) and any(c.islower() for c in m.group())
            and any(c.isdigit() for c in m.group())
            and not all(_plain_part(p, vocab) for p in re.split(r"[-_+]", m.group().rstrip("="))
                        if p)]


# The units a short number of ours is written with, wait_5s, timeout_30ms,
# 2x, page2of5.
_UNITS = frozenset(("s", "ms", "x", "of"))

# A number in a key of ours is two digits at most.
_KEY_DIGITS = 2

_UNIT_PART_RE = re.compile(r"\d{1,%d}(?:%s)?" % (_KEY_DIGITS, "|".join(sorted(_UNITS))))


def _key_of_ours(pieces: list) -> bool:
    """Whether a run of letters and digits is a key of ours rather than an
    identifier, words of the list and numbers of two digits at most, each
    number with a unit or none, documentId2, page2of5, row2Id. A word of
    two letters counts only when it is one that joins others (_JOINERS) and
    a word of three letters or more stands beside it, so ON12AT34 is an id.
    pieces are _token's, a hex word against a number already unknown."""
    worded = False
    after_digit = False
    for piece, known in pieces:
        if known is None:
            if len(piece) > _KEY_DIGITS:
                return False
            after_digit = True
            continue
        if after_digit and piece in _UNITS:
            pass
        elif not known:
            return False
        elif len(piece) >= _WORD_BESIDE_A_NUMBER:
            worded = True
        elif piece.lower() not in _JOINERS:
            return False
        after_digit = False
    return worded


def _base64_letters(tok: str) -> bool:
    """A long run of letters that reads as base64 rather than words written
    together. Its capitals cut it into pieces mostly one or two letters long,
    QmFzZVNjcmlw, where a name in code, insertAdjacentHTML, has long ones."""
    if len(tok) < _LONG_LETTERS or tok.isupper() or tok.islower():
        return False
    pieces = _camel(tok)
    short = sum(1 for p in pieces if len(p) <= 2)
    return short >= 3 and short * 2 >= len(pieces)


def _plain_part(part: str, vocab: frozenset) -> bool:
    """Whether one part of a chain is a number alone or words of the list,
    each three letters at least, so the chain is words and a number rather
    than an identifier. statement_2031-02 is, acct-be-99 is not. A word of
    the list written with its digit, v1 or 2xx, is the list's own and is
    plain at any length (eob.v1.summary, status_2xx)."""
    if part.isdigit():
        return True
    if len(part) == 1:
        # One letter, the R of 1099-R, is shaped as a letter in any case.
        return True
    if part.lower() in vocab and any(c.isdigit() for c in part):
        return True
    if sum(c.isalpha() for c in part) < _WORD_BESIDE_A_NUMBER:
        return False
    if part.lower() in vocab:
        return True
    # Words written together, listIdCard, or words and a short number, page2,
    # as _token keeps them. Its rule for letters and digits mixed holds a
    # word beside a number to three letters at least.
    return _token(part, vocab) == re.sub(r"\d", "9", part)


def _id_chains(text: str, vocab: frozenset) -> list:
    """Where the chains with a digit stand that are identifiers, any part of
    which is not plain (_plain_part). A chain of words and a number, a
    file's name or a date, is left to be shaped token by token. A file's
    kind at the end, .pdf, is no part of the identifier and stays out."""
    spans = []
    for m in _CHAIN_RE.finditer(text):
        a, b = m.span()
        chain = m.group()
        stem, dot, ext = chain.rpartition(".")
        if dot and stem and ext.lower() in EXTENSIONS:
            chain, b = stem, b - len(ext) - 1
        if any(c.isdigit() for c in chain) and not _plain_chain(re.split(r"[-_.]", chain), vocab):
            spans.append((a, b))
    return spans


def _one_case(text: str) -> bool:
    """Letters written the way a word is, small, capitals or capitalized,
    never the mixed case of a random id, tOP or CYPm."""
    letters = "".join(c for c in text if c.isalpha())
    return bool(letters) and (letters.islower() or letters.isupper() or letters.istitle())


def _plain_chain(parts: list, vocab: frozenset) -> bool:
    """Every part plain. A short word that joins others, the id of
    order-action-0-select-id, and a short number with its unit, the 2s of
    after_click_2s, are plain beside a part that is a word of three letters
    or more with no digit, and never in a chain of short words and numbers
    alone, ON-12-AT-34.

    A part with no digit that keeps no letter, the ERR and PROTOCOL of
    ERR_HTTP2_PROTOCOL_ERROR, leaves as its shape either way. It is plain
    when the chain's words and its numbers are both ours, a word written in
    one case beside it, a word with a short number among its parts (HTTP2)
    and every other part with a digit such a word or a number alone. An
    id's random parts, aWD-V9-CYPm or QFWKHF-THE-93, never are."""
    def worded(p):
        return (p.isalpha() and len(p) >= _WORD_BESIDE_A_NUMBER and _plain_part(p, vocab)
                and _token(p, vocab) != "a" * len(p))

    def ours_with_a_digit(p):
        letters = sum(c.isalpha() for c in p)
        return p.isdigit() or (letters >= _WORD_BESIDE_A_NUMBER and _one_case(p)
                               and _plain_part(p, vocab))

    has_word = any(worded(p) for p in parts)
    with_a_digit = [p for p in parts if any(c.isdigit() for c in p)]
    numbers_ours = (has_word and any(worded(p) and _one_case(p) for p in parts)
                    and any(not p.isdigit() for p in with_a_digit)
                    and all(ours_with_a_digit(p) for p in with_a_digit))
    return all(_plain_part(p, vocab)
               or (has_word and (p.lower() in _JOINERS or _UNIT_PART_RE.fullmatch(p)))
               or (numbers_ours and not any(c.isdigit() for c in p)
                   and set(_token(p, vocab)) == {"a"})
               for p in parts)


def _token(tok: str, vocab: frozenset, private: tuple = ()) -> str:
    """One run of letters and digits. Kept whole when it is a word of the
    list, or its letters are all words of the list (statementDate,
    page2, acct123Summary), with every digit a 9 either way. Otherwise each
    letter part is shaped unless it is a word of the list long enough not
    to turn up inside an id by chance.

    An identifier is always shaped whole and keeps no word of the list
    (#254). A hex identifier (is_hex_id), a run of letters and digits mixed
    unless its letters are words of the list of three letters or more and
    its number is short, and a long run of letters in mixed case that is not
    all words of the list."""
    if tok.lower() in vocab:
        return tok
    if is_hex_id(tok):
        return _whole(tok)
    pieces = []
    for run in re.findall(r"[^\W\d_]+|\d+", tok):
        if run[0].isdigit():
            pieces.append((run, None))
        elif run.lower() in private:
            pieces.append((run, False))
        elif _known(run, vocab, private):
            pieces.append((run, True))
        else:
            pieces.extend((p, _known(p, vocab, private)) for p in _camel(run))
    # Hex letters right against a digit are part of an id glued to a word,
    # be12Payment or statementBE99, so they are never read as a word.
    for i, (piece, known) in enumerate(pieces):
        if known and set(piece) <= _HEX and any(
                0 <= j < len(pieces) and pieces[j][1] is None for j in (i - 1, i + 1)):
            pieces[i] = (piece, False)
    whole = all(known for _, known in pieces if known is not None)
    digits = [p for p, known in pieces if known is None]
    if digits and len(digits) < len(pieces):
        # Letters and digits mixed. Words and a short number, page2 or
        # acct123Summary, a number and its unit, 30000ms, or an identifier,
        # shaped whole.
        if private and not whole and any(p.lower() in private for p, known in pieces if not known):
            return _whole(tok)
        unit = len(pieces) == 2 and pieces[0][1] is None and (
            pieces[1][1] or pieces[1][0] in _UNITS)
        if _key_of_ours(pieces) or (unit and len(pieces[0][0]) < _LONG_DIGITS):
            return re.sub(r"\d", "9", tok)
        if (not whole or any(len(p) >= _LONG_DIGITS for p in digits)
                or (not unit and any(known and len(p) < _WORD_BESIDE_A_NUMBER
                                     for p, known in pieces))):
            return _whole(tok)
    elif not digits and not whole and _base64_letters(tok):
        return _whole(tok)
    out = []
    for piece, known in pieces:
        if known is None:
            out.append("9" * len(piece))
        elif known and (whole or len(piece) >= _ALONE):
            out.append(piece)
        else:
            out.append("a" * len(piece))
    return "".join(out)


def _greeted(text: str) -> list:
    """Where a greeting's name stands, "Welcome back, Bill", which leaves as
    its shape whatever the list says about its words. Registered owner
    words are checked whether or not the page greets the owner."""
    from .redact import _GREETING_RE
    return [(m.end(1), m.end()) for m in _GREETING_RE.finditer(text)]


# A person's name can be made only of words that are otherwise kept, June
# Bill or Grant Will. These are the words that are also a common given name
# or surname. The first lines are on KNOWN. The last line is not, and is here
# because one of them beside a word of the list still marks that word as
# part of a name. Words that only name a control or a kind of document (View,
# Next, Statement, Tax) must never be added, since one of them in a run keeps
# the whole run.
_NAME_CAPABLE = frozenset("""
april august dom don jan june march max may miles sunday
an banks banner bill bond branch day do field fields hand head he key land
lang li page price root roth so street strong way will
dean frank grant hope joy mark rose
""".split())

# A run made only of month and weekday names is a date or a range, Sunday,
# March 7 or April-June, and stays. "April May" stays with it (review).
_CALENDAR = frozenset("""
january february march april may june july august september october november
december jan feb mar apr jun jul aug sep sept oct nov dec
monday tuesday wednesday thursday friday saturday sunday
""".split())

_WORD_RE = re.compile(r"[^\W_]+")

# What may stand between two words of one name. Spaces, one - or _, and a
# comma for the surname written first. An initial may also take a period.
_NAME_JOIN_RE = re.compile(r"\s+|[-_]|,\s*")
_INITIAL_JOIN_RE = re.compile(r"\.\s*")


def _name_runs(text: str) -> list:
    """Where the runs of two or more adjacent capitalized words stand in
    which every word is name-capable, a word of _NAME_CAPABLE or a capital
    letter alone. A run holding any other capitalized word is a control's
    name, View Bill or Next Page, and is not returned."""
    runs, run = [], []
    for m in _WORD_RE.finditer(text):
        word = m.group()
        capital = word.isalpha() and word[0].isupper()
        if capital and len(word) == 1:
            # A letter glued to & or starting a hyphened word is part of a
            # company or a product, the T of AT&T or PG&E and the E of
            # E-Bill, not an initial. J.B. Will and June_B_Will keep theirs
            # (review).
            before = text[m.start() - 1] if m.start() else " "
            after = text[m.end()] if m.end() < len(text) else ""
            capital = not ("&" in (before, after)
                           or (after == "-" and before not in "-_"))
        if run:
            gap = text[run[-1].end():m.start()]
            joined = _NAME_JOIN_RE.fullmatch(gap) or (
                len(run[-1].group()) == 1 and _INITIAL_JOIN_RE.fullmatch(gap))
            if not (capital and joined):
                runs.append(run)
                run = []
        if capital:
            run.append(m)
    runs.append(run)
    kept = []
    for r in runs:
        # An initial ends a name only with its period: Page A is a page.
        while r and len(r[-1].group()) == 1 and text[r[-1].end():r[-1].end() + 1] != ".":
            r = r[:-1]
        words = [m.group().lower() for m in r if len(m.group()) > 1]
        if (len(r) > 1 and words
                and all(len(m.group()) == 1 or m.group().lower() in _NAME_CAPABLE for m in r)
                and not (len(words) == len(r) and all(w in _CALENDAR for w in words))):
            kept.append((r[0].start(), r[-1].end()))
    return kept


def _shape(text: str, words: frozenset, collapse: bool, private: tuple,
           base: frozenset = KNOWN, alias: tuple = (), owner: tuple = (),
           mask_names: bool = False) -> str:
    # Keep a lone letter used as an element tag or step key unless it is
    # a private word. A letter inside a longer string can be an initial.
    stripped = text.strip()
    if len(stripped) == 1 and stripped.isalpha() and stripped.casefold() not in owner:
        return stripped if collapse else text
    text = _emails(text)
    text = _MONEY_RE.sub(AMOUNT, text)
    vocab = _vocabulary(words, private, base, alias)
    # A greeting's name, a GUID, an identifier joined by - _ or . and a
    # base64 token are shaped whole, whatever their words. Marked once by
    # position, so a page of a thousand dates costs one pass rather than
    # every token against every span.
    whole = bytearray(len(text))
    for a, b in (_greeted(text) + _hex_chains(text) + _id_chains(text, vocab)
                 + _base64_spans(text, vocab)):
        whole[a:b] = b"\x01" * (b - a)
    if mask_names:
        for a, b in _name_runs(text):
            whole[a:b] = b"\x01" * (b - a)
    # A combining mark can split a name across the shaper's tokens.
    # Compare whole words in NFC and keep the lengths of the original spans.
    if owner and not text.isascii():
        from .redact import _fold_name, _name_parts
        start = 0
        for word, part in _name_parts(text):
            end = start + len(part)
            if word and _fold_name(part) in owner:
                whole[start:end] = b"\x01" * len(part)
            start = end
    out = []
    before = ""        # the token before this one, as the page wrote it
    word_kept = False  # whether the last run of letters and digits was kept
    for m in _RUN.finditer(text):
        tok = m.group()
        if tok[0].isspace():
            out.append(" " if collapse else " " * len(tok))
        elif tok[0].isalnum():
            if tok.casefold() in owner or any(whole[m.start():m.end()]):
                out.append(_whole(tok))
                word_kept = False
                before = tok
                continue
            if (before in _APOSTROPHES and tok.lower() in _AFTER_APOSTROPHE
                    and m.start() >= 2 and text[m.start() - 2].isalpha()):
                shaped = tok
            elif (len(tok) == 1 and tok.isalpha() and before == "_" and word_kept
                  and not text[m.end():m.end() + 1].isalnum()):
                # The unit that ends a key of ours, wait_s or after_click_s,
                # after a word that was kept. After a name it is shaped like
                # the name, so Smith_J stays aaaaa_a.
                shaped = tok
            else:
                shaped = _token(tok, vocab, owner)
            out.append(shaped)
            word_kept = shaped == tok and not set(tok) <= {"9"}
        else:
            out.append(tok if tok in _MARKS else "?")
        before = tok
    joined = "".join(out)
    return joined.strip() if collapse else joined


@functools.lru_cache(maxsize=65536)
def _shape_cached(text: str, words: frozenset, collapse: bool, private: tuple,
                  base: frozenset = KNOWN, alias: tuple = (), owner: tuple = (),
                  mask_names: bool = False) -> str:
    return _shape(text, words, collapse, private, base, alias, owner, mask_names)


def shape(text, words: Iterable = (), *, collapse: bool = True) -> str:
    """One string, every word on the list as it was and every other as its
    shape. Spaces are run together unless collapse is False."""
    text = "" if text is None else str(text)
    if not text:
        return ""
    return _shape_cached(text, frozenset(words), collapse, _private(), KNOWN, _alias(), _owner())


def shape_label(text, words: Iterable = (), *, collapse: bool = True) -> str:
    """A string a page wrote that can name something, a document's title, a
    row, a control, an option, a heading. Only a word of KINDS and the app's
    own words stay, and every other is its shape, so "Citi Custom Cash
    statement October 9, 2025" leaves as "Citi aaaaaa aaaa statement
    October 9, 9999" although Custom and Cash are on the list."""
    text = "" if text is None else str(text)
    if not text:
        return ""
    return _shape_cached(text, frozenset(words), collapse, _private(), KINDS, _alias(), _owner())


def shape_recorded_label(text, words: Iterable = (), *, full_list: bool = False) -> str:
    """A label or a locator for the recording file, with a run of
    name-capable words written as its shape (_name_runs)."""
    text = "" if text is None else str(text)
    if not text:
        return ""
    base = KNOWN if full_list else KINDS
    return _shape_cached(text, frozenset(words), True, _private(), base, _alias(), _owner(),
                         mask_names=True)


def shape_name(name, words: Iterable = (), *, mask_names: bool = False) -> str:
    """A downloaded file's name. Its kind stays, in lowercase, when it is a
    kind on the list, and the rest is shaped letter for letter, so its
    length stays too. mask_names writes a run of name-capable words as its
    shape as well (_name_runs)."""
    name = "" if name is None else str(name)
    stem, dot, ext = name.rpartition(".")
    if dot and stem and ext.lower() in EXTENSIONS:
        tail = "." + ext.lower()
    else:
        stem, tail = name, ""
    if mask_names:
        body = _shape_cached(stem, frozenset(words), False, _private(), KNOWN, _alias(),
                             _owner(), mask_names=True) if stem else ""
    else:
        body = shape(stem, words, collapse=False)
    if len(body) + len(tail) > 255:
        body = body[:252 - len(tail)] + "..."
    return body + tail


def _segments(path: str, words) -> str:
    from urllib.parse import unquote
    return "/".join(shape(unquote(p), words, collapse=False) for p in path.split("/"))


def shape_query(url, words: Iterable = ()) -> str:
    """A URL's parameters, each name and each value shaped, so
    docType=STATEMENT stays and an id becomes its shape."""
    from urllib.parse import parse_qsl, urlsplit
    try:
        pairs = parse_qsl(urlsplit(str(url or "")).query, keep_blank_values=True)
    except ValueError:
        return ""
    return "&".join("%s=%s" % (shape(k, words)[:40], shape(v, words)[:40])
                    for k, v in pairs[:20])


_SCHEMES = frozenset(("http", "https", "blob", "data", "about", "file", "chrome",
                      "edge", "javascript"))


def shape_url(url, words: Iterable = (), *, query: bool = True) -> str:
    """An address, every part shaped. Never the user and password some
    addresses carry before the host, and the query only when asked."""
    from urllib.parse import urlsplit
    url = "" if url is None else str(url)
    words = frozenset(words)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return shape(url, words)
    out = ""
    if parts.scheme:
        scheme = parts.scheme.lower()
        out += (scheme if scheme in _SCHEMES else shape(scheme, words)) + ":"
    if parts.netloc:
        host = parts.hostname or ""
        out += "//" + ".".join(shape(label, words) for label in host.split("."))
        if port:
            out += ":" + "9" * len(str(port))
    out += _segments(parts.path, words)
    if query and parts.query:
        out += "?" + shape_query(url, words)
    if parts.fragment:
        out += "#" + _segments(parts.fragment, words)
    return out


# ---------------------------------------------------------------------------
# A whole file
# ---------------------------------------------------------------------------

_MAX_COUNT = 100000
# Deeper and longer than any file of ours. A recording's page shape nests
# two levels for every element between the body and the control, up to
# eighty-three elements, and a limit of fourteen cut every real page's
# shape short without a word.
_MAX_DEPTH = 200
_MAX_ITEMS = 1000
_MAX_TEXT = 500
# A string is cut to this before it is shaped, so a long one costs no more
# than a short one. Shaping can shorten a string (an address becomes
# <email>, spaces run together), so the cut is well past _MAX_TEXT and what
# is kept after shaping is the same.
_MAX_READ = 4 * _MAX_TEXT


# How shape_tree reads a string. FULL keeps every word on KNOWN, for a file
# built from fixed fields alone. LABEL keeps only KINDS, for a string a page
# wrote. MACHINERY keeps KNOWN again, beneath a key of MACHINERY.
# Headings and titles keep only their shape because even the words in
# KINDS can spell a person's name.
FULL, LABEL, _MACHINE, _HEADING = "full", "label", "machinery", "heading"
_HEADINGS = frozenset(("heading", "headings", "page_title", "title"))


def shape_tree(value, words: Iterable = (), depth: int = 0, *, full_list: bool = False,
               mask_owner_keys: bool = True):
    """Everything an app put in a file, rebuilt from what may leave.

    A string is shaped, a key too. A Fixed string stays as it is. A whole
    number is a count, between nought and a hundred thousand. Any other
    number is dropped, since an amount is one, and a yes or no stays. A
    structure deeper or longer than any of ours is cut, and anything else
    is shaped from its text. Nothing an app hands this can come out as it
    went in unless it is on the list.

    A string keeps only the words of KINDS, as shape_label does, since a
    row, a control or an option can name a card or an account in words that
    are all on the list. Headings and titles keep only their shape. Beneath
    a key of MACHINERY, an address or the fields of an answer, every word
    on the list stays. A failure file or recording uses full_list for its
    states and field names. A caller that cannot tell app field names from
    page keys can keep the usual shaping of keys without the owner mask."""
    return _tree(value, frozenset(words), depth, FULL if full_list else LABEL, mask_owner_keys)


def _key(k, words: frozenset, mode: str, mask_owner: bool) -> str:
    if isinstance(k, Fixed):
        return k
    k = str(k)
    whole_list = mode == FULL or (_OUR_KEY.fullmatch(k) if mode == LABEL else _FIELD_KEY.fullmatch(k))
    base = KNOWN if whole_list else KINDS
    owner = _owner() if mask_owner else ()
    return _shape_cached(k, words, True, _private(mask_owner), base, _alias(), owner)[:80]


def _tree(value, words: frozenset, depth: int, mode: str, mask_owner_keys: bool):
    if depth > _MAX_DEPTH:
        return "..."
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Fixed):
        # Still marked, so a file built from this and gone over again on
        # its way to the disk keeps it.
        return value
    if isinstance(value, int):
        return max(0, min(value, _MAX_COUNT))
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return max(0, min(int(value), _MAX_COUNT)) if value.is_integer() else None
    if isinstance(value, str):
        return _text(value, words, mode)
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:_MAX_ITEMS]:
            key = _key(k, words, mode, mask_owner_keys)
            while key in out:
                key += "+"
            inner = mode
            if mode == LABEL and isinstance(k, str) and k in MACHINERY:
                inner = _MACHINE
            elif mode == LABEL and isinstance(k, str) and k in _HEADINGS:
                inner = _HEADING
            elif mode == _MACHINE and isinstance(k, str) and k in VALUES:
                inner = LABEL
            out[key] = _tree(v, words, depth + 1, inner, mask_owner_keys)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [_tree(v, words, depth + 1, mode, mask_owner_keys) for v in list(items)[:_MAX_ITEMS]]
    import dataclasses
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _tree(dataclasses.asdict(value), words, depth + 1, mode, mask_owner_keys)
    return _text(str(value), words, mode)


def _text(text: str, words: frozenset, mode: str) -> str:
    """One string of a file, cut to _MAX_READ, shaped, and cut to _MAX_TEXT.
    A token the first cut would split is read to its end, so the front of an
    id, the be of be12x, is never shaped as a word of its own. A token that
    runs on past another _MAX_READ is written letter for letter instead
    (_whole), so the cost stays bounded and no word of it is kept."""
    if mode == _HEADING:
        text = _MONEY_RE.sub(AMOUNT, _emails(str(text)[:_MAX_READ]))
        parts = re.split(f"({EMAIL}|{AMOUNT})", " ".join(text.split()))
        shaped = "".join(p if p in (EMAIL, AMOUNT) else _whole(p) for p in parts)
        return "".join(c if c.isalnum() or c in _MARKS or c == " " else "?"
                       for c in shaped[:_MAX_TEXT])
    shape_it = shape_label if mode == LABEL else shape
    if len(text) > _MAX_READ:
        rest = re.match(r"\S*", text[_MAX_READ:_MAX_READ * 2 + 1]).group()
        if len(rest) <= _MAX_READ:
            text = text[:_MAX_READ] + rest
        else:
            head = text[:_MAX_READ]
            cut = re.search(r"\S+\Z", head)
            before = shape_it(head[:cut.start()], words) if cut else shape_it(head, words)
            tail = _whole(cut.group()) if cut else ""
            return ((before + " " if before and tail else before) + tail)[:_MAX_TEXT]
    return (shape_label(text, words) if mode == LABEL else shape(text, words))[:_MAX_TEXT]


def write_shaped(path, value, words: Iterable = (), *, full_list: bool = False,
                 mask_owner_keys: bool = True) -> None:
    """The one way a file a tester may post is written. Whatever the app
    gathered goes through shape_tree on the way to the disk."""
    from .storage import atomic_write_text
    shaped = shape_tree(value, words, full_list=full_list, mask_owner_keys=mask_owner_keys)
    atomic_write_text(path, json.dumps(shaped, indent=2))
    _note_what_was_read(path, value)


# The Diagnostics folders where the Diagnose just run found only a sign-in
# page or a security check. Every app's Diagnose writes what it found through
# write_shaped and then ends in failure.write_survey, so the finding is taken
# here and the exit is made there, in one place rather than in 81 apps.
_READ_NOTHING = set()

# What a Diagnose read of the provider's own list, as its finding says it.
# COUNT_KEYS hold a count of it. Most apps write "collected", four
# "documents_total" (an API's answer, or IBKR's months), U.S. Bank its own
# reader's "statements_read" and Discover Card its "statement_links". A count
# is a whole number, so an error written where one goes, a yes or a list is
# not one. LIST_KEYS hold the documents the run's own reader recognized,
# which the apps built from one template keep as a list rather than count.
#
# "rows_collected", "links_collected" and "collected_generic" are not read.
# They count the Diagnose's own reading of every row or link on the page, a
# loose scrape in most apps, which a sign-in page's own lists of links fill,
# so a report made signed out would read as one that read rows. The censuses
# core/tests/test_every_diagnose_counts_under_a_key_the_core_reads.py and
# test_every_count_the_core_reads_finds_nothing_on_a_sign_in_page.py hold
# every app to these.
COUNT_KEYS = ("collected", "documents_total", "statements_read", "statement_links")
LIST_KEYS = ("documents_recognized", "bills_recognized")


def _read_something(value: dict) -> bool:
    return (any(type(value.get(key)) is int and value.get(key) > 0 for key in COUNT_KEYS)
            or any(type(value.get(key)) is list and len(value.get(key)) > 0 for key in LIST_KEYS))


def _tab_not_read(value) -> bool:
    """Whether a Diagnose's finding says its tab was not read
    (tabs.TabReads), or, where it is made of one part a tab as Apple's and
    Uber's are, every part says so."""
    if not isinstance(value, dict):
        return False
    if value.get("tab_not_read") is True:
        return True
    parts = [part for part in value.values() if isinstance(part, dict)]
    return bool(parts) and all(part.get("tab_not_read") is True for part in parts)


def _note_what_was_read(path, value) -> None:
    if _tab_not_read(value):
        # The tab was not at an address the app reads, so Diagnose read
        # nothing of it, which is nothing useful either.
        _READ_NOTHING.add(str(Path(path).parent))
        return
    if not (isinstance(value, dict) and "signed_out" in value):
        return
    folder = str(Path(path).parent)
    _READ_NOTHING.discard(folder)
    # The app's own checks, the ones that stop a run for a sign-out or a
    # check, so a page it cannot make sense of while signed in is not this.
    # That report is the one a repair needs, and so is one that read rows
    # whatever a check said.
    if (value.get("signed_out") or value.get("challenge")) and not _read_something(value):
        _READ_NOTHING.add(folder)


def read_nothing_in(folder) -> bool:
    """Whether the Diagnose that just wrote to this folder read nothing
    useful. Asked once, for the run that is ending."""
    folder = str(Path(folder))
    found = folder in _READ_NOTHING
    _READ_NOTHING.discard(folder)
    return found


# ---------------------------------------------------------------------------
# Reading a shape back
# ---------------------------------------------------------------------------

def is_shape(token: str) -> bool:
    """Whether a run of letters or digits in a shaped string stands for
    something that was not on the list, a run of 9, or a run of a two
    letters long or more. A lone a is read as the word, since "Pay a
    bill" is far more common on a page than an initial standing alone."""
    return bool(token) and (set(token) == {"9"} or
                            (len(token) >= 2 and set(token) == {"a"}
                             and token.lower() not in KNOWN))
