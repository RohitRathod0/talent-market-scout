import json
from pathlib import Path

import httpx
import pytest
import respx

from scout.tools import adzuna
from scout.tools.adzuna import AdzunaAuthError, AdzunaClient, normalise, search_jobs

FIXTURES = Path(__file__).parent / "fixtures"
PAGE = json.loads((FIXTURES / "adzuna_page.json").read_text(encoding="utf-8"))
URL = "https://api.adzuna.com/v1/api/jobs/in/search/1"


@pytest.fixture
def client(tmp_path):
    sleeps: list[float] = []
    c = AdzunaClient("id", "key", cache_enabled=False, cache_dir=tmp_path / "cache", sleep=sleeps.append)
    c.sleeps = sleeps
    adzuna.set_client(c)
    yield c
    adzuna.set_client(None)


def _call_tool(**kw):
    args = dict(title="data analyst", where="Bangalore", country_code="in") | kw
    msg = search_jobs.invoke({"type": "tool_call", "id": "call_1", "name": "search_jobs", "args": args})
    return msg


def test_normalise_fields():
    p = normalise(PAGE["results"][0], query_title="data analyst")
    assert p.id == "4901234567"
    assert p.company == "Acme Analytics Pvt Ltd"
    assert p.location == "Bangalore, Karnataka"
    assert p.created.year == 2026
    assert p.salary_min == 600000 and p.salary_max == 900000
    assert p.salary_is_predicted is False
    assert p.category == "IT Jobs"
    assert p.url.startswith("https://")
    assert p.query_title == "data analyst"
    assert normalise(PAGE["results"][1]).salary_is_predicted is True
    missing = normalise(PAGE["results"][2])
    assert missing.company is None and missing.salary_min is None


@respx.mock
def test_artifact_vs_content_split(client):
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=PAGE))
    msg = _call_tool()
    assert route.called
    params = route.calls[0].request.url.params
    assert params["what"] == "data analyst" and params["where"] == "Bangalore"
    assert params["results_per_page"] == "50" and params["sort_by"] == "date"
    assert "1234 total available" in msg.content and "3 returned" in msg.content
    assert "We are hiring" not in msg.content  # descriptions stay out of the model's context
    assert len(msg.artifact) == 3 and msg.artifact[0]["id"] == "4901234567"


@respx.mock
def test_429_then_200_is_retried(client):
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json=PAGE)]
    )
    content, postings = adzuna.run_search("data analyst", "Bangalore", "in")
    assert route.call_count == 2
    assert len(postings) == 3
    assert 2.0 in client.sleeps  # Retry-After honoured


@respx.mock
def test_timeouts_return_error_string(client):
    route = respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    msg = _call_tool()
    assert route.call_count == 5  # 1 try + 4 retries
    assert msg.content.startswith("ERROR:")
    assert msg.artifact == []


@respx.mock
def test_server_errors_exhaust_then_error_string(client):
    respx.get(URL).mock(return_value=httpx.Response(503))
    content, postings = adzuna.run_search("x", "", "in")
    assert content.startswith("ERROR:") and postings == []


@respx.mock
def test_401_raises_auth_error(client):
    respx.get(URL).mock(return_value=httpx.Response(401))
    with pytest.raises(AdzunaAuthError):
        client.search(country="in", what="data analyst")
    with pytest.raises(AdzunaAuthError):
        adzuna.run_search("data analyst", "", "in")


def test_missing_keys_raise_auth_error(tmp_path):
    c = AdzunaClient("", "", cache_dir=tmp_path)
    with pytest.raises(AdzunaAuthError):
        c.search(country="in", what="x")


@respx.mock
def test_cache_hits_on_second_call(client):
    client.cache_enabled = True
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=PAGE))
    a = client.search(country="in", what="data analyst", where="Bangalore")
    b = client.search(country="in", what="data analyst", where="Bangalore")
    assert a == b
    assert route.call_count == 1
    assert client.calls_made == 1
    cached = list(client.cache_dir.glob("*.json"))
    assert len(cached) == 1
    assert "key" not in cached[0].name


