"""Tests for GET /api/clients/{id} architects field (Client Detail Merge)"""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    # Fallback to reading frontend/.env
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("REACT_APP_BACKEND_URL="):
                BASE_URL = line.split("=", 1)[1].strip().rstrip("/")

BYGGING_ID = "fc9029e0-805d-4023-ae11-03057dc65fe4"


@pytest.fixture(scope="module")
def token():
    r = requests.post(
        f"{BASE_URL}/api/auth/login",
        json={"username": "rutvij0213", "password": "Rutvij4141*"},
        timeout=15,
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture(scope="module")
def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_bygging_client_has_tanay_mehta_architect(headers):
    r = requests.get(f"{BASE_URL}/api/clients/{BYGGING_ID}", headers=headers, timeout=15)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "architects" in data, "architects key missing"
    architects = data["architects"]
    assert isinstance(architects, list)
    tanay = next((a for a in architects if "tanay" in (a.get("name") or "").lower()), None)
    assert tanay is not None, f"Tanay Mehta not found. architects={architects}"
    assert tanay.get("project_count", 0) >= 1
    assert "id" in tanay and "phone" in tanay and "email" in tanay
    assert "company" in tanay and "audit_count" in tanay


def test_client_detail_preserves_existing_fields(headers):
    r = requests.get(f"{BASE_URL}/api/clients/{BYGGING_ID}", headers=headers, timeout=15)
    assert r.status_code == 200
    data = r.json()
    for key in ("client", "projects", "audits", "documents", "stats", "architects"):
        assert key in data, f"missing {key}"
    stats = data["stats"]
    for k in ("total_projects", "total_audits", "total_documents", "total_quoted",
              "total_received", "total_outstanding", "outstanding_count", "settled_count"):
        assert k in stats


def test_client_with_no_projects_returns_empty_architects(headers):
    # Find a client named 'sdd' or any with no projects
    r = requests.get(f"{BASE_URL}/api/clients", headers=headers, timeout=15)
    assert r.status_code == 200
    clients = r.json()
    target = None
    for c in clients:
        if (c.get("name") or "").strip().lower() == "sdd":
            target = c
            break
    if not target:
        # fallback: find one with no projects
        for c in clients:
            rr = requests.get(f"{BASE_URL}/api/clients/{c['id']}", headers=headers, timeout=15)
            if rr.status_code == 200 and not rr.json().get("projects") and not rr.json().get("audits"):
                target = c
                break
    if not target:
        pytest.skip("No client without projects/audits available for testing")
    rr = requests.get(f"{BASE_URL}/api/clients/{target['id']}", headers=headers, timeout=15)
    assert rr.status_code == 200
    d = rr.json()
    assert d.get("architects") == []


def test_architects_are_deduplicated(headers):
    """For every client, ensure no architect id appears more than once in the architects list."""
    r = requests.get(f"{BASE_URL}/api/clients", headers=headers, timeout=15)
    assert r.status_code == 200
    clients = r.json()[:10]  # sample first 10
    for c in clients:
        rr = requests.get(f"{BASE_URL}/api/clients/{c['id']}", headers=headers, timeout=15)
        if rr.status_code != 200:
            continue
        arch_list = rr.json().get("architects", [])
        ids = [a["id"] for a in arch_list]
        assert len(ids) == len(set(ids)), f"Duplicate architects for client {c['id']}: {ids}"
        for a in arch_list:
            assert a["project_count"] >= 0
            assert a["audit_count"] >= 0
            # Must appear in at least one
            assert a["project_count"] + a["audit_count"] >= 1
