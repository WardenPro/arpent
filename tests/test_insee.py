"""Code INSEE d'une annonce depuis son code postal et sa ville (arpent/insee.py).

Une base DVF minuscule, écrite ici, avec les cas qui piègent : les
arrondissements de Paris, Lyon et Marseille, deux communes qui partagent un
code postal, des homonymes dans deux départements, un homonyme dans le même
département, une commune nouvelle. Rien ne sort sur le réseau.
"""
from __future__ import annotations

import json
import sqlite3

import duckdb
import pytest

from arpent import bootstrap, insee, opendata, search_index, store
from arpent.schemas import Listing, Location, Money, SearchResult

# (code_postal, code_commune, nom_commune, lat, lng) — une vente par ligne.
SALES = [
    ("54000", "54395", "Nancy", 48.69, 6.18),
    ("54000", "54395", "Nancy", 48.70, 6.19),
    ("75015", "75115", "Paris 15e Arrondissement", 48.84, 2.29),
    ("75016", "75116", "Paris 16e Arrondissement", 48.86, 2.27),
    ("75116", "75116", "Paris 16e Arrondissement", 48.87, 2.28),
    ("69003", "69383", "Lyon 3e Arrondissement", 45.76, 4.85),
    ("13008", "13208", "Marseille 8e Arrondissement", 43.24, 5.38),
    ("42000", "42218", "Saint-Étienne", 45.44, 4.39),
    # Deux communes, un code postal : le nom tranche.
    ("74890", "74119", "Fessy", 46.27, 6.41),
    ("74890", "74155", "Lully", 46.29, 6.44),
    # Homonymes dans deux départements : le code postal tranche.
    ("63110", "63032", "Beaumont", 45.75, 3.08),
    ("86490", "86019", "Beaumont", 46.73, 0.43),
    # Homonymes dans le même département, sous deux codes postaux.
    ("01100", "01001", "Le Bourg", 46.10, 5.20),
    ("01200", "01002", "Le Bourg", 46.20, 5.90),
    # Commune nouvelle : Annecy a absorbé Annecy-le-Vieux (74940).
    ("74000", "74010", "Annecy", 45.90, 6.12),
    ("74940", "74010", "Annecy", 45.92, 6.15),
    # Une commune vendue sous un seul de ses deux codes postaux.
    ("74300", "74081", "Cluses", 46.06, 6.58),
]


def _dvf(path, sales=SALES, *, with_postcode=True):
    con = duckdb.connect(str(path))
    if with_postcode:
        con.execute("""CREATE TABLE dvf (code_postal VARCHAR, code_commune VARCHAR,
                       nom_commune VARCHAR, latitude DOUBLE, longitude DOUBLE)""")
        con.executemany("INSERT INTO dvf VALUES (?, ?, ?, ?, ?)", sales)
    else:
        con.execute("""CREATE TABLE dvf (code_commune VARCHAR, nom_commune VARCHAR,
                       latitude DOUBLE, longitude DOUBLE)""")
        con.executemany("INSERT INTO dvf VALUES (?, ?, ?, ?)", [s[1:] for s in sales])
    # Every DVF file dates its sales; the dates do not matter here.
    con.execute("ALTER TABLE dvf ADD COLUMN date_mutation DATE")
    con.close()
    return path


@pytest.fixture
def dvf(tmp_path, monkeypatch):
    path = _dvf(tmp_path / "dvf.duckdb")
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(path))
    monkeypatch.setattr(insee, "_cached", (None, None))
    return path


@pytest.fixture
def idx(dvf):
    return insee.build_index(str(dvf))


# ------------------------------------------------------------------ résolution

