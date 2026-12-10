"""Arpent: real-estate and car listings, compared with the market."""
from .paths import adopt_legacy_env

# An install from before the rename still has LBC_* variables: read them as
# ARPENT_* before any module looks at the environment.
adopt_legacy_env()
