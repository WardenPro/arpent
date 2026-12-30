"""The INSEE code of an ad's commune, from its postcode and town, offline.

leboncoin gives a town name and a postcode, never the INSEE code — yet the
code is what joins an ad to everything else: the commune's rental yield
(yields.py), its bubble on the commune map (tools/map_communes.py), its
Géorisques tables (tools/environs.py). Left empty, every one of those read
nothing for an indexed ad.

The source is the local DVF database, already on disk and already the
reference for communes elsewhere: each sale carries `code_postal`,
`code_commune` and `nom_commune`. No network call, no new dataset.

Resolution, first rule that gives exactly one commune wins:

1. a commune of the ad's postcode whose name matches the town — the postcode
   settles homonyms (there are a dozen Saint-Martin), and DVF files Paris,
   Lyon and Marseille by arrondissement (75115, 69383, 13208), so « Paris
   75015 » lands on the same code as the sales cells of the 15e;
2. the town's name, alone in the postcode's department — a commune whose
   sales DVF filed under another of its postcodes;
3. the one commune of the postcode whose sales surround the ad's point — a
   commune nouvelle that leboncoin still names after the village it absorbed.

Anything else stays NULL: an ambiguous ad without a code is better than one
filed under the wrong commune. DVF does not cover Alsace-Moselle (57, 67,
68) nor Mayotte, so ads there stay NULL too.

`python -m arpent.insee` fills the ads already in the cache (see `backfill`).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .commune_names import reference_names_sql
from .store import department_from_zipcode
from .text import fold

log = logging.getLogger(__name__)

# leboncoin blurs an ad's position to a few hundred metres: a point that far
# outside the box of a commune's own sales is still read as inside it.
POINT_MARGIN_DEG = 0.01

_ARRONDISSEMENT = re.compile(r"\s+\d+\s*(?:er|e|eme)?\s+arrondissement$")
_CEDEX = re.compile(r"\s+cedex(?:\s+\d+)?$")
# leboncoin writes its town with the postcode, and often the neighbourhood,
# after it: « Thonon-les-Bains 74200 Ouest », « Bonneville 74130 ». The town is
# what comes before the postcode. Seen in prod: half of the ads unresolved.
_POSTCODE_TAIL = re.compile(r"\s+\d{5}(?:\s.*)?$")
_SAINT = re.compile(r"\b(st|ste)\b")

Resolve = Callable[[Optional[str], Optional[str], Optional[float], Optional[float]],
                   Optional[str]]


def normalize_name(name: Optional[str]) -> str:
    """The form both sides are compared in: « Saint-Étienne » = « st etienne »,
    « Paris 15e Arrondissement » = « Paris », « Thonon 74200 Ouest » = « thonon »."""
    s = fold(name).replace("-", " ").replace("'", " ")
    s = " ".join(s.split())
    s = _POSTCODE_TAIL.sub("", s)
    s = _ARRONDISSEMENT.sub("", s)
    s = _CEDEX.sub("", s)
    return _SAINT.sub(lambda m: "saint" if m.group(1) == "st" else "sainte", s)


def department_of(code: str) -> str:
    """« 974 » overseas, « 2A » in Corsica, else the first two characters."""
    return code[:3] if code.startswith("97") else code[:2]


@dataclass
class _Box:
    s: float
    n: float
    w: float
    e: float

    def holds(self, lat: float, lng: float) -> bool:
        m = POINT_MARGIN_DEG
        return self.s - m <= lat <= self.n + m and self.w - m <= lng <= self.e + m


@dataclass
class CommuneIndex:
    """DVF's communes, keyed the ways an ad can be matched against them."""

    by_postcode: dict[str, dict[str, str]] = field(default_factory=dict)  # cp → {code: name}
    by_dept_name: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    boxes: dict[str, _Box] = field(default_factory=dict)

    def add(self, postcode: Optional[str], code: str, name: str,
            box: Optional[tuple[float, float, float, float]]) -> None:
        norm = normalize_name(name)
        if postcode:
            self.by_postcode.setdefault(postcode, {})[code] = norm
        self.by_dept_name.setdefault((department_of(code), norm), set()).add(code)
        if box and None not in box:
            s, n, w, e = box
            old = self.boxes.get(code)
            self.boxes[code] = _Box(s, n, w, e) if old is None else _Box(
                min(old.s, s), max(old.n, n), min(old.w, w), max(old.e, e))

    def resolve(self, zipcode: Optional[str], city: Optional[str],
                lat: Optional[float] = None, lng: Optional[float] = None) -> Optional[str]:
        """The commune's INSEE code, or None when the evidence does not settle it."""
        zipcode = (zipcode or "").strip() or None
        name = normalize_name(city)
        candidates = self.by_postcode.get(zipcode or "", {})
        # 1. Postcode and name.
        if name:
            named = [code for code, n in candidates.items() if n == name]
            if len(named) == 1:
                return named[0]
            if len(named) > 1:
                return None
        # 2. Name alone in the department. Without a postcode the department
        # comes from nowhere, and a name alone is not enough.
        dept = department_from_zipcode(zipcode) if zipcode else None
        if name and dept:
            codes = self.by_dept_name.get((dept, name), set())
            if len(codes) == 1:
                return next(iter(codes))
            if len(codes) > 1:
                return None
        # 3. The postcode's one commune whose sales surround the point.
        if candidates and lat is not None and lng is not None:
            around = [code for code in candidates
                      if code in self.boxes and self.boxes[code].holds(lat, lng)]
            if len(around) == 1:
                return around[0]
        return None


