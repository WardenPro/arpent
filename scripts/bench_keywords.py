#!/usr/bin/env python3
"""Keyword search before and after the word index, on a synthetic cache.

    .venv/bin/python scripts/bench_keywords.py [--ads 300000] [--repeat 2] [--dir DIR]

Writes `--ads` French property ads into a listings.db shaped as a build from
before the index left it, and times `cache_search.search` on it: with no index,
the pattern reads the text of every ad, as it always did. Then opens the file
through the store (the migration), indexes it as the worker does
(`store.index_words`), and times the same searches again. A search that does
not answer the same page both times fails the run.

The ads are made of the phrases real ones are made of (rooms, heating, legal
notices), about 700 characters each, so that words have the frequencies that
matter here: « cuisine » in two ads out of three, « colombages » in one out of
a thousand, « vue mer » in one out of fifty.

No network and no key: the sales side is the demo's (e2e/demo_world.py), and
DuckDB's extensions come from the tests' substitutes when they cannot be
downloaded (tests/h3_shim.py).
"""
from __future__ import annotations

import argparse
import random
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "e2e")]

OPENINGS = ["À vendre", "Exclusivité", "Nouveauté", "Rare sur le secteur", "Coup de cœur assuré",
            "Idéal investisseur", "À saisir", "Opportunité", "Dans une résidence sécurisée",
            "Au cœur du centre-ville", "En plein centre"]
KINDS = ["appartement", "maison", "studio", "duplex", "maison de ville", "pavillon", "loft",
         "villa", "T2", "T3", "F4", "longère"]
HOUSES = {"maison", "maison de ville", "pavillon", "villa", "longère"}
QUALITIES = ["lumineux", "traversant", "rénové", "spacieux", "atypique", "fonctionnel", "calme",
             "ensoleillé", "refait à neuf", "à rafraîchir", "sans vis-à-vis", "en parfait état",
             "plein de charme", "idéalement situé", "bien agencé"]
ROOMS = ["une entrée avec placards", "un séjour de {n} m²", "une cuisine équipée",
         "une cuisine ouverte sur le salon", "une cuisine aménagée et équipée", "{k} chambres",
         "une salle de bains", "une salle d'eau avec douche à l'italienne", "des WC séparés",
         "un dressing", "une buanderie", "un cellier", "un bureau", "une mezzanine",
         "une suite parentale", "un grand salon-séjour", "une véranda", "un garage", "une cave",
         "un grenier aménageable", "un sous-sol complet"]
OUTSIDE = ["un balcon", "une terrasse de {n} m²", "un jardin clos et arboré",
           "une place de parking", "un box fermé", "une cour intérieure", "un jardin de {m} m²",
           "une loggia", "un toit-terrasse", "deux places de stationnement"]
AROUND = ["proche commerces", "à deux pas des écoles", "proche gare", "à 5 min du tramway",
          "proche de toutes commodités", "au calme", "dans un quartier recherché",
          "à proximité des transports", "proche du centre", "en bord de rivière",
          "à 10 minutes de l'autoroute", "proche plages", "à 300 m de la mer",
          "dans un village typique", "en lisière de forêt"]
COMFORT = ["Chauffage individuel au gaz.", "Chauffage collectif.", "Pompe à chaleur récente.",
           "Double vitrage PVC.", "Chauffage électrique.", "Poêle à bois.",
           "Climatisation réversible.", "Fibre optique.", "Volets roulants électriques.",
           "Toiture refaite en 2019.", "Tout-à-l'égout.", "Parquet d'origine.",
           "Hauteur sous plafond 3 m.", "Interphone et digicode."]
NOTICES = ["Copropriété de {c} lots, charges annuelles {ch} €.", "Taxe foncière : {tf} €.",
           "Honoraires à la charge du vendeur.",
           "Les informations sur les risques auxquels ce bien est exposé sont disponibles sur "
           "le site Géorisques : www.georisques.gouv.fr.",
           "DPE : {d}. GES : {g}.", "Pas de procédure en cours.",
           "Bien soumis au statut de la copropriété.",
           "Montant estimé des dépenses annuelles d'énergie pour un usage standard : entre "
           "{e1} € et {e2} € par an.",
           "Prix moyens des énergies indexés au 1er janvier 2021 (abonnements compris).",
           "Agent commercial immatriculé au RSAC."]
