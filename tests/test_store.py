"""Preferences persist across runs and processes via the SQLite store."""

import pytest
from langgraph.store.sqlite import SqliteStore

from scout import cli
from scout.graph import get_store
from scout.nodes.memory import namespace
from scout.schemas import HiringRequest
from test_graph_e2e import new_graph, posting, world  # noqa: F401 - world is a fixture


@pytest.fixture
def usd_aware(world):  # noqa: F811
    primary, board, calls = world
    inner = primary.responders["HiringRequest"]

    def parse(messages):
        req = inner(messages)
        if "in USD" in str(messages[-1].content):
            req.currency = "USD"
        return req

    primary.respond(HiringRequest, parse)
    board[("Data Analyst", "Bangalore")] = [posting(i) for i in range(40)]
    return primary


def test_currency_preference_survives_a_new_process(usd_aware, tmp_path):
    path = str(tmp_path / "store.sqlite")

    store1 = get_store(path)
    assert isinstance(store1, SqliteStore)
    first = cli.run("Data Analyst, Bangalore in USD", user_id="rohit", graph=new_graph(store1))
    assert first["brief"].recommendations.salary_band.currency == "USD"
    assert not any("saved preferences" in a for a in first["brief"].run_notes.assumptions)
    store1.conn.close()

    store2 = get_store(path)  # a fresh connection, as a new CLI process would open
    assert store2.get(namespace("rohit"), "default").value["currency"] == "USD"
    second = cli.run("Data Analyst, Bangalore", user_id="rohit", graph=new_graph(store2))
    assert second["brief"].recommendations.salary_band.currency == "USD"
    assert "Currency USD taken from your saved preferences." in second["brief"].run_notes.assumptions

    other = cli.run("Data Analyst, Bangalore", user_id="someone-else", graph=new_graph(store2))
    assert other["brief"].recommendations.salary_band.currency == "INR"
    store2.conn.close()
