"""Lot 11: what operating the site relies on — /metrics and JSON logs."""
from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from arpent import logs
from arpent.api import main, metrics

from .test_chat_rejoin import wait_for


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


# --- /metrics with several API processes (ARPENT_REDIS_URL) ----------------------------------

def _site(monkeypatch) -> TestClient:
    """One more API process: its own application, its own counters."""
    monkeypatch.setenv("ARPENT_METRICS", "1")
    return TestClient(main.create_app(), base_url="https://testserver")


def _layer(client: TestClient) -> metrics.Metrics:
    layer = client.app.middleware_stack
    while not isinstance(layer, metrics.Metrics):
        layer = layer.app
    return layer


def _registry(client: TestClient) -> metrics.Registry:
    return _layer(client).registry


def test_without_redis_each_process_counts_alone(monkeypatch):
    one, other = _site(monkeypatch), _site(monkeypatch)
    one.get("/healthz")
    assert 'route="/healthz",status="200"} 1' in one.get("/metrics").text
    assert "/healthz" not in other.get("/metrics").text


def test_with_redis_every_process_serves_the_sites_counters(shared_store, monkeypatch):
    one, other = _site(monkeypatch), _site(monkeypatch)
    one.get("/healthz")
    one.get("/healthz")
    other.get("/healthz")
    other.get("/api/v1/chats/" + "a" * 32)
    # A process adds its counts when it is scraped, or FLUSH_S after a request at
    # the latest: until then the others do not have them.
    assert 'route="/healthz",status="200"} 1' in other.get("/metrics").text
    for scraped in (one, other, one):  # whoever answers, and without counting twice
        text = scraped.get("/metrics").text
        assert 'arpent_http_requests_total{method="GET",route="/healthz",status="200"} 3' in text
        assert 'arpent_http_requests_total{method="GET",route="other",status="401"} 1' in text
        assert 'arpent_http_request_seconds_bucket{method="GET",route="/healthz",le="+Inf"} 3' in text
        assert 'arpent_http_request_seconds_bucket{method="GET",route="/healthz",le="30.0"} 3' in text
        assert 'arpent_http_request_seconds_count{method="GET",route="/healthz"} 3' in text
        assert 'arpent_http_request_seconds_count{method="GET",route="other"} 1' in text
    seconds = float(text.split('arpent_http_request_seconds_sum{method="GET",route="/healthz"} ')[1]
                    .split("\n")[0])
    assert 0 < seconds < 3
    # Sent, so no longer held: a process never adds the same request twice.
    assert _registry(one).requests == {} and _registry(one).counts == {}
    assert _registry(one).sums == {} and _registry(one).buckets == {}
    # Its own start, not another process's.
    assert f"arpent_process_start_time_seconds {_registry(one).started:.0f}" in one.get("/metrics").text
    assert shared_store.direct.hget(
        "arpent:metrics", '["requests", "GET", "/healthz", 200]') == "3"


def test_a_slow_route_keeps_its_histogram_in_the_shared_counters(shared_store, monkeypatch):
    client = _site(monkeypatch)
    client.get("/metrics")  # the application builds its layers at its first request
    _registry(client).observe("GET", "/slow", 200, 45.0)  # beyond the last bucket
    text = client.get("/metrics").text
    assert 'arpent_http_request_seconds_bucket{method="GET",route="/slow",le="30.0"} 0' in text
    assert 'arpent_http_request_seconds_bucket{method="GET",route="/slow",le="+Inf"} 1' in text
    assert 'arpent_http_request_seconds_sum{method="GET",route="/slow"} 45.000000' in text


def test_counts_reach_redis_by_themselves_within_the_flush_period(shared_store, monkeypatch):
    assert metrics.FLUSH_S == 5.0
    field = '["requests", "GET", "/healthz", 200]'
    # Not at each request: under a period that no slow machine outlasts.
    monkeypatch.setattr(metrics, "FLUSH_S", 3600.0)
    with _site(monkeypatch) as client:  # one event loop, as a serving process has
        client.get("/healthz")
        client.get("/healthz")
        assert shared_store.direct.hget("arpent:metrics", field) is None
    monkeypatch.setattr(metrics, "FLUSH_S", 0.05)
    with _site(monkeypatch) as client:
        client.get("/healthz")
        client.get("/healthz")
        wait_for(lambda: shared_store.direct.hget("arpent:metrics", field) == "2")
        client.get("/healthz")  # and again: the timer is set anew
        wait_for(lambda: shared_store.direct.hget("arpent:metrics", field) == "3")


