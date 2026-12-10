"""REST API tests (FastAPI TestClient on the throw-away test database)."""
import pytest
from fastapi.testclient import TestClient

import api.main as api_main


@pytest.fixture()
def client(seeded_engine, monkeypatch):
    monkeypatch.setattr(api_main, "get_engine", lambda: seeded_engine)
    return TestClient(api_main.app)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_latest_returns_latest_snapshot_only(client):
    data = client.get("/products/latest").json()
    assert len(data) == 4                       # day 2 has 4 products
    assert {"product_name", "category", "price", "rating", "availability"} <= set(data[0])


def test_latest_limit_is_respected_and_validated(client):
    assert len(client.get("/products/latest?limit=2").json()) == 2
    assert client.get("/products/latest?limit=0").status_code == 422


def test_price_changes_endpoint(client):
    data = client.get("/products/price-changes").json()
    assert [d["product_name"] for d in data] == ["Book A"]


def test_new_and_removed_endpoints(client):
    assert [d["product_name"] for d in client.get("/products/new").json()] == ["Book E"]
    assert [d["product_name"] for d in client.get("/products/removed").json()] == ["Book C"]


def test_swagger_is_available(client):
    assert client.get("/docs").status_code == 200
    assert "/products/latest" in client.get("/openapi.json").json()["paths"]


def test_source_filter_and_sources_endpoint(client):
    assert client.get("/products/latest?source_id=999").json() == []          # no product has that source
    assert client.get("/products/price-changes?source_id=999").json() == []
    assert client.get("/products/latest?source_id=0").status_code == 422
    assert isinstance(client.get("/sources").json(), list)
    # without the filter everything is still returned
    assert len(client.get("/products/latest").json()) == 4
