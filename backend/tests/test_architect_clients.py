"""Tests for GET /api/architects/{id} reverse-map `clients` field."""
import os
import requests
import pytest

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL") or open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split("\n")[0].strip()
BASE_URL = BASE_URL.rstrip("/")

TANAY_ID = "4703344f-8b4d-409e-90b1-6bdb8b543e86"


@pytest.fixture(scope="module")
def client():
    s = requests.Session()
    r = s.post(f"{BASE_URL}/api/auth/login", json={"username": "rutvij0213", "password": "Rutvij4141*"})
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    data = r.json()
    tok = data.get("access_token") or data.get("token")
    if tok:
        s.headers.update({"Authorization": f"Bearer {tok}"})
    return s


def test_tanay_has_16_clients_with_valid_totals(client):
    r = client.get(f"{BASE_URL}/api/architects/{TANAY_ID}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "clients" in body
    clients = body["clients"]
    assert isinstance(clients, list)
    assert len(clients) == 16, f"expected 16 clients, got {len(clients)}"

    # Verify each entry structure & totals math
    projects = body["projects"]
    audits = body["audits"]
    for entry in clients:
        for k in ("id", "name", "phone", "email", "company", "project_count", "audit_count",
                  "quoted_total", "received_total", "outstanding_total"):
            assert k in entry, f"missing key {k}"
        assert entry["project_count"] >= 1 or entry["audit_count"] >= 1
        # Reconcile totals
        cid = entry["id"]
        exp_q = sum(p.get("quoted_amount", 0) for p in projects if p.get("client_id") == cid) + \
                sum(a.get("total_amount", 0) for a in audits if a.get("client_id") == cid)
        exp_r = sum(p.get("received_amount", 0) for p in projects if p.get("client_id") == cid) + \
                sum(a.get("received_amount", 0) for a in audits if a.get("client_id") == cid)
        assert round(entry["quoted_total"], 2) == round(exp_q, 2), f"quoted mismatch for {cid}"
        assert round(entry["received_total"], 2) == round(exp_r, 2), f"received mismatch for {cid}"
        assert round(entry["outstanding_total"], 2) == round(exp_q - exp_r, 2)

    # Sorted by name (case-insensitive)
    names = [(c["name"] or "").lower() for c in clients]
    assert names == sorted(names), "clients not sorted by name"

    # Dedup: no duplicate client ids
    ids = [c["id"] for c in clients]
    assert len(ids) == len(set(ids)), "duplicate client ids found"


def test_regression_response_keys(client):
    r = client.get(f"{BASE_URL}/api/architects/{TANAY_ID}")
    assert r.status_code == 200
    body = r.json()
    for k in ("architect", "projects", "audits", "documents", "stats", "clients"):
        assert k in body, f"missing key: {k}"


def test_dedup_client_appearing_in_multiple_projects(client):
    """Ensure a client with multiple projects is aggregated to one row."""
    r = client.get(f"{BASE_URL}/api/architects/{TANAY_ID}")
    body = r.json()
    projects = body["projects"]
    # Count projects per client_id
    from collections import Counter
    counts = Counter(p["client_id"] for p in projects if p.get("client_id"))
    multi = [cid for cid, n in counts.items() if n > 1]
    if not multi:
        pytest.skip("no client with multiple projects for this architect")
    for cid in multi:
        entries = [c for c in body["clients"] if c["id"] == cid]
        assert len(entries) == 1
        assert entries[0]["project_count"] == counts[cid]


def test_architect_with_no_projects_returns_empty_clients(client):
    """Find or create an architect with no projects and confirm clients: []."""
    r = client.get(f"{BASE_URL}/api/architects?limit=200")
    assert r.status_code == 200
    body = r.json()
    items = body if isinstance(body, list) else body.get("data", [])
    # Try each until we find one whose detail has no projects
    found = False
    for a in items:
        d = client.get(f"{BASE_URL}/api/architects/{a['id']}")
        if d.status_code != 200:
            continue
        db = d.json()
        if not db["projects"] and not db["audits"]:
            assert db["clients"] == []
            found = True
            break
    if not found:
        # Create a temp architect
        payload = {"name": "TEST_ZeroProjArch", "phone": "0000000000"}
        c = client.post(f"{BASE_URL}/api/architects", json=payload)
        assert c.status_code in (200, 201), c.text
        aid = c.json().get("id")
        try:
            d = client.get(f"{BASE_URL}/api/architects/{aid}")
            assert d.status_code == 200
            assert d.json()["clients"] == []
        finally:
            client.delete(f"{BASE_URL}/api/architects/{aid}")
