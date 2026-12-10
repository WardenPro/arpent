"""Trim (finition) read from a car ad's title, see mcp_scraper/trims.py.

The reading has to be conservative: an invented trim puts a car in the wrong
price band, a missed one only leaves it at the reference level. So the negative
cases matter as much as the positive ones: a gearbox name ("S tronic"), a
stop-start badge ("S&S") or a model number ("320d") must never read as a trim.
"""
from __future__ import annotations

import pytest

from mcp_scraper.trims import extract_trim


@pytest.mark.parametrize("title, brand, trim", [
    ("Volkswagen Golf VII 2.0 TSI 230 GTI Performance", None, "gti"),
    ("Volkswagen Golf VII 2.0 TSI 230 GTI Performance", "VOLKSWAGEN", "gti"),
    ("Golf 2.0 TSI GTI", "Volkswagen", "gti"),
    ("VW Golf GTE", None, "gte"),
    ("VW Golf 1.5 eTSI R-Line", None, "r-line"),
    ("Golf 2.0 TDI R", "Volkswagen", "r"),
    ("VW Up Life", "Volkswagen", "life"),
    ("Peugeot 308 1.5 BlueHDi 130 GT Line", None, "gt line"),
    ("Peugeot 308 1.5 BlueHDi 130 GT-Line", "Peugeot", "gt line"),
    ("Peugeot 308 GT", "Peugeot", "gt"),
    ("Peugeot 2008 Road Trip", "Peugeot", "roadtrip"),
    ("Peugeot 308 Féline", "Peugeot", "feline"),
    ("Peugeot 208 Active 1.2 PureTech 82ch S&S", None, "active"),
    ("Renault Clio V 1.0 TCe 90 Intens", None, "intens"),
    ("Renault Clio R.S.", None, "rs"),
    ("Renault Clio IV RS Trophy", None, "rs"),
    ("Renault Clio V TCe 90 RS Line", "Renault", "rs line"),
    ("Audi A3 Sportback 2.0 TDI S line", None, "s line"),
    ("Audi A3 1.6 TDI S", "Audi", "s"),
    ("Citroën C4 Shine", "CITROËN", "shine"),
    ("Ford Fiesta ST-Line", None, "st-line"),
    ("Ford Fiesta ST", None, "st"),
    ("BMW 320d M Sport", "BMW", "m sport"),
    ("BMW M340i xDrive M Sport", "BMW", "m performance"),
    ("BMW M135i", "BMW", "m performance"),
    ("Mercedes Classe A 180 AMG Line", "Mercedes-Benz", "amg line"),
    ("Mercedes Classe A 200 Avant-Garde", None, "avantgarde"),
    ("Dacia Sandero Stepway", None, "stepway"),
    ("Toyota Yaris GR Sport", None, "gr sport"),
])
def test_a_trim_named_in_the_title_is_read(title, brand, trim):
    assert extract_trim(title, brand) == trim


@pytest.mark.parametrize("title, brand", [
    ("Peugeot 208 1.2 PureTech 82ch S&S", None),      # "S&S" is not an "s" trim
    ("Renault Clio IV 1.5 dCi 110 S&S", "Renault"),
    ("BMW Série 3 320d", None),                        # a model number, no trim
    ("BMW M3 Competition", "BMW"),                    # "M3" is not an M Performance "M135i"
    ("Audi A3 Sportback 1.6 TDI S tronic", None),     # "S tronic" is the gearbox
    ("Audi S3 Sportback", "Audi"),                    # "S3" is a model name, not "s"
    ("Golf 2.0 TDI R", "Audi"),                       # "r" is a Volkswagen version only
    ("Peugeot 208 Accessoires", "Peugeot"),           # whole words only
    ("Volkswagen Golf Lifestyle", "Volkswagen"),      # "style" inside a longer word
    ("Fiat 500 Lounge", None),                        # brand not in the table
    ("Fiat 500 Lounge", "Fiat"),
    ("", None),
    (None, "Peugeot"),
])
def test_what_is_not_a_trim_is_not_read(title, brand):
    assert extract_trim(title, brand) is None