# (sentence, share of the ads that say it)
EXTRAS = [("Belle vue mer depuis le séjour.", 0.012), ("Vue sur la mer et les îles.", 0.006),
          ("Vue dégagée sur les toits.", 0.05), ("Piscine chauffée et pool house.", 0.03),
          ("Maison à colombages du XVIIIe siècle.", 0.001), ("Ancien pigeonnier restauré.", 0.0004),
          ("Travaux à prévoir.", 0.08), ("Aucun travaux à prévoir.", 0.06), ("Ascenseur.", 0.15),
          ("Dernier étage.", 0.07), ("Viager occupé, bouquet de {tf} €.", 0.004),
          ("Cheminée en pierre.", 0.04), ("Local vélo.", 0.05), ("Gardien.", 0.03),
          ("🏡 Visite virtuelle disponible ✅", 0.03),
          ("Vendu loué, loyer {ch} € charges comprises.", 0.03),
          ("Commerce au rez-de-chaussée.", 0.01)]
TOWNS = [("Nancy", "54000", 48.69, 6.18), ("Metz", "57000", 49.12, 6.17),
         ("Nice", "06000", 43.70, 7.26), ("Brest", "29200", 48.39, -4.49),
         ("Lyon", "69003", 45.75, 4.85), ("Bordeaux", "33000", 44.84, -0.58),
         ("Lille", "59000", 50.63, 3.06), ("Marseille", "13008", 43.25, 5.38),
         ("Rennes", "35000", 48.11, -1.68), ("Toulouse", "31000", 43.60, 1.44),
         ("La Rochelle", "17000", 46.16, -1.15), ("Strasbourg", "67000", 48.57, 7.75)]

# (what it shows, keywords, sort)
SEARCHES = [
    ("frequent word", "cuisine", "recent"),
    ("rare word", "colombages", "recent"),
    ("two words", "vue mer", "recent"),
    ("two words, by relevance", "vue mer", "relevance"),
    ("two terms", "piscine, ascenseur", "recent"),
    ("frequent phrase", "cuisine équipée", "recent"),
    ("word cut by a ligature", "cœur", "recent"),
]

_COLUMNS = ("id, site, kind, property_type, surface, rooms, dpe, price, seller_kind, title, url, "
            "lat, lng, zipcode, city, department, first_seen_at, last_seen_at, description, "
            "full_text")


def ad(rng: random.Random) -> tuple[str, str, str]:
    """(title, kind of property, description) of one ad."""
    def fill(text: str) -> str:
        return text.format(
            n=rng.randint(9, 45), k=rng.randint(1, 5), m=rng.randint(50, 900),
            c=rng.randint(4, 200), ch=rng.randint(400, 3200), tf=rng.randint(400, 2600),
            d=rng.choice("ABCDEFG"), g=rng.choice("ABCDEFG"), e1=rng.randint(500, 1500),
            e2=rng.randint(1500, 3500))

    kind = rng.choice(KINDS)
    title = (f"{kind.capitalize()} {rng.choice(QUALITIES)} {rng.randint(1, 6)} pièces "
             f"{rng.randint(18, 180)} m²")
    lines = [f"{rng.choice(OPENINGS)} : {kind} {rng.choice(QUALITIES)} et "
             f"{rng.choice(QUALITIES)}, {rng.choice(AROUND)}.",
             "Il comprend " + ", ".join(map(fill, rng.sample(ROOMS, rng.randint(4, 9)))) + ".",
             "À l'extérieur : " + ", ".join(map(fill, rng.sample(OUTSIDE, rng.randint(1, 3)))) + "."]
    lines += rng.sample(COMFORT, rng.randint(2, 5))
    lines += [fill(text) for text, share in EXTRAS if rng.random() < share]
    lines.append(f"Situation : {rng.choice(AROUND)}, {rng.choice(AROUND)}.")
    lines += map(fill, rng.sample(NOTICES, rng.randint(3, 7)))
    return title, kind, "\n".join(lines)


