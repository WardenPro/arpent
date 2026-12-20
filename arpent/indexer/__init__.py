"""Bulk area indexing — see `area.py`.

The names below are imported on first use, not here: `python -m arpent.indexer`
runs this file before `__main__.py`, and `area` pulls in the modules that read
their settings (ARPENT_CACHE_DB, the BrightData prices…) at import. `__main__`
must load `.env` first.
"""
__all__ = ["Band", "Sweeper", "sweep", "PAGE_SIZE", "DEPTH_CAP"]


def __getattr__(name: str):
    if name in __all__:
        from . import area

        return getattr(area, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
