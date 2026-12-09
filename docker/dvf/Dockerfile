FROM python:3.12-slim

# duckdb pulls a single wheel; no system libs needed.
RUN pip install --no-cache-dir duckdb==1.1.3

WORKDIR /app
COPY build_dvf.py /app/build_dvf.py

# /data is the DB volume; /tmp/dvf is scratch for csv.gz downloads.
VOLUME ["/data"]

# Defaults — overridable at `docker run` / compose time.
ENV DVF_YEARS=2023,2024,2025 \
    DVF_DB_PATH=/data/dvf.duckdb \
    DVF_KEEP_CSV=0

ENTRYPOINT ["python", "-u", "/app/build_dvf.py"]
