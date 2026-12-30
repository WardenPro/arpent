"""`arpent-init`: the reference data, built when missing or too old.

The DVF file holds nine datasets, each with its own builder in
`docker/dvf/` (shipped in the image under /opt/arpent/builders):

    dvf           notarial sales              build_dvf.py           every 6 months
    h3            the map's grid              build_h3.py            with the sales
    sections      cadastral sections          build_sections.py      with the sales
    pois          train stations and schools  build_pois.py          every 3 months
    places        shops, health, stops        build_places.py        every 3 months
    rents         rents per commune           build_rents.py         every 6 months
    property_tax  taxe foncière per commune   build_property_tax.py  every 6 months
    living        safety, hospitals, ranking  build_living.py        every 6 months
    mafrance      mafrance.app's rankings     build_mafrance.py      every 6 months

The worker runs it at start and then every day (`arpent/worker`), `serve.sh
site` at launch, anyone by hand. For each dataset, in that order: absent →
built; older than its age → rebuilt; there but never dated (built by hand
before this module) → adopted as it is, dated today. Then the cached ads get
their INSEE codes and distances, which only touches the ones that have none.
Up to date, the whole run takes a second and writes nothing.

The site and the MCP server read the file all along: DuckDB lets no one write
a file another process reads, so the builds work on a copy next to it
(`dvf.duckdb.next`, as large as the file), swapped in whole when they are
done. A reader sees the old data or the new, never half of either. One run at
a time (`dvf.duckdb.init.lock`); another finds it taken and leaves.

The sales and the grid are stored in the order their readers ask for them
(`ORDER` in build_dvf.py and build_h3.py), and each builder marks its table
once it is. A file built before that, or whose sales were merged by hand,
holds the same rows in another order: its table is rewritten in order on the
copy, without downloading anything, and its dates stay. Until then the site
reads it as it is, only slower.

Every build is dated in `arpent_datasets`: `edition` is the date of the data
itself (the last sale, the rents' year, the REI's), `built_at` when this file
got it.
`arpent-init --status` prints them, the `dvf_db_info` tool returns them.

Never in the site's way: a build that fails (no network, a source down) keeps
the previous data and is tried again at the next run, a partial one (a year,
a file missing) the next day; the command always exits 0.

    ARPENT_INIT=0           skip everything
    ARPENT_INIT_REFRESH=1   rebuild every dataset now, whatever its age
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import importlib.util
import logging
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

log = logging.getLogger(__name__)

META_DDL = """
CREATE TABLE IF NOT EXISTS arpent_datasets (
    name VARCHAR PRIMARY KEY, edition VARCHAR, built_at TIMESTAMP,
    rows BIGINT, complete BOOLEAN
)
"""

# The date of the data the sales give, shared by what is computed from them.
_SALES_EDITION = "SELECT strftime(max(date_mutation), '%Y-%m-%d') FROM dvf"

# A partial build is tried again after this, not at every launch: a source
# that lost a file is rarely back within the hour, and the sales are gigabytes.
RETRY_PARTIAL = dt.timedelta(days=1)


@dataclass(frozen=True)
class Dataset:
    name: str
    label: str
    table: str                    # present and not empty: built
    script: str
    edition_sql: str              # the date of the data, as text
    max_age_days: Optional[int]   # None: rebuilt with `follows` only
    follows: Optional[str] = None
    ordered: bool = False         # its builder stores the rows in an order (`tidy`)


DATASETS: tuple[Dataset, ...] = (
    Dataset("dvf", "ventes DVF", "dvf", "build_dvf.py", _SALES_EDITION, 183, ordered=True),
    Dataset("h3", "grille de la carte", "dvf_h3", "build_h3.py", _SALES_EDITION, None, "dvf",
            ordered=True),
    Dataset("sections", "sections cadastrales", "dvf_sections", "build_sections.py",
            _SALES_EDITION, None, "dvf"),
    Dataset("pois", "gares et écoles", "ref_schools", "build_pois.py",
            "SELECT strftime(max(built_at), '%Y-%m-%d') FROM ref_pois_meta", 90),
    Dataset("places", "commerces, santé et arrêts", "ref_places", "build_places.py",
            "SELECT strftime(max(built_at), '%Y-%m-%d') FROM ref_places_meta", 90),
    Dataset("rents", "loyers par commune", "ref_rents", "build_rents.py",
            "SELECT max(year)::VARCHAR FROM ref_rents", 183),
    # After the sales: the median surface sold per commune comes from them.
    Dataset("property_tax", "taxe foncière par commune", "ref_property_tax",
            "build_property_tax.py", "SELECT max(year)::VARCHAR FROM ref_property_tax", 183),
    Dataset("living", "cadre de vie par commune", "ref_living", "build_living.py",
            "SELECT max(to_year)::VARCHAR FROM ref_living_meta", 183),
    Dataset("mafrance", "classements de mafrance.app", "ref_mafrance", "build_mafrance.py",
            "SELECT max(built_at)::DATE::VARCHAR FROM ref_mafrance_meta", 183),
)


@dataclass(frozen=True)
class State:
    rows: int
    built_at: Optional[dt.datetime] = None   # None: never dated
    complete: bool = True
    edition: Optional[str] = None
    tidy: bool = True                        # False: rows not in the builder's order


def builders_dir() -> Path:
    """The `docker/dvf` scripts: ARPENT_BUILDERS_DIR (the image sets it), else
    the checkout this package runs from."""
    configured = os.getenv("ARPENT_BUILDERS_DIR")
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent.parent / "docker" / "dvf"


def _dvf_path() -> Path:
    from .opendata import DVF_DB_PATH

    return Path(DVF_DB_PATH)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


# ------------------------------------------------------------------- state

def _has(con: Any, table: str) -> bool:
    return bool(con.execute(
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        "SELECT 1 FROM duckdb_tables() WHERE table_name = ?", [table]).fetchall())


def _rows(con: Any, table: str) -> int:
    return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if _has(con, table) else 0


def _edition(con: Any, ds: Dataset) -> Optional[str]:
    try:
        return con.execute(ds.edition_sql).fetchone()[0]
    except Exception:  # noqa: BLE001 — a table of an older shape: no date, not a failure
        return None


def _tidy(con: Any, ds: Dataset) -> bool:
    """Whether `ds`'s rows are stored in the order its builder writes them in.
    A dataset with no order, or whose builder cannot say, has nothing to tidy."""
    if not ds.ordered:
        return True
    try:
        return bool(_load(ds.script).is_tidy(con))
    except Exception:  # noqa: BLE001 — a builder missing or older: the build's to report
        return True


def read_state(path: Path) -> dict[str, State]:
    """Each dataset's rows and dates; all absent when there is no file."""
    import duckdb

    if not path.exists():
        return {ds.name: State(0) for ds in DATASETS}
    con = duckdb.connect(str(path), read_only=True)
    try:
        dated = {}
        if _has(con, "arpent_datasets"):
            dated = {r[0]: r[1:] for r in con.execute(
                # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
                "SELECT name, built_at, complete, edition FROM arpent_datasets").fetchall()}
        out = {}
        for ds in DATASETS:
            built_at, complete, edition = dated.get(ds.name, (None, True, None))
            rows = _rows(con, ds.table)
            out[ds.name] = State(rows, built_at, bool(complete), edition,
                                 tidy=rows == 0 or _tidy(con, ds))
        return out
    finally:
        con.close()