@respx.mock
def test_parallel_tool_calls_share_one_client_and_are_throttled(monkeypatch, tmp_path):
    """Five parallel search_jobs calls (as ToolNode runs them) build one client and leave >= the
    minimum interval between real HTTP requests."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from scout import config

    interval = 0.2
    monkeypatch.setattr(config, "MIN_REQUEST_INTERVAL_S", interval)
    settings = config.Settings(_env_file=None, adzuna_app_id="id", adzuna_app_key="key", adzuna_cache=False)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    adzuna.set_client(None)
    adzuna.THROTTLE.last_request_time = 0.0
    adzuna.THROTTLE.releases.clear()

    created = []
    real_init = AdzunaClient.__init__

    def slow_init(self, *a, **kw):
        time.sleep(0.05)  # widen the race window: without the lock several threads would build clients
        real_init(self, *a, **kw)
        created.append(self)

    monkeypatch.setattr(AdzunaClient, "__init__", slow_init)
    stamps: list[float] = []

    def respond(request):
        stamps.append(time.perf_counter())
        return httpx.Response(200, json=PAGE)

    respx.get(url__startswith="https://api.adzuna.com/").mock(side_effect=respond)
    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            msgs = list(pool.map(lambda pg: _call_tool(page=pg), range(1, 6)))
    finally:
        adzuna.set_client(None)

    assert len(created) == 1
    assert all(len(m.artifact) == 3 for m in msgs)
    assert len(stamps) == 5  # five real HTTP requests
    # The guarantee is on when requests are released to the network (measured with perf_counter):
    releases = list(adzuna.THROTTLE.releases)
    gaps = [b - a for a, b in zip(releases, releases[1:], strict=False)]
    assert len(releases) == 5
    assert min(gaps) >= interval, gaps


@respx.mock
def test_what_exclude_is_never_sent(client):
    import inspect

    route = respx.get(URL).mock(return_value=httpx.Response(200, json=PAGE))
    _call_tool()
    assert "what_exclude" not in route.calls[0].request.url.params
    assert "exclude" not in search_jobs.args
    assert "what_exclude" not in inspect.signature(AdzunaClient.search).parameters


def test_posting_urls_drop_tracking_params_with_app_id():
    from scout.tools.adzuna import clean_url

    url = "https://www.adzuna.in/details/6002220974?utm_medium=api&utm_source=myappid123"
    assert clean_url(url) == "https://www.adzuna.in/details/6002220974"
    assert clean_url("https://x.test/a?id=5&utm_source=k&se=2") == "https://x.test/a?id=5&se=2"
    assert clean_url("") == ""
    p = normalise(PAGE["results"][0] | {"redirect_url": url})
    assert "myappid123" not in p.url and p.url.endswith("/6002220974")


@respx.mock
def test_read_only_cache_dir_disables_cache_without_failing(client, monkeypatch, tmp_path):
    """Hosted filesystems can be read-only: the search must still succeed and caching switch off."""
    client.cache_enabled = True

    def read_only(*a, **k):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(Path, "write_text", read_only)
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=PAGE))
    a = client.search(country="in", what="data analyst", where="Bangalore")
    b = client.search(country="in", what="data analyst", where="Bangalore")
    assert a == b == PAGE
    assert client.cache_enabled is False
    assert route.call_count == 2  # no cache, but no crash either


@respx.mock
def test_cache_dir_that_cannot_be_created_disables_cache(client, tmp_path):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    client.cache_enabled = True
    client.cache_dir = blocker / "cache"  # mkdir under a file fails with an OSError
    respx.get(URL).mock(return_value=httpx.Response(200, json=PAGE))
    assert client.search(country="in", what="data analyst", where="Bangalore") == PAGE
    assert client.cache_enabled is False
