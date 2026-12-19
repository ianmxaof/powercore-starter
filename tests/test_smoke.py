"""End-to-end smoke: daemon routes, local-only gate, secrets round-trip, Vincent with no entitlements."""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDMAN_PREFIX, credman_targets

FAKE_KEY = "sk-or-v1-" + "0123456789abcdef" * 4


@pytest.fixture(scope="module")
def client():
    from daemon.app import app

    with TestClient(app, base_url="http://127.0.0.1:18899") as c:
        yield c


@pytest.fixture
def stored_key(client):
    r = client.post(
        "/v1/secrets/capture",
        json={"value": FAKE_KEY, "key": "OPENROUTER_API_KEY", "project": "default"},
    )
    assert r.status_code == 200, r.text
    sid = r.json().get("id") or r.json().get("secret", {}).get("id")
    if not sid:
        sid = next(s["id"] for s in client.get("/v1/secrets").json()["secrets"] if s["key_name"] == "OPENROUTER_API_KEY")
    yield sid
    client.delete(f"/v1/secrets/{sid}")


def test_health_uses_temp_home(client, home):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert os.path.normcase(r.json()["home"]) == os.path.normcase(str(home.resolve()))


@pytest.mark.parametrize(
    "headers",
    [{"host": "vault.example.com"}, {"host": "127.0.0.1", "cf-ray": "abc"}, {"host": "x.trycloudflare.com"}],
)
def test_remote_requests_are_refused(client, headers):
    r = client.get("/v1/secrets", headers=headers)
    assert r.status_code == 403
    assert r.json() == {"error": "local_only"}


def test_secret_round_trip_uses_throwaway_credman_prefix(client, stored_key):
    names = [s["key_name"] for s in client.get("/v1/secrets").json()["secrets"]]
    assert "OPENROUTER_API_KEY" in names
    r = client.post(f"/v1/secrets/{stored_key}/reveal")
    assert r.status_code == 200
    assert FAKE_KEY in json.dumps(r.json())
    if os.name == "nt":
        assert f"{CREDMAN_PREFIX}/default/OPENROUTER_API_KEY" in credman_targets()


def test_delete_removes_credman_entry(client):
    r = client.post("/v1/secrets/capture", json={"value": FAKE_KEY, "key": "TEMP_DELETE_ME_API_KEY"})
    assert r.status_code == 200, r.text
    sid = next(s["id"] for s in client.get("/v1/secrets").json()["secrets"] if s["key_name"] == "TEMP_DELETE_ME_API_KEY")
    assert client.delete(f"/v1/secrets/{sid}").status_code == 200
    assert f"{CREDMAN_PREFIX}/default/TEMP_DELETE_ME_API_KEY" not in credman_targets()


def _plaintext_hits(root, value: str) -> list[str]:
    needles = (value.encode("utf-8"), value.encode("utf-16-le"))
    return [
        str(p) for p in root.rglob("*")
        if p.is_file() and any(n in p.read_bytes() for n in needles)
    ]


def test_saved_secret_is_never_plaintext_on_disk(client, stored_key, home):
    assert client.post(f"/v1/secrets/{stored_key}/reveal").status_code == 200
    assert _plaintext_hits(home, FAKE_KEY) == []


@pytest.mark.skipif(os.name != "nt", reason="Credential Manager / DPAPI are Windows-only")
def test_oversized_secret_is_sealed_with_dpapi(home):
    from vault import credman

    big = "-----BEGIN TEST BLOB-----" + "q" * 4000
    assert credman.put_secret("default", "BIG_TEST_BLOB", big)
    try:
        assert credman.get_secret("default", "BIG_TEST_BLOB") == big
        sealed = list((home).rglob("*.dpapi"))
        assert sealed, "oversized value should land in a sealed file"
        assert _plaintext_hits(home, big[:64]) == []
    finally:
        assert credman.delete_secret("default", "BIG_TEST_BLOB")
    assert credman.get_secret("default", "BIG_TEST_BLOB") is None
    assert not list(home.rglob("*.dpapi"))


def test_no_entitlements_needed(client):
    from vault.entitlements import load_entitlements

    assert set(load_entitlements().list_owned()) <= {"vault"}  # the free Vault itself only
    assert os.environ.get("POWERCORE_ENTITLEMENT_DEV") is None
    r = client.get("/v1/rotator/entitlement")
    assert r.status_code == 200
    assert r.json()["owned"] is True


def test_vincent_single_with_stub_model(stored_key):
    from vault import quickask

    seen = {}

    def complete(provider, model_id, api_key, messages, system):
        seen.update(provider=provider, key=api_key)
        return "hello from stub"

    out = quickask.ask_single([{"role": "user", "content": "hi"}], provider="openrouter", complete=complete)
    assert out["ok"] is True, out
    assert out["content"] == "hello from stub"
    assert seen == {"provider": "openrouter", "key": FAKE_KEY}


def test_vincent_auto_fails_over_with_stub(stored_key, client):
    r = client.post(
        "/v1/secrets/capture",
        json={"value": "gsk_" + "a1b2c3d4" * 6, "key": "GROQ_API_KEY"},
    )
    assert r.status_code == 200, r.text
    from vault.rotator.ask import ask

    calls = []

    def complete(provider, model_id, api_key, messages, system):
        calls.append(provider)
        if len(calls) == 1:
            raise RuntimeError("HTTP 429 rate limited")
        return f"answer via {provider}"

    try:
        out = ask([{"role": "user", "content": "hi"}], route_override={"route_mode": "auto"}, complete=complete)
        assert out["ok"] is True, out
        assert len(calls) >= 2 and calls[0] != calls[-1]
    finally:
        sid = next(s["id"] for s in client.get("/v1/secrets").json()["secrets"] if s["key_name"] == "GROQ_API_KEY")
        client.delete(f"/v1/secrets/{sid}")


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/v1/rotator/stats"),
        ("POST", "/v1/rotator/probe"),
        ("POST", "/v1/chat/completions"),
        ("GET", "/v1/models"),
        ("GET", "/mcp"),
        ("GET", "/v1/feeds/entitlement"),
        ("GET", "/v1/sponsor-links"),
    ],
)
def test_paid_and_private_routes_absent(client, method, path):
    assert client.request(method, path).status_code in (404, 405)


def test_products_shelf_offline_from_fixture(client, tmp_path, monkeypatch):
    catalog = [
        {"id": "rotator", "slug": "rotator", "name": "Rotator", "active": True},
        {"id": "threat-monitor", "slug": "threat-monitor", "name": "Threat Monitor", "active": True},
    ]
    f = tmp_path / "products.json"
    f.write_text(json.dumps(catalog), encoding="utf-8")
    monkeypatch.setenv("POWERCORE_STORE_CATALOG_FILE", str(f))
    monkeypatch.setenv("POWERCORE_STORE_CATALOG_CACHE", str(tmp_path / "cache.json"))
    r = client.get("/v1/products/shelf")
    assert r.status_code == 200
    blob = json.dumps(r.json())
    assert "threat-monitor" in blob
    assert "powercore.app/products/view/?slug=rotator" in blob
