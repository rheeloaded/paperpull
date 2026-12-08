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


# The labels of the rules file before German words were added (fab051a9).
# A label is what a file name says, so none may be added, renamed or taken
# away for them.
CATEGORIES_BEFORE = {
    "Accessories", "Automotive Supplies", "Baby Supplies", "Bath Supplies",
    "Beauty Products", "Bedding", "Books", "Children's Clothing", "Cleaning Supplies",
    "Clothing", "Computer Accessories", "Electronics", "Games", "Garden Supplies",
    "Gift Cards", "Groceries", "Health Products", "Home Decor", "Home Goods",
    "Household Supplies", "Kitchen Appliances", "Kitchen Supplies", "Laundry Supplies",
    "Men's Clothing", "Office Supplies", "Paper Products", "Party Supplies",
    "Personal Care", "Pet Supplies", "Pharmacy Purchase", "Phone Accessories",
    "School Supplies", "Seasonal Decorations", "Shoes", "Sporting Goods",
    "Storage Supplies", "Toys", "Women's Clothing"}
SIGNIFICANT_BEFORE = {
    "Air Fryer", "Air Purifier", "Baby Monitor", "Basketball Hoop", "Bicycle", "Blender",
    "Bookshelf", "Car Seat", "Carpet Cleaner", "Christmas Tree", "Coffee Maker", "Crib",
    "Curling Iron", "Dehumidifier", "Desk", "Desk Chair", "Dresser", "Electric Kettle",
    "Electric Toothbrush", "Exercise Bike", "Fan", "Food Processor", "Game Console",
    "Generator", "Grill", "Hair Dryer", "Headphones", "Humidifier", "Ice Maker",
    "Instant Pot", "Kayak", "Kiddie Pool", "Lawn Mower", "Luggage", "Mattress",
    "Microwave", "Mini Fridge", "Monitor", "Patio Furniture", "Pressure Washer", "Printer",
    "Rice Cooker", "Security Camera", "Sewing Machine", "Slow Cooker", "Smart Watch",
    "Snow Blower", "Space Heater", "Speaker", "Stand Mixer", "Steam Mop",
    "Storage Shelves", "Stroller", "Swing Set", "Tablet", "Television", "Toaster Oven",
    "Tool Set", "Trampoline", "Treadmill", "Vacuum Cleaner", "Waffle Maker",
    "Washing Machine"}
