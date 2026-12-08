"""A German order is named by what it holds, as an English one is (#207).

An amazon.de run asks for English, so the page around the items is English,
but a product's title stays in the seller's language. Every keyword the
rules held was English, so no German title matched one and every amazon.de
file was named Mixed Purchases, a single item as much as many.

A file's summary is always a label written in category_rules.json, never a
word of the title, so the rules file is the list of what a name may say.
German keywords point at the labels that were already there. Every title,
seller, number and amount here is invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import amazon_site as site
from paperpull_core import classification
from paperpull_core.classification import classify_items, load_rules
from paperpull_core.models import ONLINE, Item, Purchase
from paperpull_core.storage import build_pdf_filename

RULES = load_rules()
RULES_FILE = Path(__file__).resolve().parents[1] / "category_rules.json"


@pytest.fixture(autouse=True)
def back_to_dot_com():
    yield
    site.set_marketplace(None)


def labels():
    """Every summary a name can carry, from the rules file alone."""
    return (set(RULES["categories"]) | set(RULES["significant_items"])
            | set(RULES["combined"].values()) | {classification.MIXED})


# One invented German title for each kind of thing, and the label an
# English title of the same thing already gets.
SINGLE = [
    ("Invented Zahnbürste mittelhart, 4er Pack", "Personal Care"),
    ("Invented Duschgel Meeresbrise, 250 ml", "Personal Care"),
    ("Invented Waschmittel Pulver, 40 Waschladungen", "Laundry Supplies"),
    ("Invented Spülmaschinentabs, 60 Stück", "Cleaning Supplies"),
    ("Invented Toilettenpapier 3-lagig, 24 Rollen", "Paper Products"),
    ("Invented Bettwäsche 135x200 cm, Baumwolle", "Bedding"),
    ("Invented Hundefutter trocken, 12 kg", "Pet Supplies"),
    ("Invented Katzenstreu klumpend, 10 l", "Pet Supplies"),
    ("Invented Ein Sommer am Meer, Taschenbuch", "Books"),
    ("Invented Schokolade Zartbitter, 5 x 100 g", "Groceries"),
    ("Invented Kaffeebohnen Crema, 1 kg", "Groceries"),
    ("Invented Ladekabel USB-C auf USB-C, 2 m", "Phone Accessories"),
    ("Invented Handyhülle für Beispielphone 12, transparent", "Phone Accessories"),
    ("Invented Kabellose Tastatur, deutsches Layout", "Computer Accessories"),
    ("Invented Brettspiel für die ganze Familie", "Games"),
    ("Invented Kuscheltier Hase, 30 cm", "Toys"),
    ("Invented Windeln Größe 4, Monatsbox", "Baby Supplies"),
    ("Invented Yogamatte rutschfest, 6 mm", "Sporting Goods"),
    ("Invented Blumenerde für Zimmerpflanzen, 40 l", "Garden Supplies"),
    ("Invented Bratpfanne beschichtet, 28 cm", "Kitchen Supplies"),
    ("Invented Badetuch 70x140 cm, grau", "Bath Supplies"),
    ("Invented Laufschuhe Herren, Größe 44", "Shoes"),
    ("Invented Handschuhe Winter, Touchscreen", "Accessories"),
    ("Invented Kugelschreiber blau, 10 Stück", "Office Supplies"),
    ("Invented Vitamin D3 Tropfen, 50 ml", "Health Products"),
    ("Invented Amazon.de Geschenkgutschein in Grußkarte", "Gift Cards"),
    ("Invented Glühbirne E27 LED, warmweiß, 6er Pack", "Household Supplies"),
    ("Invented Aufbewahrungsbox mit Deckel, 3er Set", "Storage Supplies"),
    ("Invented Bilderrahmen 30x40, schwarz", "Home Decor"),
    ("Invented Scheibenwischer für Beispielauto, 2 Stück", "Automotive Supplies"),
]

SIGNIFICANT = [
    ("Invented Staubsauger beutellos, 700 W", "Vacuum Cleaner"),
    ("Invented Kaffeemaschine mit Thermoskanne", "Coffee Maker"),
    ("Invented Wasserkocher Edelstahl, 1,7 l", "Electric Kettle"),
    ("Invented Heißluftfritteuse 5,5 l, digital", "Air Fryer"),
    ("Invented Kopfhörer Bluetooth, Over-Ear", "Headphones"),
    ("Invented Fernseher 55 Zoll, 4K", "Television"),
    ("Invented Mikrowelle 20 l, weiß", "Microwave"),
    ("Invented Bürostuhl ergonomisch, Netzrücken", "Desk Chair"),
    ("Invented Elektrische Zahnbürste mit Reiseetui", "Electric Toothbrush"),
    ("Invented Akkuschrauber 18 V mit 2 Akkus", "Tool Set"),
]


@pytest.mark.parametrize("title,label", SINGLE, ids=[l for _, l in SINGLE])
def test_a_single_german_item_takes_its_category(title, label):
    c = classify_items([Item(name=title, line_total="€19,99")], RULES)
    assert c.summary == label


@pytest.mark.parametrize("title,label", SIGNIFICANT, ids=[l for _, l in SIGNIFICANT])
def test_a_single_german_appliance_takes_its_own_name(title, label):
    c = classify_items([Item(name=title, line_total="€89,99")], RULES)
    assert c.summary == label
    assert c.confidence == classification.HIGH


# A short German word inside a longer one names something else. Each of these
# would take the shorter word's label if that word were on the list bare.
@pytest.mark.parametrize("title,label", [
    ("Invented Druckerpapier A4, 500 Blatt", "Office Supplies"),
    ("Invented Matratzenschoner 90x200, wasserdicht", "Bedding"),
    ("Invented Fahrradhelm Erwachsene, Größe M", "Sporting Goods"),
    ("Invented Handschuhe Leder, gefüttert", "Accessories"),
    ("Invented Taschenlampe LED, wiederaufladbar", "Household Supplies"),
    ("Invented Hundespielzeug Seil, 3er Set", "Pet Supplies"),
    ("Invented Kaffeebecher Keramik, 350 ml", "Kitchen Supplies"),
    ("Invented Spiegelreflexkamera Gehäuse, 24 MP", "Electronics"),
    ("Invented Ordnungshilfe zum Beschreiben, 10 Stück", classification.MIXED),
])
def test_a_compound_takes_its_own_label_not_its_parts(title, label):
    c = classify_items([Item(name=title, line_total="€12,99")], RULES)
    assert c.summary == label


def test_a_german_order_of_one_kind_takes_that_kind():
    items = [Item(name="Invented Duschgel Sport, 250 ml", line_total="€3,49"),
             Item(name="Invented Zahnpasta Kräuter, 75 ml", line_total="€1,99"),
             Item(name="Invented Deo Roller, 50 ml", line_total="€2,49")]
    assert classify_items(items, RULES).summary == "Personal Care"


def test_a_german_order_of_unrelated_things_is_weighed_as_its_english_twin():
    german = [Item(name="Invented Hundefutter nass, 6 x 400 g", line_total="€12,00"),
              Item(name="Invented Kugelschreiber schwarz, 5 Stück", line_total="€4,00"),
              Item(name="Invented Bratpfanne 24 cm", line_total="€11,00"),
              Item(name="Invented Yogamatte, lila", line_total="€13,00")]
    english = [Item(name="Invented Wet Dog Food, 6 x 14 oz", line_total="$12.00"),
               Item(name="Invented Ballpoint Pen, Black, 5 Pack", line_total="$4.00"),
               Item(name="Invented Nonstick Skillet 10 inch", line_total="$11.00"),
               Item(name="Invented Yoga Mat, Purple", line_total="$13.00")]
    de, en = classify_items(german, RULES), classify_items(english, RULES)
    assert (de.summary, de.confidence) == (en.summary, en.confidence)


def test_a_german_order_mostly_of_unknown_things_is_still_mixed():
    items = [Item(name="Invented Ersatzteil Typ 7, Beispielgerät", line_total="€30,00"),
             Item(name="Invented Adapterplatte M5, 2 Stück", line_total="€25,00"),
             Item(name="Invented Duschgel Sport, 250 ml", line_total="€3,49")]
    assert classify_items(items, RULES).summary == classification.MIXED


# A printable summary as amazon.de draws it, every value invented.
GERMAN_SUMMARY = """Bestellübersicht
Bestellung aufgegeben 14. März 2025  Bestellnummer 306-1234567-7654321
Drucken
Zahlungsart
Bestellübersicht
Zwischensumme:
20,16 €
Verpackung & Versand:
0,00 €
Summe:
23,99 €
Gesamtsumme:
23,99 €
Zugestellt: 18. März
Invented Elektrische Zahnbürste mit Reiseetui, weiß
Verkauf durch: Beispiel Handel GmbH
Widerruf, Rückgabe oder Ersatz: Berechtigt bis zum 17. April 2025
23,99€
Zurück zum Seitenanfang
"""


class _Body:
    def __init__(self, text):
        self.text = text

    def inner_text(self, timeout=None):
        return self.text


class _Page:
    url = "https://www.amazon.de/gp/css/summary/print.html?orderID=306-1234567-7654321"

    def __init__(self, text):
        self.body = _Body(text)

    def locator(self, _sel):
        return self.body


def test_a_german_summary_of_one_item_is_named_by_that_item():
    site.set_marketplace("amazon.de")
    p = site.extract_details(_Page(GERMAN_SUMMARY),
                             Purchase(purchase_type=ONLINE, order_number="306-1234567-7654321"))
    assert len(p.items) == 1
    p.summary = classify_items(p.items, RULES).summary
    name = str(build_pdf_filename(p.purchase_date, p.summary, record=p))
    assert "Mixed" not in name
    assert "Electric Toothbrush" in name


def test_a_name_holds_only_a_label_never_a_word_of_the_title():
    # A personalized product can carry a name and a street in its title.
    title = "Invented Kaffeetasse mit Namen Zorvex Quillan, Beispielweg 17"
    c = classify_items([Item(name=title, line_total="€14,99")], RULES)
    assert c.summary in labels()
    name = str(build_pdf_filename("2025-03-14", c.summary))
    for word in ("Zorvex", "Quillan", "Beispielweg", "17 "):
        assert word not in name


# English titles a German keyword must not take, words that hold a German
# keyword inside them by chance.
ENGLISH_TITLES = [
    ("Invented Tassel Earrings, Gold Tone", "Accessories"),
    ("Invented Shaken Not Stirred Cocktail Glass", None),
    ("Invented Kindergarten Readiness Workbook", "Books"),
    ("Invented Fortune Teller Paper Toy Kit", "Toys"),
    ("Invented Regal Velvet Throw Pillow", "Home Decor"),
    ("Invented Transport Truck Toy for Kids", "Toys"),
    ("Invented Kinder Joy Chocolate Eggs, 3 Pack", "Groceries"),
    ("Invented Garden Hose 50 ft", "Garden Supplies"),
    ("Invented Mantel Clock, Wood", "Home Goods"),
]


@pytest.mark.parametrize("title,label", ENGLISH_TITLES, ids=[t for t, _ in ENGLISH_TITLES])
def test_an_english_title_is_not_taken_by_a_german_word(title, label):
    assert classification.match_category(title, RULES) == label


def test_the_german_words_add_no_label():
    """German keywords point at labels that were there. A label is what a
    file name says, so none is added for them."""
    raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    for section in ("categories", "significant_items"):
        for label in raw[section]:
            assert label.isascii(), label