@pytest.mark.parametrize("zipcode,city,code", [
    ("54000", "Nancy", "54395"),
    ("54000", "NANCY", "54395"),
    # Paris, Lyon, Marseille : l'arrondissement de DVF, comme les mailles de ventes.
    ("75015", "Paris", "75115"),
    ("75016", "Paris", "75116"),
    ("75116", "Paris", "75116"),
    ("75015", "Paris 15e Arrondissement", "75115"),
    ("69003", "Lyon", "69383"),
    ("13008", "Marseille", "13208"),
    # Accents, tirets, « St ».
    ("42000", "Saint-Etienne", "42218"),
    ("42000", "St Étienne", "42218"),
    ("42000", "saint etienne", "42218"),
    # Deux communes d'un même code postal.
    ("74890", "Fessy", "74119"),
    ("74890", "Lully", "74155"),
    # Homonymes : le code postal tranche.
    ("63110", "Beaumont", "63032"),
    ("86490", "Beaumont", "86019"),
    ("01100", "Le Bourg", "01001"),
    ("01200", "Le Bourg", "01002"),
    # Vendue sous un autre de ses codes postaux : le nom, seul dans le département.
    ("74960", "Cluses", "74081"),
    ("75015 ", " Paris ", "75115"),
    # La ville de leboncoin porte le code postal, et souvent le quartier.
    ("74890", "Fessy 74890", "74119"),
    ("74890", "Lully 74890 Le Bourg", "74155"),
    ("75015", "Paris 75015 Necker", "75115"),
    ("13008", "Marseille 13008 Saint-Giniez", "13208"),
    ("42000", "Saint-Étienne 42000 Centre-ville - Jacquard", "42218"),
])
def test_postcode_and_town(idx, zipcode, city, code):
    assert idx.resolve(zipcode, city) == code


@pytest.mark.parametrize("zipcode,city", [
    ("75020", "Paris"),            # arrondissement absent de DVF : pas un autre au hasard
    ("01300", "Le Bourg"),         # deux « Le Bourg » dans l'Ain, aucun à ce code postal
    ("57000", "Metz"),             # la Moselle n'est pas dans DVF
    (None, "Beaumont"),            # un nom sans code postal ne suffit pas
    (None, "Nancy"),
    ("54000", "Tombouctou"),       # nom inconnu, sans position
    ("74890", None),               # code postal partagé, sans nom ni position
    (None, None),
    ("", ""),
])
def test_ambiguous_or_unknown_stays_null(idx, zipcode, city):
    assert idx.resolve(zipcode, city) is None


def test_a_commune_nouvelle_is_found_by_its_point(idx):
    # leboncoin écrit encore « Annecy-le-Vieux » ; DVF vend sous Annecy (74010).
    assert idx.resolve("74940", "Annecy-le-Vieux", 45.921, 6.151) == "74010"
    # Sans position, le nom ne suffit pas.
    assert idx.resolve("74940", "Annecy-le-Vieux") is None
    # Une position loin des ventes de la commune non plus.
    assert idx.resolve("74940", "Annecy-le-Vieux", 44.0, 3.0) is None


def test_the_point_picks_only_the_one_commune_it_sits_in(idx, monkeypatch):
    # Fessy et Lully partagent 74890, et le nom de l'annonce n'est ni l'un ni l'autre.
    assert idx.resolve("74890", "Hameau inconnu", 46.27, 6.41) == "74119"
    assert idx.resolve("74890", "Hameau inconnu", 46.0, 6.0) is None
    # Des boîtes assez larges pour se recouvrir : le point est dans les deux, ambigu.
    monkeypatch.setattr(insee, "POINT_MARGIN_DEG", 0.05)
    assert idx.resolve("74890", "Hameau inconnu", 46.28, 6.425) is None


def test_a_dvf_without_postcodes_still_resolves_by_name_and_department(tmp_path):
    idx = insee.build_index(str(_dvf(tmp_path / "old.duckdb", with_postcode=False)))
    assert idx.resolve("54000", "Nancy") == "54395"
    assert idx.resolve("63110", "Beaumont") == "63032"
    # Paris : vingt arrondissements du même nom dans le 75, rien ne tranche.
    assert idx.resolve("75015", "Paris") is None


@pytest.mark.parametrize("name,norm", [
    ("Saint-Étienne", "saint etienne"), ("Ste Foy", "sainte foy"),
    ("Paris 1er Arrondissement", "paris"), ("Marseille 8eme arrondissement", "marseille"),
    ("L'Haÿ-les-Roses", "l hay les roses"), ("Annecy Cedex 9", "annecy"), (None, ""),
    ("Thonon-les-Bains 74200 Ouest", "thonon les bains"), ("Bonneville 74130", "bonneville"),
    ("Roanne 42300 Centre-ville - Varenne", "roanne"),
])
def test_normalize_name(name, norm):
    assert insee.normalize_name(name) == norm