COMBINED_BEFORE = {
    "Baby and Kids Items", "Bedding and Bath", "Children's Clothing and Shoes",
    "Cleaning and Laundry Supplies", "Clothing and Accessories", "Clothing and Shoes",
    "Electronics", "Groceries and Baby Supplies", "Groceries and Household",
    "Groceries and Personal Care", "Home Goods and Decor", "Household Supplies",
    "Kitchen Supplies", "Personal Care and Beauty", "Personal Care and Health",
    "School and Office Supplies", "Seasonal and Party Supplies", "Toys and Books",
    "Toys and Games"}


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
    ("Invented Heißluftfritteuse mit Sichtfenster, 5,5 l", "Air Fryer"),
    ("Invented Kopfhörer Bluetooth, Over-Ear", "Headphones"),
    ("Invented Fernseher mit 139 cm Bilddiagonale, 4K", "Television"),
    ("Invented Mikrowelle mit Grill, 20 l, weiß", "Microwave"),
    ("Invented Bürostuhl ergonomisch, Netzrücken", "Desk Chair"),
    ("Invented Elektrische Zahnbürste mit Reiseetui", "Electric Toothbrush"),
    ("Invented Akkuschrauber mit 2 Akkus, 18 V", "Tool Set"),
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
    p = Purchase(purchase_type=ONLINE, order_number="306-7654321-1234567",
                 purchase_date="2025-03-14", items=[Item(name=title, line_total="€14,99")])
    p.summary = c.summary
    name = str(build_pdf_filename(p.purchase_date, p.summary, record=p))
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
    file name says, so none is added, renamed or taken away for them."""
    raw = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    assert set(raw["categories"]) == CATEGORIES_BEFORE
    assert set(raw["significant_items"]) == SIGNIFICANT_BEFORE
    assert set(raw["combined"].values()) == COMBINED_BEFORE


# Titles as amazon.de sellers write them, every brand, name and number
# invented. Each was named wrong by a first draft of the German words: an
# audience or gift word ("für Jungen und Mädchen", "Geburtstagsgeschenk")
# taking the label from the product, a device word taking its own accessory
# ("Staubsaugerbeutel", "Entkalker für Kaffeemaschine"), or a short word
# inside a longer one. A wrong name given with high confidence is never
# offered in Review names, so a title the words cannot place must stay Mixed
# Purchases rather than take a wrong label.
GERMAN_TITLES = [
    ("Invented Feuerwehr Bausteine Set, Geschenk für Jungen und Mädchen ab 6", "Toys"),
    ("Invented Das Mädchen mit dem Perlenohrring, Roman", classification.MIXED),
    ("Invented Trinklernbecher für Kleinkinder, auslaufsicher", "Kitchen Supplies"),
    ("Invented Lustige Tasse mit Spruch, Geburtstagsgeschenk für Kollegin", classification.MIXED),
    ("Invented Halskette mit Gravur, Geschenk zum Geburtstag", "Accessories"),
    ("Invented Socken Herren lustig, Weihnachtsgeschenk für Männer", "Clothing"),
    ("Invented Kuscheltier Einhorn, Geschenk für Mädchen", "Toys"),
    ("Invented Brettspiel ab 8 Jahren, Geschenkidee für Jungen", "Games"),
    ("Invented Malbuch für Kleinkinder ab 2 Jahren", "Books"),
    ("Invented Thermobecher Edelstahl, Geburtstagsgeschenk für Männer", classification.MIXED),
    ("Invented Duschgel Geschenkset für Frauen, Weihnachtsgeschenk", "Personal Care"),
    ("Invented Bluetooth Kopfhörer für Kinder, Geschenk zu Ostern", "Headphones"),
    ("Invented Laufschuhe Damen, Geschenk zum Muttertag", "Shoes"),
    ("Invented Adventskalender 2026 mit Schokolade", "Seasonal Decorations"),
    ("Invented Geburtstagskerzen Zahlen, gold", "Party Supplies"),
    ("Invented Weihnachtsbaum Kugeln rot, 24 Stück", "Seasonal Decorations"),
    ("Invented Amazon.de Gutschein in Geschenkbox", "Gift Cards"),
    ("Invented Gutschein Karte Geschenk", classification.MIXED),
    ("Invented Staubsaugerbeutel passend für Beispielsauger, 10 Stück", "Household Supplies"),
    ("Invented Entkalker für Kaffeemaschine und Kaffeevollautomat, 500 ml", "Cleaning Supplies"),
    ("Invented Wasserkocher Entkalker Tabs", "Cleaning Supplies"),
    ("Invented Schreibtischlampe LED dimmbar", "Home Goods"),
    ("Invented Schreibtischunterlage Leder 80x40", "Office Supplies"),
    ("Invented Fernseher Wandhalterung für 32-65 Zoll", "Electronics"),
    ("Invented Kinderbettwäsche 100x135 Baumwolle", "Bedding"),
    ("Invented Kinderbett Matratze 70x140", classification.MIXED),
    ("Invented Waschmaschinenreiniger Tabs, 12 Stück", "Cleaning Supplies"),
    ("Invented Mikrowellen Abdeckhaube", "Kitchen Supplies"),
    ("Invented Kofferraumwanne passend für Beispielauto", "Automotive Supplies"),
    ("Invented Kofferraum Organizer faltbar", "Automotive Supplies"),
    ("Invented Fahrradhelm für E-Bike, Erwachsene", "Sporting Goods"),
    ("Invented E-Bike Akku Ladegerät 42V", "Sporting Goods"),
    ("Invented Aufsteckbürsten für elektrische Zahnbürste, 8 Stück", "Personal Care"),
    ("Invented Toner für Laserdrucker, schwarz", "Office Supplies"),
    ("Invented Ersatzpolster für Kopfhörer", classification.MIXED),
    ("Invented Espresso Kapseln, 100 Stück", "Groceries"),
    ("Invented Kaffee Kapseln kompatibel mit Beispielmaschine", "Groceries"),
    ("Invented Blutzuckermessgerät Set mit Teststreifen", "Health Products"),
    ("Invented Auto Sonnenschutz Frontscheibe faltbar", "Automotive Supplies"),
    ("Invented Gesichtsreiniger Schaum, 150 ml", "Personal Care"),
    ("Invented Getränkehalter für Auto", "Automotive Supplies"),
    ("Invented Gewürzregal Bambus mit 12 Gläsern", "Kitchen Supplies"),
    ("Invented Suppenteller tief, 6er Set", "Kitchen Supplies"),
    ("Invented Kleiderständer Metall rollbar", "Home Goods"),
    ("Invented Laptop Netzteil 65W USB-C", "Computer Accessories"),
    ("Invented Puppenkleidung Set für 43 cm Puppen", "Toys"),
    ("Invented Entkalker Bad und Küche, Badezimmer Reiniger", "Cleaning Supplies"),
    ("Invented Frostschutzvlies für Pflanzen", "Garden Supplies"),
    ("Invented Halsband Damen Choker Samt", classification.MIXED),
    ("Invented Kerzenhalter Messing", "Home Decor"),
    ("Invented Batterieladegerät für AA AAA", "Household Supplies"),
    ("Invented Rückspiegel Auto Weitwinkel", "Automotive Supplies"),
    ("Invented Werkzeuggürtel Leder", classification.MIXED),
]


@pytest.mark.parametrize("title,label", GERMAN_TITLES, ids=[t for t, _ in GERMAN_TITLES])
def test_a_german_title_as_sellers_write_it_is_not_misnamed(title, label):
    c = classify_items([Item(name=title, line_total="€19,99")], RULES)
    assert c.summary == label


# English titles and the name each had before any German word was added
# (fab051a9), except three that were Mixed Purchases and now take the
# right label from a word German shares with English (deo, beamer, puppet).
ENGLISH_BEFORE = [
    ("Fire TV Stick 4K streaming device, HDMI", "Electronics"),
    ("Roku Streaming Stick 4K HDMI", "Electronics"),
    ("3-Tier Rolling Utility Cart Trolley with Wheels", "Household Supplies"),
    ("Kitchen Trolley on Wheels", classification.MIXED),
    ("Bikini Trimmer for Women", classification.MIXED),
    ("Women's Bikini Swimsuit Set", "Clothing"),
    ("Western Boots Women", classification.MIXED),
    ("Lineal Measuring Tape", "Household Supplies"),
    ("Pretzel Crisps Original", "Groceries"),
    ("Batteries AA 24 pack", "Household Supplies"),
    ("Girls Princess Dress", "Children's Clothing"),
    ("Boys Toy Truck Set", "Children's Clothing"),
    ("Christmas Mug Coffee Gift", "Seasonal Decorations"),
    ("Birthday Candles", "Party Supplies"),
    ("Kommode Handles", classification.MIXED),
    ("Zeltner Notebook", "School Supplies"),
    ("Korb basket woven", "Home Goods"),
    ("Essig Vinegar Imported", "Groceries"),
    ("Jungle Gym Kids", classification.MIXED),
    ("Koffer bag", classification.MIXED),
    ("Paste Wax Car", classification.MIXED),
    ("Seifert Bundle", classification.MIXED),
    ("Deo Spray Men 150ml", "Personal Care"),
    ("Projector Beamer 1080p", "Electronics"),
    ("Sock Puppet Kit", "Toys"),
]


@pytest.mark.parametrize("title,label", ENGLISH_BEFORE, ids=[t for t, _ in ENGLISH_BEFORE])
def test_an_english_title_keeps_the_name_it_had(title, label):
    c = classify_items([Item(name=title, line_total="$19.99")], RULES)
    assert c.summary == label
