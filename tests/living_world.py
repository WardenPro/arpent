"""A country of eight communes for the living conditions, in the real files' shape.

`write_safety` and `write_bpe` write the two Parquet files `build_living.py`
reads, with the columns and the codes of the 2026 and 2025 editions. Four
towns of 100 000 inhabitants and more are ranked against one another, on
figures laid out so that every place is known: `A` is the best at everything
but the shops, `D` the worst. Around them a village too small to be ranked, an
arrondissement, a town without a station within reach of the file and a
commune INSEE has no equipment for.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from .pois_world import _load

build_living = _load("build_living")
build_mafrance = _load("build_mafrance")

INDICATORS = list(build_living.INDICATORS.values())
A, B, C, D = "10001", "10002", "10003", "10004"
VILLAGE, ARRONDISSEMENT, NO_EQUIPMENT = "10005", "75115", "10007"
SAFETY_FILE_URL = "https://static.example/communes-2026.parquet"

# code → (population, the four rates of the last year)
TOWNS: dict[str, tuple[int, tuple[float, ...]]] = {
    A: (100_000, (1.0, 1.0, 1.0, 1.0)),
    B: (120_000, (2.0, 2.0, 2.0, 2.0)),
    C: (150_000, (3.0, 3.0, 3.0, 3.0)),
    D: (200_000, (4.0, 4.0, 4.0, 4.0)),
    VILLAGE: (300, (9.0, 9.0, 9.0, 9.0)),
    ARRONDISSEMENT: (220_000, (5.0, 5.0, 5.0, 5.0)),
    NO_EQUIPMENT: (500, (1.0, 1.0, 1.0, 1.0)),
}


def safety_rows() -> list[tuple]:
    """2021 to 2025: the first two years are out of the average, and loud."""
    rows = []
    for code, (people, rates) in TOWNS.items():
        for label, rate in zip(INDICATORS, rates, strict=True):
            for year in range(2021, 2026):
                # 2023 and 2024 lie on either side of 2025: the mean is `rate`.
                value = {2021: 900.0, 2022: 900.0, 2023: rate - 0.5, 2024: rate + 0.5}.get(year, rate)
                # The village's violence is published one year in three.
                hidden = code == VILLAGE and label == INDICATORS[1] and year != 2025
                rows.append((code, year, label, None if hidden else value,
                             2.0 if hidden else None, people - (2025 - year)))
            rows.append((code, 2025, "Trafic de stupéfiants", 77.0, None, people))
    return rows


def _write(path: Path, columns: str, rows: list[tuple]) -> Path:
    """`rows` as a Parquet file: column by column, thousands of single inserts are slow."""
    con = duckdb.connect()
    con.execute(f"CREATE TABLE t ({columns})")
    names = ", ".join(["unnest(?)"] * len(rows[0]))
    con.execute(f"INSERT INTO t SELECT {names}", [list(c) for c in zip(*rows, strict=True)])
    con.execute("COPY t TO ? (FORMAT parquet)", [str(path)])
    con.close()
    return path


def write_safety(path: Path, rows: list[tuple] | None = None, code: str = "CODGEO_2026") -> Path:
    return _write(path, f"{code} VARCHAR, annee INTEGER, indicateur VARCHAR, taux_pour_mille "
                  "DOUBLE, complement_info_taux DOUBLE, insee_pop INTEGER", rows or safety_rows())


# code → (lat, doctors, shops, restaurants, leisure)
EQUIPMENTS = {
    A: (45.0, 400, 100, 0, 400),
    B: (45.1, 240, 200, 40, 240),
    C: (45.2, 150, 300, 150, 150),
    D: (45.3, 100, 900, 100, 100),
    VILLAGE: (45.35, 0, 1, 0, 0),
    ARRONDISSEMENT: (48.84, 10, 10, 10, 10),
}


def bpe_rows() -> list[tuple]:
    rows: list[tuple] = []
    for code, (lat, doctors, shops, restaurants, leisure) in EQUIPMENTS.items():
        rows += [(code, "D", "D265", None, lat, 5.0)] * doctors
        rows += [(code, "B", "B105", None, lat, 5.0)] * shops
        rows += [(code, "A", "A504", None, lat, 5.0)] * restaurants
        rows += [(code, "F", "F303", None, lat, 5.0)] * leisure
    return rows + [
        (A, "D", "D106", "CENTRE HOSPITALIER GENERAL D AUBAGNE", 45.0, 5.0),
        (A, "D", "D107", "CLINIQUE LA CROIX", 45.0, 5.0),
        # A hospital INSEE could not place: of no use for a distance.
        (D, "D", "D106", "HOPITAL SANS POINT", None, None),
        (A, "E", "E107", "GARE", 45.0, 5.0),
        (C, "E", "E109", "HALTE", 45.2, 5.0),
        # A bus station is no train station.
        (D, "E", "E101", "GARE ROUTIERE", 45.3, 5.0),
    ]


def write_bpe(path: Path, rows: list[tuple] | None = None) -> Path:
    return _write(path, "DEPCOM VARCHAR, DOM VARCHAR, TYPEQU VARCHAR, NOMRS VARCHAR, "
                  "LATITUDE DOUBLE, LONGITUDE DOUBLE", rows or bpe_rows())


def write_mafrance(db: Path, scores: dict[str, tuple[int, int]]) -> None:
    answer = {"data": [{"COG": code, "insecurite_score": s, "degradation_env_score": e}
                       for code, (s, e) in scores.items()]}
    assert build_mafrance.build(db, fetch_json=lambda url: answer, min_rows=1) == 0


def add_living(db: Path, tmp_path: Path, **kw: Any) -> None:
    """The living tables, in a DVF file that exists."""
    assert build_living.build(db, safety_file=write_safety(tmp_path / "safety.parquet"),
                              bpe_file=write_bpe(tmp_path / "bpe.parquet"), min_rows=1, **kw) == 0


def build_db(tmp_path: Path, **kw: Any) -> Path:
    """A DVF file with the living tables only."""
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    add_living(db, tmp_path, **kw)
    return db
