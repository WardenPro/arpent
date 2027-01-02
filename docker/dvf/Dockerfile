# Same Python base as deploy/Dockerfile (same digest).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# duckdb pulls a single wheel; no system libs needed.
# Same version as deploy/requirements.lock: both open dvf.duckdb. Dependabot does
# not follow this line; tests/test_config_files.py fails when the lock moves.
RUN pip install --no-cache-dir duckdb==2.0.0

WORKDIR /app
COPY build_dvf.py /app/build_dvf.py
# The name of each commune, for the sales, the grid and the sections.
COPY build_names.py /app/build_names.py
# H3 grid of the map (table dvf_h3), aggregated from the sales just ingested.
COPY build_h3.py /app/build_h3.py
# Cadastral sections: medians per section + Etalab outlines (~10 MB per department).
COPY build_sections.py /app/build_sections.py
# Stations (SNCF) and schools (Annuaire de l'éducation), ~4 MB of downloads.
COPY build_pois.py /app/build_pois.py
# Shops, health (INSEE BPE, ~170 MB) and stops (OpenStreetMap, one query per region).
COPY build_places.py /app/build_places.py
# Rents per commune (« Carte des loyers », data.gouv.fr), ~10 MB of downloads.
COPY build_rents.py /app/build_rents.py

# /data is the DB volume; /tmp/dvf and /tmp/cadastre are scratch for downloads.
VOLUME ["/data"]

# Defaults — overridable at `docker run` / compose time.
ENV DVF_YEARS=auto \
    DVF_DB_PATH=/data/dvf.duckdb \
    DVF_KEEP_CSV=0

ENTRYPOINT ["python", "-u", "/app/build_dvf.py"]