def test_department_of():
    assert [insee.department_of(c) for c in ("54395", "2A004", "97411")] == ["54", "2A", "974"]


# ------------------------------------------------------------------ cache

def test_the_index_is_built_once_and_rebuilt_when_dvf_changes(dvf, monkeypatch):
    calls = []
    real = insee.build_index
    monkeypatch.setattr(insee, "build_index", lambda p: calls.append(p) or real(p))
    first = insee.index()
    assert insee.index() is first and len(calls) == 1
    # The way a rebuild arrives: `arpent-init` swaps a new file in. The process
    # keeps the one it read open, which rules out writing into it.
    work = dvf.with_name(dvf.name + ".next")
    bootstrap._copy(dvf, work)
    con = duckdb.connect(str(work))
    con.execute("INSERT INTO dvf VALUES ('88000', '88160', 'Épinal', 48.17, 6.45, NULL)")
    con.close()
    bootstrap._swap(work, dvf)
    assert insee.index().resolve("88000", "Epinal") == "88160"
    assert len(calls) == 2


def test_no_dvf_means_no_resolver(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(insee, "_cached", (None, None))
    assert insee.resolver() is None


def test_an_unreadable_dvf_means_no_resolver(tmp_path, monkeypatch):
    bad = tmp_path / "bad.duckdb"
    bad.write_text("pas une base")
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(bad))
    monkeypatch.setattr(insee, "_cached", (None, None))
    assert insee.resolver() is None


# ------------------------------------------------------------------ à l'indexation

def _ad(lid, city, zipcode, lat=None, lng=None, kind="ventes_immobilieres"):
    return Listing(
        site="leboncoin", id=lid, title="Appartement 60 m²",
        url=f"https://www.leboncoin.fr/ad/{kind}/{lid}", price=Money(amount=150_000),
        location=Location(city=city, zipcode=zipcode, lat=lat, lng=lng),
        attributes={"Type de bien": "Appartement", "Surface": "60 m²"},
    )


def _codes(db):
    conn = sqlite3.connect(db)
    try:
        return dict(conn.execute("SELECT id, insee_code FROM listings").fetchall())
    finally:
        conn.close()


def test_the_indexer_writes_the_insee_code(dvf, tmp_path):
    db = tmp_path / "listings.db"
    ads = [_ad("a", "Nancy", "54000"), _ad("b", "Paris", "75015"),
           _ad("c", "Annecy-le-Vieux", "74940", 45.921, 6.151),
           _ad("d", "Metz", "57000"), _ad("e", None, None)]
    store.upsert_listings(search_index.rows(SearchResult(site="leboncoin", query={},
                                                         listings=ads)), path=db)
    assert _codes(db) == {"a": "54395", "b": "75115", "c": "74010", "d": None, "e": None}


def test_a_code_the_caller_knows_wins_and_a_known_code_is_never_erased(dvf, tmp_path):
    db = tmp_path / "listings.db"
    ad = _ad("a", "Nancy", "54000")
    store.upsert_listings([(ad, {"kind": "for_sale", "insee_code": "99999"})], path=db)
    assert _codes(db) == {"a": "99999"}
    # Une relecture sans ville ne sait plus rien résoudre : le code reste.
    bare = _ad("a", None, None)
    store.upsert_listings([(bare, {"kind": "for_sale"})], path=db)
    assert _codes(db) == {"a": "99999"}


