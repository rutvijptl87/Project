"""
Iteration 20 — Without-Bill Receipt ↔ Project sync + Monthly Statement de-dup + Architect option
Covers: create/update/delete receipt with project_id → project.received_amount sync,
project switch reversal, mirror-payment de-dup in monthly statement, receipt without project.
"""
import os
import uuid
import pytest
import requests
from datetime import datetime

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://beginner-coder-hub-2.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_USER = "rutvij0213"
ADMIN_PASS = "Rutvij4141*"


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture(scope="module")
def hdr(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def two_projects(hdr):
    """Create two throwaway projects for isolation."""
    tag = uuid.uuid4().hex[:6].upper()
    ids = []
    for i in (1, 2):
        payload = {
            "name": f"TEST_RCP_P{i}_{tag}",
            "location": "Test",
            "quoted_amount": 100000,
        }
        r = requests.post(f"{API}/projects", json=payload, headers=hdr, timeout=30)
        assert r.status_code in (200, 201), r.text
        ids.append(r.json()["id"])
    yield ids
    # cleanup
    for pid in ids:
        requests.delete(f"{API}/projects/{pid}", headers=hdr, timeout=30)


def _get_project(hdr, pid):
    r = requests.get(f"{API}/projects/{pid}", headers=hdr, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def _received(proj):
    return float(proj.get("received_amount") or 0)


def test_create_receipt_syncs_project_received(hdr, two_projects):
    p1 = two_projects[0]
    before = _received(_get_project(hdr, p1))
    payload = {
        "date": "2026-02-05",
        "amount": 7500,
        "mode": "bank",
        "project_id": p1,
        "description": "TEST create sync",
    }
    r = requests.post(f"{API}/receipts", json=payload, headers=hdr, timeout=30)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    after = _received(_get_project(hdr, p1))
    assert abs(after - (before + 7500)) < 0.01, f"expected +7500 got {after-before}"

    # mirror payment must exist (identifiable via invoice_no = receipt_no OR by matching amount)
    rn = r.json()["receipt_no"]
    pays = requests.get(f"{API}/payments", params={"project_id": p1}, headers=hdr, timeout=30)
    assert pays.status_code == 200
    assert any(p.get("invoice_no") == rn for p in pays.json()), "mirror payment missing"

    # ---- PUT change amount 7500 -> 3000 ----
    payload2 = dict(payload, amount=3000, description="TEST update sync")
    r2 = requests.put(f"{API}/receipts/{rid}", json=payload2, headers=hdr, timeout=30)
    assert r2.status_code == 200, r2.text
    after2 = _received(_get_project(hdr, p1))
    assert abs(after2 - (before + 3000)) < 0.01, f"expected before+3000 got {after2}"
    # only one mirror row
    pays2 = requests.get(f"{API}/payments", params={"project_id": p1}, headers=hdr, timeout=30).json()
    mirrors = [p for p in pays2 if p.get("invoice_no") == rn]
    assert len(mirrors) == 1, f"expected 1 mirror row, got {len(mirrors)}"
    assert abs(float(mirrors[0]["amount"]) - 3000) < 0.01

    # ---- PUT swap project A -> B ----
    p2 = two_projects[1]
    before_p2 = _received(_get_project(hdr, p2))
    payload3 = dict(payload2, project_id=p2)
    r3 = requests.put(f"{API}/receipts/{rid}", json=payload3, headers=hdr, timeout=30)
    assert r3.status_code == 200, r3.text
    a1 = _received(_get_project(hdr, p1))
    a2 = _received(_get_project(hdr, p2))
    assert abs(a1 - before) < 0.01, f"p1 should revert to {before}, got {a1}"
    assert abs(a2 - (before_p2 + 3000)) < 0.01, f"p2 should be +3000, got {a2}"

    # ---- DELETE ----
    rd = requests.delete(f"{API}/receipts/{rid}", headers=hdr, timeout=30)
    assert rd.status_code == 200, rd.text
    final = _received(_get_project(hdr, p2))
    assert abs(final - before_p2) < 0.01, f"p2 should revert to {before_p2}, got {final}"
    # mirror gone
    pays_final = requests.get(f"{API}/payments", params={"project_id": p2}, headers=hdr, timeout=30).json()
    assert not any(p.get("invoice_no") == rn for p in pays_final)


def test_receipt_without_project_no_mirror(hdr):
    payload = {
        "date": "2026-02-10",
        "amount": 1234,
        "mode": "cash",
        "description": "TEST no-project receipt",
        "client_name": "TEST Walk-in",
    }
    r = requests.post(f"{API}/receipts", json=payload, headers=hdr, timeout=30)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]

    # Should appear in monthly statement without_bill and payments (once)
    ms = requests.get(f"{API}/reports/monthly-statement", params={"month": 2, "year": 2026}, headers=hdr, timeout=30)
    assert ms.status_code == 200
    data = ms.json()
    wb_ids = [w.get("receipt_no") for w in data.get("without_bill", [])]
    pay_ids = [p.get("invoice_no") for p in data.get("payments", []) if p.get("source") == "receipt"]
    rn = r.json()["receipt_no"]
    assert rn in wb_ids
    assert pay_ids.count(rn) == 1, f"receipt appears {pay_ids.count(rn)} times in payments (should be 1)"

    requests.delete(f"{API}/receipts/{rid}", headers=hdr, timeout=30)


def test_monthly_statement_dedup_with_project_receipt(hdr, two_projects):
    """A project-linked receipt should appear exactly once in payments (source=receipt), not doubled by its mirror."""
    p1 = two_projects[0]
    payload = {
        "date": "2026-03-07",
        "amount": 2500,
        "mode": "upi",
        "project_id": p1,
        "description": "TEST dedup",
    }
    r = requests.post(f"{API}/receipts", json=payload, headers=hdr, timeout=30)
    assert r.status_code == 200
    rid = r.json()["id"]
    rn = r.json()["receipt_no"]

    ms = requests.get(f"{API}/reports/monthly-statement", params={"month": 3, "year": 2026}, headers=hdr, timeout=30).json()
    pay_rows = [p for p in ms.get("payments", []) if p.get("invoice_no") == rn]
    assert len(pay_rows) == 1, f"expected 1 payment row for receipt {rn}, got {len(pay_rows)}: {pay_rows}"
    assert pay_rows[0].get("source") == "receipt"

    # totals equality: filter to just what we inserted for this month? we compare only if this is only activity
    # Instead assert no mirror row leaked in via 'source=project' with same invoice_no
    mirror_leaks = [p for p in ms.get("payments", []) if p.get("source") == "project" and p.get("invoice_no") == rn]
    assert not mirror_leaks, f"mirror leaked into payments as source=project: {mirror_leaks}"

    requests.delete(f"{API}/receipts/{rid}", headers=hdr, timeout=30)


def test_architects_endpoint_returns_list(hdr):
    """Architect dropdown option feature relies on /api/architects."""
    r = requests.get(f"{API}/architects", headers=hdr, timeout=30)
    assert r.status_code == 200, r.text
    lst = r.json()
    assert isinstance(lst, list)