async def test_a_flush_that_is_done_leaves_the_set_that_kept_its_task(shared_store):
    layer = metrics.Metrics(app=None)
    layer.registry.observe("GET", "/a", 200, 0.1)
    layer._later()  # what the timer calls
    (task,) = layer._flushing  # kept while it runs
    assert await task is True
    assert layer._flushing == set()  # or one task per period, for the life of the process


def test_counts_given_back_are_added_to_those_counted_meanwhile():
    """What `_flush` does when Redis did not take them: requests went on being
    counted while it was asked."""
    registry = metrics.Registry()
    registry.observe("GET", "/a", 200, 0.2)
    taken = registry.take()
    registry.observe("GET", "/a", 200, 0.2)
    registry.absorb(taken)
    assert registry.requests == {("GET", "/a", 200): 2} and registry.counts == {("GET", "/a"): 2}
    assert registry.sums[("GET", "/a")] == pytest.approx(0.4)
    assert registry.buckets[("GET", "/a")] == [0, 0, 0, 2, 2, 2, 2, 2, 2, 2]


def test_without_redis_no_flush_is_planned(monkeypatch):
    with _site(monkeypatch) as client:
        client.get("/healthz")
        assert _layer(client)._timer is None


def test_one_flush_is_planned_for_the_requests_of_a_period(shared_store, monkeypatch):
    monkeypatch.setattr(metrics, "FLUSH_S", 3600.0)
    with _site(monkeypatch) as client:
        client.get("/healthz")
        planned = _layer(client)._timer
        assert planned is not None
        client.get("/healthz")
        assert _layer(client)._timer is planned  # not one more timer per request


def test_redis_down_refuses_the_scrape_and_loses_no_count(shared_store, monkeypatch, caplog):
    client = _site(monkeypatch)
    client.get("/healthz")
    shared_store.down()
    monkeypatch.setenv("ARPENT_REDIS_URL", "redis://:s3cret-pass@127.0.0.1:1/0")
    with caplog.at_level(logging.WARNING):
        r = client.get("/metrics")
    assert r.status_code == 503 and r.headers["content-type"].startswith("text/plain")
    assert r.text == "# the shared counters (Redis) did not answer\n"
    assert [rec.getMessage() for rec in caplog.records] == [
        "metrics: Redis did not answer (ConnectionError), counts kept in the process"]
    assert "s3cret-pass" not in caplog.text
    assert _registry(client).requests == {("GET", "/healthz", 200): 1}
    shared_store.up()
    client.get("/healthz")
    assert 'route="/healthz",status="200"} 2' in client.get("/metrics").text


def test_redis_lost_between_the_flush_and_the_read_refuses_the_scrape(shared_store, monkeypatch, caplog):
    client = _site(monkeypatch)  # nothing counted yet: nothing to send, only to read
    shared_store.down()
    with caplog.at_level(logging.WARNING):
        assert client.get("/metrics").status_code == 503
    assert [rec.getMessage() for rec in caplog.records] == [
        "metrics: Redis did not answer (ConnectionError), scrape refused"]


def test_a_registry_gives_its_counts_once_and_takes_them_back(monkeypatch):
    registry = metrics.Registry()
    registry.observe("GET", "/a", 200, 0.2)
    registry.observe("GET", "/a", 500, 0.02)
    before = registry.render()
    taken = registry.take()
    assert taken['["requests", "GET", "/a", 200]'] == 1 and taken['["count", "GET", "/a"]'] == 2
    assert taken['["sum", "GET", "/a"]'] == pytest.approx(0.22)
    assert [taken[f'["bucket", "GET", "/a", {i}]'] for i in range(len(metrics.BUCKETS))] == [
        0, 1, 1, 2, 2, 2, 2, 2, 2, 2]
    assert registry.take() == {}
    registry.absorb(taken)
    registry.absorb({})
    assert registry.render() == before
    registry.absorb({k: str(v) for k, v in taken.items()})  # as Redis returns them
    assert 'route="/a",status="200"} 2' in registry.render()
    assert 'arpent_http_request_seconds_sum{method="GET",route="/a"} 0.440000' in registry.render()
