"""What a saved statement's own text must name, on an account that writes its
days day first (#284). No browser. The PDF's text is passed in directly, and
every value is invented.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import identity

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_site as site


def german(duration):
    return site.period_of({"duration": duration})


def check(mine, rivals, text):
    return identity.distinguish(None, mine.identity(), [r.identity() for r in rivals],
                                text=text).outcome


OCT_DE = ("PayPal Kontoauszug Zeitraum 01.10.2026 bis 31.10.2026 Anfangssaldo zum 30.09.2026 "
          "Zahlung erhalten 03.10.2026 Endsaldo zum 31.10.2026 " + "x" * 40)
NOV_DE = OCT_DE.replace("01.10.2026", "01.11.2026").replace("31.10.2026", "30.11.2026")
OCT_US = ("PayPal Account statement Statement period 10/01/2026 to 10/31/2026 Beginning "
          "balance as of 09/30/2026 Ending balance as of 10/31/2026 " + "x" * 40)
NOV_US = OCT_US.replace("10/01/2026", "11/01/2026").replace("10/31/2026", "11/30/2026")


def test_the_october_pdf_is_kept_and_a_wrong_months_is_refused_in_german():
    oct_, jan = german("01.10.26 - 31.10.26"), german("10.01.26 - 31.01.26")
    nov = german("01.11.26 - 30.11.26")
    for rivals in ([jan], [nov], [jan, nov]):
        assert check(oct_, rivals, OCT_DE) == identity.VERIFIED, rivals
    assert check(oct_, [nov], NOV_DE) == identity.REFUSED
    assert check(oct_, [jan, nov], NOV_DE) == identity.REFUSED


def test_a_german_day_is_never_proof_of_a_report_by_its_order_being_guessed():
    """01.10.2026 is the 1st of October on a day first account. January 10 is
    10.01.2026, and a text that names only 01.10.2026 is not January's."""
    oct_, jan = german("01.10.26 - 31.10.26"), german("10.01.26 - 31.01.26")
    only_first = "PayPal Kontoauszug Zeitraum 01.10.2026 " + "x" * 60
    assert check(jan, [oct_], only_first) != identity.VERIFIED
    assert "01.10.2026" not in jan.identity().strong()["start"]
    assert "01.10.2026" in oct_.identity().strong()["start"]


def test_the_october_pdf_is_kept_and_a_wrong_months_is_refused_in_us_spelling():
    oct_ = site.period_of({"duration": "10/01/26 - 10/31/26"})
    jan = site.period_of({"duration": "01/10/26 - 01/31/26"})
    nov = site.period_of({"duration": "11/01/26 - 11/30/26"})
    assert not oct_.dayfirst
    for rivals in ([jan], [nov], [jan, nov]):
        assert check(oct_, rivals, OCT_US) == identity.VERIFIED, rivals
    assert check(oct_, [nov], NOV_US) == identity.REFUSED
    assert type(oct_.identity()) is identity.Identity           # the US identity is core's own


def test_a_us_spelled_pdf_is_not_taken_for_a_day_first_account_by_its_order():
    oct_ = german("01.10.26 - 31.10.26")
    assert not any("/" in v and v[:4].isdigit() is False for v in oct_.identity().strong()["start"])