def build_listings(path: Path, n: int, seed: int = 7) -> None:
    """A v12 listings.db of `n` ads: what the store wrote before the index."""
    from arpent import store

    rng = random.Random(seed)
    now = int(time.time())

    def rows():
        for i in range(n):
            title, kind, description = ad(rng)
            city, zipcode, lat, lng = rng.choice(TOWNS)
            sale = rng.random() < 0.8
            yield (f"s{i}", "leboncoin", "for_sale" if sale else "for_rent",
                   "house" if kind in HOUSES else "apartment", rng.uniform(18, 180),
                   rng.randint(1, 6), rng.choice("ABCDEFG"),
                   rng.uniform(40_000, 600_000) if sale else rng.uniform(350, 2500),
                   rng.choice(["private", "pro"]), title, f"https://example.test/s{i}",
                   lat + rng.uniform(-0.05, 0.05), lng + rng.uniform(-0.05, 0.05), zipcode, city,
                   zipcode[:2], now - rng.randint(0, 120) * 86400, now - rng.randint(0, 5) * 86400,
                   description, 1)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(store._SCHEMA + store._VIEWS)
    conn.executemany(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 20)})", rows())
    store._read_sales(conn)  # as `upsert_listings` does when it writes an ad
    conn.execute("PRAGMA user_version = 12")
    conn.commit()
    conn.close()


def _size(path: Path) -> float:
    return sum(p.stat().st_size for p in path.parent.glob(path.name + "*")
               if p.name in (path.name, path.name + "-wal")) / 1e6


def timed(run, repeat: int) -> tuple[float, object]:
    best, out = float("inf"), None
    for _ in range(repeat):
        start = time.perf_counter()
        out = run()
        best = min(best, time.perf_counter() - start)
    return best, out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ads", type=int, default=300_000)
    parser.add_argument("--repeat", type=int, default=2, help="runs per search, the best is kept")
    parser.add_argument("--dir", type=Path, default=None, help="where to write (default: a temp dir)")
    args = parser.parse_args(argv)

    import demo_world
    import duckdb

    from arpent import duck, opendata, store, wordindex
    from arpent.tools import cache_search
    from arpent.tools.cache_search import CacheQuery
    from tests import h3_shim

    if not h3_shim.extensions_available():
        real = duckdb.connect
        duckdb.connect = lambda *a, **k: h3_shim._Connection(real(*a, **k))

    with tempfile.TemporaryDirectory(prefix="arpent-bench-") as tmp:
        workdir = args.dir or Path(tmp)
        workdir.mkdir(parents=True, exist_ok=True)
        listings, dvf = workdir / "listings.db", workdir / "dvf.duckdb"
        for stale in workdir.glob("listings.db*"):
            stale.unlink()
        dvf.unlink(missing_ok=True)

        start = time.perf_counter()
        build_listings(listings, args.ads)
        demo_world.build_dvf(dvf)
        print(f"{args.ads:,} ads written in {time.perf_counter() - start:.0f} s "
              f"(listings.db: {_size(listings):.0f} MB)\n")
        duck.DVF_DB_PATH = opendata.DVF_DB_PATH = str(dvf)
        duck.LISTINGS_DB = store._DEFAULT_PATH = listings

        def search(q: str, sort: str) -> dict:
            return cache_search.search(CacheQuery(q=q, sort=sort))

        search("", "recent")  # opens DuckDB and attaches the file
        before = [timed(lambda q=q, sort=sort: search(q, sort), args.repeat)
                  for _, q, sort in SEARCHES]

        start = time.perf_counter()
        with store._connect(listings):
            pass
        migrated = time.perf_counter() - start
        start = time.perf_counter()
        indexed = store.index_words(path=listings)
        took = time.perf_counter() - start
        print(f"migration: {migrated:.2f} s (every ad left to index)")
        print(f"index: {indexed:,} ads in {took:.1f} s ({took / max(indexed, 1) * 1e6:.0f} µs an ad, "
              f"{wordindex.BATCH:,} per transaction), {_size(wordindex.side_path(listings)):.0f} MB "
              f"beside the {_size(listings):.0f} MB of listings.db\n")

        after = [timed(lambda q=q, sort=sort: search(q, sort), args.repeat)
                 for _, q, sort in SEARCHES]
        duck.close()

        print(f"{'search':<28}{'keywords':<22}{'ads found':>10}{'before':>11}{'after':>10}{'gain':>8}  same page")
        different = 0
        for (label, q, _), (t0, page0), (t1, page1) in zip(SEARCHES, before, after, strict=True):
            same = page0 == page1
            different += not same
            print(f"{label:<28}{q:<22}{page1['total']:>10,}{t0 * 1000:>8.0f} ms{t1 * 1000:>7.0f} ms"
                  f"{t0 / t1:>7.1f}×  {'yes' if same else 'NO'}")
        return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
