"""Lot 11: what operating the site relies on — /metrics and JSON logs."""
from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient

from arpent import logs
from arpent.api import main


def test_metrics_are_off_by_default(monkeypatch):
    monkeypatch.delenv("ARPENT_METRICS", raising=False)
    # Not served: it falls to the fail-closed SPA/auth layers instead.
    body = TestClient(main.create_app()).get("/metrics").text
    assert "arpent_http_requests_total" not in body


def test_metrics_count_by_route_template(monkeypatch):
    monkeypatch.setenv("ARPENT_METRICS", "1")
    c = TestClient(main.create_app(), base_url="https://testserver")
    assert c.get("/healthz").status_code == 200
    assert c.get("/api/v1/chats/" + "a" * 32).status_code == 401  # refused, still counted
    c.get("/api/v1/chats/" + "b" * 32)
    r = c.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    text = r.text
    assert 'arpent_http_requests_total{method="GET",route="/healthz",status="200"} 1' in text
    # The session check answers before routing: the raw ids never become labels.
    assert "a" * 32 not in text and "b" * 32 not in text
    assert 'route="other",status="401"} 2' in text
    assert 'arpent_http_request_seconds_bucket{method="GET",route="/healthz",le="+Inf"} 1' in text
    assert "arpent_process_start_time_seconds" in text


def test_json_logs(monkeypatch, capsys):
    monkeypatch.setenv("ARPENT_LOG_FORMAT", "json")
    logs.setup("info")
    try:
        raise ValueError("boom")
    except ValueError:
        logging.getLogger("arpent.test").exception("échec %s", "net")
    line = capsys.readouterr().err.strip().splitlines()[-1]
    entry = json.loads(line)
    assert entry["level"] == "error" and entry["logger"] == "arpent.test"
    assert entry["msg"] == "échec net" and "ValueError: boom" in entry["exc"]


def test_text_logs_by_default(monkeypatch, capsys):
    monkeypatch.delenv("ARPENT_LOG_FORMAT", raising=False)
    logs.setup()
    logging.getLogger("arpent.test").warning("lisible")
    assert capsys.readouterr().err.strip().endswith("WARNING arpent.test: lisible")