def _record(path: Path, ds: Dataset, built_at: dt.datetime, complete: bool) -> None:
    import duckdb

    con = duckdb.connect(str(path))
    try:
        con.execute(META_DDL)
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        con.execute("INSERT OR REPLACE INTO arpent_datasets VALUES (?, ?, ?, ?, ?)",
                    [ds.name, _edition(con, ds), built_at, _rows(con, ds.table), complete])
    finally:
        con.close()


def _pending(states: dict[str, State], refresh: bool, now: dt.datetime) -> bool:
    """Whether a run has anything to build, date or put in order: otherwise no
    copy is made."""
    return any(reason(ds, states[ds.name], set(), refresh, now) is not None
               or (states[ds.name].rows and states[ds.name].built_at is None)
               or not states[ds.name].tidy
               for ds in DATASETS)


@contextlib.contextmanager
def _exclusive(path: Path) -> Iterator[bool]:
    """Whether this process has the run to itself (a lock file next to `path`)."""
    import fcntl

    with open(path.with_name(path.name + ".init.lock"), "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _with_wal(path: Path) -> tuple[Path, Path]:
    return path, path.with_name(path.name + ".wal")


def _discard(path: Path) -> None:
    for f in _with_wal(path):
        f.unlink(missing_ok=True)


def _copy(src: Path, dst: Path) -> None:
    """`src` and its write-ahead log, if a writer died before folding it in."""
    _discard(dst)
    for suffix in ("", ".wal"):
        s = src.with_name(src.name + suffix)
        if s.exists():
            shutil.copyfile(s, dst.with_name(dst.name + suffix))


def _swap(work: Path, path: Path) -> None:
    """`work` becomes `path` in one rename. Its log is folded in first, and the
    old file's log goes: it was copied into `work`, and replayed onto the new
    file it would corrupt it."""
    import duckdb

    con = duckdb.connect(str(work))
    try:
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        con.execute("CHECKPOINT")
    finally:
        con.close()
    _with_wal(path)[1].unlink(missing_ok=True)
    os.replace(work, path)


def refresh_after(ds: Dataset, state: State) -> Optional[dt.date]:
    """When `ds` is next rebuilt for its age; None when it follows another."""
    if state.built_at is None or ds.max_age_days is None:
        return None
    return (state.built_at + dt.timedelta(days=ds.max_age_days)).date()


def reason(ds: Dataset, state: State, rebuilt: set[str], refresh: bool,
           now: dt.datetime) -> Optional[str]:
    """Why `ds` is to be built now, or None."""
    if state.rows == 0:
        return "absent"
    if refresh:
        return "rafraîchissement demandé"
    if ds.follows in rebuilt:
        return f"{ds.follows} reconstruit"
    if state.built_at is None:
        return None
    if not state.complete and now - state.built_at >= RETRY_PARTIAL:
        return "incomplet la dernière fois"
    due = refresh_after(ds, state)
    if due is not None and now.date() >= due:
        return f"construit le {state.built_at.date().isoformat()}, plus de {ds.max_age_days} jours"
    return None


# ------------------------------------------------------------------ builds

def _load(script: str) -> ModuleType:
    path = builders_dir() / script
    if not path.is_file():
        raise FileNotFoundError(f"{path} introuvable (ARPENT_BUILDERS_DIR)")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


@contextlib.contextmanager
def _env(**values: str) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _build_dvf(module: ModuleType, path: Path, tmp: Path) -> int:
    # The steps after the sales are this module's, each dated on its own.
    with _env(DVF_DB_PATH=str(path), DVF_TMP_DIR=str(tmp / "dvf"), DVF_SKIP_H3="1",
              DVF_SKIP_SECTIONS="1", DVF_SKIP_POIS="1", DVF_SKIP_PLACES="1",
              DVF_SKIP_RENTS="1"):
        return module.main()


def _build_sections(module: ModuleType, path: Path, tmp: Path) -> int:
    return module.build(path, departments=module.departments_from_env(),
                        workdir=tmp / "cadastre")


def _build_plain(module: ModuleType, path: Path, tmp: Path) -> int:
    return module.build(path)


BUILD: dict[str, Callable[[ModuleType, Path, Path], int]] = {
    "dvf": _build_dvf, "h3": _build_plain, "sections": _build_sections,
    "pois": _build_plain, "places": _build_plain, "rents": _build_plain,
    "property_tax": _build_plain, "living": _build_plain,
    "mafrance": _build_plain,
}


def build(ds: Dataset, path: Path, tmp: Path) -> Optional[bool]:
    """One builder: True when all came, False when part did, None when it
    raised. Its exceptions stay here: a source down must not stop the site."""
    started = time.monotonic()
    try:
        complete = BUILD[ds.name](_load(ds.script), path, tmp) == 0
    except Exception as e:  # noqa: BLE001
        log.warning("init %s : échec (%s: %s), données précédentes gardées",
                    ds.name, type(e).__name__, e)
        return None
    log.info("init %s : %s en %.0f s", ds.name, "construit" if complete else "incomplet",
             time.monotonic() - started)
    return complete


def run(path: Path, *, refresh: bool = False,
        now: Optional[dt.datetime] = None) -> dict[str, str]:
    """Build what is missing or too old; what happened to each dataset."""
    now = now or _now()
    path.parent.mkdir(parents=True, exist_ok=True)
    rebuilt: set[str] = set()
    with _exclusive(path) as mine:
        if not mine:
            log.info("init : déjà en cours dans un autre processus")
            return dict.fromkeys((ds.name for ds in DATASETS), "déjà en cours ailleurs")
        if _pending(read_state(path), refresh, now):
            done = _update(path, refresh, now, rebuilt)
        else:
            done = dict.fromkeys((ds.name for ds in DATASETS), "à jour")
    done.update(backfill(refresh_distances="pois" in rebuilt))
    return done


def _update(path: Path, refresh: bool, now: dt.datetime, rebuilt: set[str]) -> dict[str, str]:
    """Each build on its own copy of `path`, swapped in when it wrote: one that
    crashes halfway is thrown away whole, whatever the next one does."""
    work = path.with_name(path.name + ".next")
    tmp = path.parent / ".init-tmp"
    done: dict[str, str] = {}
    try:
        states = read_state(path)
        adopted = {ds.name for ds in DATASETS
                   if states[ds.name].rows and states[ds.name].built_at is None}
        if adopted:
            _copy(path, work)
            for ds in DATASETS:
                if ds.name in adopted:
                    _record(work, ds, now, True)
            _swap(work, path)
        for ds in DATASETS:
            states = read_state(path)
            why = reason(ds, states[ds.name], rebuilt, refresh, now)
            if why is None and not states[ds.name].tidy:
                done[ds.name] = _tidy_into(ds, path, work)
            elif why is None:
                done[ds.name] = ("adopté (déjà là, daté d'aujourd'hui)"
                                 if ds.name in adopted else "à jour")
            elif ds.name != "dvf" and states["dvf"].rows == 0:
                done[ds.name] = "remis à plus tard (pas encore de ventes DVF)"
            else:
                done[ds.name] = _build_into(ds, why, path, work, tmp, now, rebuilt)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        _discard(work)
    return done


def _build_into(ds: Dataset, why: str, path: Path, work: Path, tmp: Path,
                now: dt.datetime, rebuilt: set[str]) -> str:
    log.info("init %s : construction (%s)", ds.name, why)
    tmp.mkdir(exist_ok=True)  # in path.parent, which run() made
    _copy(path, work)
    complete = build(ds, work, tmp)
    if complete is None or read_state(work)[ds.name].rows == 0:
        _discard(work)
        return f"échec ({why}), réessayé au prochain lancement"
    _record(work, ds, now, complete)
    _swap(work, path)
    rebuilt.add(ds.name)
    return f"construit ({why})" if complete else f"construit en partie ({why}), complété demain"


def _tidy_into(ds: Dataset, path: Path, work: Path) -> str:
    """The rows `ds` already holds, rewritten in its builder's order on a copy
    swapped in: nothing is downloaded and its dates stay. A failure keeps the
    file as it was, slower to read and right all the same."""
    log.info("init %s : rangement des lignes (mêmes données, rien à télécharger)", ds.name)
    started = time.monotonic()
    _copy(path, work)
    try:
        _load(ds.script).tidy(work)
    except Exception as e:  # noqa: BLE001 — same contract as the builds
        log.warning("init %s : rangement en échec (%s: %s), base gardée telle quelle",
                    ds.name, type(e).__name__, e)
        _discard(work)
        return "rangement en échec, réessayé au prochain lancement"
    _swap(work, path)
    log.info("init %s : rangé en %.0f s", ds.name, time.monotonic() - started)
    return "rangé (mêmes données, lignes dans l'ordre des lectures)"


def backfill(*, refresh_distances: bool) -> dict[str, str]:
    """The cached ads' INSEE codes and distances: only those that have none
    (all distances again after a new stations and schools reference)."""
    from . import insee, proximity

    out = {}
    for name, step in (("insee", lambda: insee.backfill(limit=500_000)),
                       ("distances", lambda: proximity.backfill(
                           limit=500_000, refresh=refresh_distances))):
        try:
            out[name] = f"{step()['filled']} annonce(s) complétée(s)"
        except Exception as e:  # noqa: BLE001 — same contract as the builds
            out[name] = f"échec ({type(e).__name__}: {e})"
    return out


# ------------------------------------------------------------------ status

def status(path: Path) -> list[dict[str, Any]]:
    """What the file holds and how old it is, dataset by dataset."""
    states = read_state(path)
    out = []
    for ds in DATASETS:
        st = states[ds.name]
        due = refresh_after(ds, st)
        out.append({
            "name": ds.name, "label": ds.label, "rows": st.rows, "edition": st.edition,
            "built_at": st.built_at.isoformat() if st.built_at else None,
            "complete": st.complete,
            "refresh_after": due.isoformat() if due else None,
        })
    return out


def describe(row: dict[str, Any]) -> str:
    dated = f"données du {row['edition']}" if row["edition"] else "données non datées"
    built = f"construit le {row['built_at'][:10]}" if row["built_at"] else "jamais daté"
    partial = " (incomplet)" if not row["complete"] else ""
    after = f", à refaire après le {row['refresh_after']}" if row["refresh_after"] else ""
    return f"{row['label']:<22} {row['rows']:>12,} lignes  {dated}, {built}{partial}{after}"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="arpent-init", description="Les données de référence de dvf.duckdb : "
        "construites quand elles manquent, refaites quand elles ont passé leur âge.")
    ap.add_argument("--status", action="store_true",
                    help="dire ce que la base contient, sans rien construire")
    ap.add_argument("--refresh", action="store_true",
                    help="tout reconstruire maintenant (ARPENT_INIT_REFRESH=1)")
    args = ap.parse_args(argv)
    from . import logs

    logs.setup()
    path = _dvf_path()
    try:
        if not args.status and os.getenv("ARPENT_INIT") == "0":
            print("init : désactivée (ARPENT_INIT=0)")
            return 0
        if not args.status:
            refresh = args.refresh or os.getenv("ARPENT_INIT_REFRESH") == "1"
            for name, what in run(path, refresh=refresh).items():
                print(f"init {name} : {what}")
        print(f"base {path}")
        for row in status(path):
            print(describe(row))
    except Exception as e:  # noqa: BLE001 — the site starts whatever happened here
        print(f"init : interrompue ({type(e).__name__}: {e}), le site démarre quand même",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