def test_without_dvf_the_ads_are_stored_without_a_code(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(insee, "_cached", (None, None))
    db = tmp_path / "listings.db"
    out = store.upsert_listings([(_ad("a", "Nancy", "54000"), {"kind": "for_sale"})], path=db)
    assert out["inserted"] == 1 and _codes(db) == {"a": None}


def test_a_resolver_that_breaks_never_loses_the_ads(dvf, tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("DVF en travaux")

    monkeypatch.setattr(insee, "resolver", boom)
    db = tmp_path / "listings.db"
    out = store.upsert_listings([(_ad("a", "Nancy", "54000"), {"kind": "for_sale"})], path=db)
    assert out["inserted"] == 1 and _codes(db) == {"a": None}


# ------------------------------------------------------------------ rattrapage

def _legacy_cache(db, rows):
    """Des annonces écrites avant ce correctif : aucun code INSEE."""
    with store._connect(db) as conn:
        conn.executemany(
            """INSERT INTO listings (id, site, kind, title, url, zipcode, city, lat, lng,
                                     insee_code, first_seen_at, last_seen_at)
               VALUES (?, 'leboncoin', 'for_sale', 't', 'u', ?, ?, ?, ?, ?, 0, ?)""",
            rows)


def test_backfill_fills_what_it_can_and_is_idempotent(dvf, tmp_path):
    db = tmp_path / "listings.db"
    _legacy_cache(db, [
        ("a", "54000", "Nancy", None, None, None, 3),
        ("b", "13008", "Marseille", None, None, None, 2),
        ("c", "57000", "Metz", None, None, None, 1),
        ("d", "54000", "Nancy", None, None, "12345", 4),   # déjà renseigné : intouché
        ("e", None, None, None, None, None, 5),             # rien pour résoudre : pas lu
    ])
    assert insee.backfill(db) == {"seen": 3, "filled": 2, "unresolved": 1}
    assert _codes(db) == {"a": "54395", "b": "13208", "c": None, "d": "12345", "e": None}
    assert insee.backfill(db) == {"seen": 1, "filled": 0, "unresolved": 1}


def test_backfill_is_bounded_newest_first(dvf, tmp_path):
    db = tmp_path / "listings.db"
    _legacy_cache(db, [(f"n{i}", "54000", "Nancy", None, None, None, i) for i in range(5)])
    assert insee.backfill(db, limit=2, batch=1)["filled"] == 2
    assert {k for k, v in _codes(db).items() if v} == {"n4", "n3"}


def test_backfill_writes_a_batch_at_a_time_and_goes_past_what_it_cannot_settle(
        tmp_path, monkeypatch):
    asked, batches = [], []

    def resolve(zipcode, city, lat, lng):
        asked.append((zipcode, city, lat, lng))
        return None if city == "Nulle part" else "54395"

    real = insee._write

    def write(db, pending):
        batches.append([lid for _, lid in pending])
        return real(db, pending)

    monkeypatch.setattr(insee, "resolver", lambda: resolve)
    monkeypatch.setattr(insee, "_write", write)
    db = tmp_path / "listings.db"
    _legacy_cache(db, [
        ("lost1", "99999", "Nulle part", None, None, None, 5),
        ("a", "54000", "Nancy", 48.69, 6.18, None, 4),
        ("lost2", "99999", "Nulle part", None, None, None, 3),
        ("b", "54100", "Nancy", 48.70, 6.19, None, 2),
        ("c", "54500", "Vandœuvre", 48.66, 6.17, None, 1),
    ])
    assert insee.backfill(db, batch=2) == {"seen": 5, "filled": 3, "unresolved": 2}
    assert batches == [["a", "b"], ["c"]]
    assert asked[1] == ("54000", "Nancy", 48.69, 6.18)
    assert _codes(db) == {"a": "54395", "b": "54395", "c": "54395", "lost1": None, "lost2": None}


def test_backfill_without_dvf_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(insee, "_cached", (None, None))
    db = tmp_path / "listings.db"
    _legacy_cache(db, [("a", "54000", "Nancy", None, None, None, 1)])
    assert insee.backfill(db) == {"seen": 0, "filled": 0, "unresolved": 0}
    assert _codes(db) == {"a": None}


def test_the_backfill_command(dvf, tmp_path, capsys):
    db = tmp_path / "listings.db"
    _legacy_cache(db, [("a", "54000", "Nancy", None, None, None, 1)])
    assert insee.main(["--db", str(db), "--limit", "10"]) == 0
    assert json.loads(capsys.readouterr().out) == {"seen": 1, "filled": 1, "unresolved": 0}