# One pass over the sales. The name of a code is then counted over all its
# postcodes and spellings (commune_names.py).
_NAMES_SQL = reference_names_sql(source="seen", sales="sum(n)", day="latest")
_INDEX_SQL = f"""
WITH seen AS MATERIALIZED (
    SELECT {{postcode}} AS code_postal, code_commune, nom_commune,
           count(*) AS n, max(date_mutation) AS latest,
           min(latitude) AS s, max(latitude) AS n_, min(longitude) AS w, max(longitude) AS e
    FROM dvf
    WHERE code_commune IS NOT NULL AND nom_commune IS NOT NULL
    GROUP BY 1, 2, 3
)
SELECT code_postal, code_commune, names.nom_commune AS nom,
       min(s) AS s, max(n_) AS n, min(w) AS w, max(e) AS e
FROM seen JOIN ({_NAMES_SQL}) AS names USING (code_commune)
GROUP BY 1, 2, 3
"""  # nosec B608 — constants


def build_index(dvf_path: str) -> CommuneIndex:
    """One pass over DVF: a few seconds on the full table, then cached."""
    from . import duck

    # On the process's one connection to the file: a connection of its own,
    # opened after a rebuild while the map still read the replaced file, was
    # handed that file by DuckDB, and kept it alive for the next open.
    con = duck.reader(dvf_path)
    try:
        cols = {r[0] for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'dvf'"
        ).fetchall()}
        # A DVF built without postcodes still gives the name rule.
        postcode = "code_postal" if "code_postal" in cols else "NULL::VARCHAR"
        rows = con.execute(_INDEX_SQL.format(postcode=postcode)).fetchall()
    finally:
        con.close()
    index = CommuneIndex()
    for cp, code, nom, s, n, w, e in rows:
        cp = str(cp).strip().zfill(5) if cp is not None and str(cp).strip() else None
        index.add(cp, str(code), str(nom), (s, n, w, e))
    log.info("insee: %d communes, %d postcodes from %s",
             len(index.boxes), len(index.by_postcode), dvf_path)
    return index


_lock = threading.Lock()
_cached: tuple[Any, Optional[CommuneIndex]] = (None, None)


def _dvf_path() -> str:
    from . import opendata

    return opendata.DVF_DB_PATH


def index() -> Optional[CommuneIndex]:
    """The index of the DVF file in use, rebuilt when the file changes.

    None when there is no DVF file or it cannot be read: the ads are then
    stored without a code, as they always were.
    """
    global _cached
    path = _dvf_path()
    try:
        key: Any = (path, os.stat(path).st_mtime_ns)
    except OSError:
        key = (path, None)
    with _lock:
        if _cached[0] == key:
            return _cached[1]
        built: Optional[CommuneIndex] = None
        if key[1] is not None:
            try:
                built = build_index(path)
            except Exception as e:  # noqa: BLE001 — no DVF is a normal state
                log.warning("insee: DVF unreadable at %s (%s: %s)", path, type(e).__name__, e)
        _cached = (key, built)
        return built


def resolver() -> Optional[Resolve]:
    found = index()
    return found.resolve if found else None


# ------------------------------------------------------------------ backfill

def backfill(path: Optional[Path] = None, *, limit: int = 50_000,
             batch: int = 1_000) -> dict[str, int]:
    """Fill `insee_code` on cached ads that have none, newest first.

    Idempotent: only NULL codes are read and written, so a second run does
    nothing new, and an ad DVF cannot settle is simply tried again next time.
    Bounded by `limit` ads per run.
    """
    from . import store

    db = Path(path or store._DEFAULT_PATH)
    report = {"seen": 0, "filled": 0, "unresolved": 0}
    resolve = resolver()
    if resolve is None:
        log.warning("insee backfill: no DVF database at %s, nothing done", _dvf_path())
        return report
    started = time.monotonic()
    with store._connect(db) as conn:
        rows = conn.execute(
            """SELECT id, zipcode, city, lat, lng FROM listings
               WHERE insee_code IS NULL AND (zipcode IS NOT NULL OR city IS NOT NULL)
               ORDER BY last_seen_at DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
        pending: list[tuple[str, str]] = []
        for r in rows:
            report["seen"] += 1
            code = resolve(r["zipcode"], r["city"], r["lat"], r["lng"])
            if code is None:
                report["unresolved"] += 1
                continue
            pending.append((code, r["id"]))
            if len(pending) >= batch:
                report["filled"] += _write(conn, pending)
                pending = []
        report["filled"] += _write(conn, pending)
    log.info("insee backfill: %(seen)d read, %(filled)d filled, %(unresolved)d left NULL",
             report)
    log.info("insee backfill: %.1f s", time.monotonic() - started)
    return report


def _write(conn: sqlite3.Connection, pending: list[tuple[str, str]]) -> int:
    if not pending:
        return 0
    cur = conn.executemany(
        "UPDATE listings SET insee_code = ? WHERE id = ? AND insee_code IS NULL", pending)
    conn.commit()
    return cur.rowcount


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m arpent.insee",
        description="Rattrapage : déduit le code INSEE des annonces en cache qui n'en ont "
                    "pas, depuis la base DVF locale. Idempotent, sans réseau.")
    p.add_argument("--limit", type=int, default=50_000,
                   help="annonces lues au plus par passage (les plus récentes d'abord)")
    p.add_argument("--db", type=Path, default=None, help="listings.db (défaut : le cache)")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    print(json.dumps(backfill(a.db, limit=a.limit)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
