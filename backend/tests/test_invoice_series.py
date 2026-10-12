"""Tests for Tax / Proforma invoice series settings and generation."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://beginner-coder-hub-2.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

USERNAME = "rutvij0213"
PASSWORD = "Rutvij4141*"


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{API}/auth/login", json={"username": USERNAME, "password": PASSWORD}, timeout=20)
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    data = r.json()
    return data.get("access_token") or data["token"]


@pytest.fixture(scope="module")
def h(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


# ---------------- GET series ----------------

def test_get_tax_series(h):
    r = requests.get(f"{API}/invoices/series/tax", headers=h, timeout=20)
    assert r.status_code == 200, r.text
    d = r.json()
    for k in ("prefix", "pad", "include_month", "include_fy", "include_project", "kind", "fy", "month", "current_seq", "next_seq", "next_code"):
        assert k in d, f"missing {k}: {d}"
    assert d["kind"] == "tax"


def test_get_proforma_series(h):
    r = requests.get(f"{API}/invoices/series/proforma", headers=h, timeout=20)
    assert r.status_code == 200
    assert r.json()["kind"] == "proforma"


def test_get_unknown_series_404(h):
    r = requests.get(f"{API}/invoices/series/foo", headers=h, timeout=20)
    assert r.status_code == 404


# ---------------- PUT validation ----------------

def test_put_empty_prefix_400(h):
    r = requests.put(f"{API}/invoices/series/tax", headers=h, json={"prefix": ""}, timeout=20)
    assert r.status_code == 400


def test_put_pad_zero_400(h):
    r = requests.put(f"{API}/invoices/series/tax", headers=h, json={"pad": 0}, timeout=20)
    assert r.status_code == 400


def test_put_pad_seven_400(h):
    r = requests.put(f"{API}/invoices/series/tax", headers=h, json={"pad": 7}, timeout=20)
    assert r.status_code == 400


def test_put_next_seq_zero_400(h):
    r = requests.put(f"{API}/invoices/series/tax", headers=h, json={"next_seq": 0}, timeout=20)
    assert r.status_code == 400


def test_put_unknown_kind_404(h):
    r = requests.put(f"{API}/invoices/series/foo", headers=h, json={"prefix": "X"}, timeout=20)
    assert r.status_code == 404


# ---------------- Series independence + full flow ----------------

@pytest.fixture(scope="module")
def created_invoice_ids():
    return []


def test_tax_series_update_create_and_clash(h, created_invoice_ids):
    # Snapshot
    r = requests.get(f"{API}/invoices/series/tax", headers=h, timeout=20)
    cur = r.json()
    original_next = cur["next_seq"]

    pro_before = requests.get(f"{API}/invoices/series/proforma", headers=h, timeout=20).json()["next_code"]

    new_seq = cur["next_seq"] + 50
    payload = {"prefix": "CC-INV", "pad": 4, "include_month": False, "include_fy": True,
               "include_project": True, "next_seq": new_seq}
    r = requests.put(f"{API}/invoices/series/tax", headers=h, json=payload, timeout=20)
    assert r.status_code == 200, r.text
    d = r.json()
    # Verify format CC-INV-<FY>-<padded>-ProjectName
    padded = str(new_seq).zfill(4)
    assert d["next_code"].startswith("CC-INV-")
    assert padded in d["next_code"]
    assert d["next_code"].endswith("-ProjectName")
    assert "OCT" not in d["next_code"].split("-")[1:3]  # month removed

    # Proforma independence
    pro_after = requests.get(f"{API}/invoices/series/proforma", headers=h, timeout=20).json()["next_code"]
    assert pro_before == pro_after, "Proforma should be unaffected by tax changes"

    # Create a tax invoice
    today = __import__("datetime").date.today().isoformat()
    inv_payload = {
        "type": "tax",
        "client_id": "",
        "client_name": "Series Test",
        "items": [{"service_description": "Test item", "qty": 1, "rate": 100}],
        "invoice_date": today,
    }
    r = requests.post(f"{API}/invoices", headers=h, json=inv_payload, timeout=30)
    assert r.status_code in (200, 201), f"create invoice failed: {r.status_code} {r.text}"
    inv = r.json()
    created_invoice_ids.append(inv.get("id") or inv.get("_id"))
    inv_no = inv.get("invoice_no")
    assert inv_no is not None
    assert inv_no.startswith("CC-INV-"), f"Unexpected invoice_no: {inv_no}"
    assert padded in inv_no
    # Project should be General (no project_id)
    assert inv_no.endswith("-General"), f"Expected General project in {inv_no}"

    # Clash: try to set next_seq back to new_seq (the one just used)
    r = requests.put(f"{API}/invoices/series/tax", headers=h,
                     json={"prefix": "CC-INV", "pad": 4, "include_month": False, "include_fy": True,
                           "include_project": True, "next_seq": new_seq}, timeout=20)
    assert r.status_code == 400, f"Expected clash 400, got {r.status_code} {r.text}"
    detail = r.json().get("detail", "")
    assert inv_no.rsplit("-", 1)[0] in detail or "already" in detail.lower()

    # Save original_next for teardown
    pytest._tax_original_next = original_next


def test_zz_cleanup(h, created_invoice_ids):
    # Delete invoices
    for iid in created_invoice_ids:
        if iid:
            requests.delete(f"{API}/invoices/{iid}", headers=h, timeout=20)
    # Restore defaults
    requests.put(f"{API}/invoices/series/tax", headers=h,
                 json={"prefix": "CC-TAX", "pad": 3, "include_month": True, "include_fy": True,
                       "include_project": True, "next_seq": 59}, timeout=20)
    requests.put(f"{API}/invoices/series/proforma", headers=h,
                 json={"prefix": "CC-PIC", "pad": 3, "include_month": True, "include_fy": True,
                       "include_project": True, "next_seq": 47}, timeout=20)
    tax = requests.get(f"{API}/invoices/series/tax", headers=h, timeout=20).json()
    pro = requests.get(f"{API}/invoices/series/proforma", headers=h, timeout=20).json()
    assert tax["prefix"] == "CC-TAX" and tax["pad"] == 3 and tax["next_seq"] == 59
    assert pro["prefix"] == "CC-PIC" and pro["pad"] == 3 and pro["next_seq"] == 47
    assert "059" in tax["next_code"]
    assert "047" in pro["next_code"]
    assert tax["next_code"].endswith("-ProjectName")
