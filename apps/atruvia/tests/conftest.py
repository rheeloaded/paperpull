import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import atruvia_site


@pytest.fixture(autouse=True)
def configured_bank():
    atruvia_site.configure("https://www.rb-kirchweihtal.de")
    yield
    atruvia_site.configure("https://www.rb-kirchweihtal.de")
