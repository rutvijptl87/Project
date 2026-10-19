"""
Backend tests for Invoice -> Auto Accounting Task feature.
Covers:
 - GET/PUT /settings/accounting-defaults
 - Auto task creation on proforma & tax invoice create
 - Task sync on invoice update (payment -> done, revert -> pending)
 - Task sync on invoice_no rename
 - Task deletion on invoice delete (only when not done)
"""
import os
import time
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_USERNAME = "rutvij0213"
ADMIN_PASSWORD = "Rutvij4141*"
ADMIN_ID = "8e0e080d-e794-4d00-8d6f-a7370e622f69"


@pytest.fixture(scope="module")
def admin_token():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}, timeout=20)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    j = r.json()
    return j.get("access_token") or j.get("token")


@pytest.fixture(scope="module")
def h(admin_token):
    return {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def client_id(h):
    r = requests.get(f"{API}/clients", headers=h, params={"limit": 1}, timeout=15)
    items = r.json() if isinstance(r.json(), list) else (r.json().get("items") or [])
    if items:
        return items[0]["id"]
    # create minimal client
    rc = requests.post(f"{API}/clients", headers=h, json={"name": "AutoTask QA Client"}, timeout=15)
    return rc.json()["id"]


# ------------------ Accounting Defaults ------------------

class TestAccountingDefaults:
    def test_get_defaults(self, h):
        r = requests.get(f"{API}/settings/accounting-defaults", headers=h, timeout=15)
        assert r.status_code == 200
        d = r.json()
        assert "default_accountant_id" in d
        assert "default_accountant" in d

    def test_put_valid(self, h):
        r = requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": ADMIN_ID}, timeout=15)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["default_accountant_id"] == ADMIN_ID
        assert d["default_accountant"] is not None
        assert d["default_accountant"]["id"] == ADMIN_ID

    def test_put_invalid_id(self, h):
        r = requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": "nonexistent-id-xyz"}, timeout=15)
        assert r.status_code == 404

    def test_put_clear_then_restore(self, h):
        r = requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": ""}, timeout=15)
        assert r.status_code == 200
        assert r.json()["default_accountant_id"] == ""
        # restore
        r2 = requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": ADMIN_ID}, timeout=15)
        assert r2.status_code == 200
        assert r2.json()["default_accountant_id"] == ADMIN_ID


# ------------------ Helpers ------------------

def _find_task_for_invoice(h, invoice_id, invoice_no=None):
    """Fetch accounting tasks and locate the auto task by invoice_id (or invoice_no in work text)."""
    r = requests.get(f"{API}/tasks/paginated", headers=h, params={"category": "accounting", "limit": 200, "page": 1, "sort_by": "created_at", "sort_dir": "desc"}, timeout=20)
    assert r.status_code == 200, r.text
    j = r.json()
    items = j.get("items") or j.get("data") or j.get("tasks") or []
    def match(t):
        if invoice_id and t.get("invoice_id") == invoice_id:
            return True
        if invoice_no and invoice_no in (t.get("work") or ""):
            return True
        return False
    for t in items:
        if match(t):
            return t
    total_pages = j.get("total_pages", 1)
    for p in range(2, min(total_pages, 10) + 1):
        rr = requests.get(f"{API}/tasks/paginated", headers=h, params={"category": "accounting", "limit": 200, "page": p}, timeout=20)
        for t in (rr.json().get("items") or rr.json().get("data") or []):
            if match(t):
                return t
    return None


CREATED_INVOICE_IDS = []
LINGERING_TASK_IDS = []


# ------------------ Proforma Auto Task ------------------

class TestProformaAutoTask:
    def test_create_proforma_creates_task(self, h, client_id):
        # ensure default accountant is admin
        requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": ADMIN_ID}, timeout=15)
        payload = {
            "client_id": client_id,
            "type": "proforma",
            "client_name": "AutoTask QA",
            "client_mobile": "9999999999",
            "invoice_date": "2026-01-15",
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 0,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        assert r.status_code in (200, 201), r.text
        inv = r.json()
        CREATED_INVOICE_IDS.append(inv["id"])
        assert inv.get("invoice_no")

        # wait briefly for task creation
        time.sleep(1)
        task = _find_task_for_invoice(h, inv["id"], inv.get("invoice_no"))
        assert task is not None, "auto accounting task not found for proforma"
        assert task["category"] == "accounting"
        assert task["status"] == "pending"
        assert task.get("assigned_to_accountant_id") == ADMIN_ID
        assert task.get("invoice_id") == inv["id"] or inv["invoice_no"] in (task.get("work") or "")
        # invoice_no field may be stripped by TaskOut model; verify via work text
        assert inv["invoice_no"] in (task.get("work") or "")
        assert task.get("follow_up_date") in (None, "")
        assert "Follow up payment" in (task.get("work") or "")
        assert "Proforma Invoice" in (task.get("work") or "")
        assert inv["invoice_no"] in (task.get("work") or "")
        # payable = 10000 + 1800 - 1000 = 10800
        assert "10,800" in (task.get("work") or "") or "10800" in (task.get("work") or "")
        assert task.get("contact_name") == "AutoTask QA"
        assert task.get("contact_no") == "9999999999"
        assert task.get("start_date") == "2026-01-15"


# ------------------ Tax Auto Task ------------------

class TestTaxAutoTask:
    @pytest.fixture(scope="class")
    def project_id(self, h):
        r = requests.get(f"{API}/projects", headers=h, params={"limit": 1}, timeout=20)
        if r.status_code != 200:
            pytest.skip(f"projects list failed: {r.status_code}")
        items = r.json() if isinstance(r.json(), list) else (r.json().get("items") or r.json().get("projects") or [])
        if not items:
            pytest.skip("No existing projects available for tax invoice test")
        return items[0]["id"]

    def test_create_tax_with_project(self, h, project_id, client_id):
        payload = {
            "client_id": client_id,
            "type": "tax",
            "client_name": "AutoTask QA Tax",
            "client_mobile": "9999999998",
            "invoice_date": "2026-01-16",
            "project_id": project_id,
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 0,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        assert r.status_code in (200, 201), r.text
        inv = r.json()
        CREATED_INVOICE_IDS.append(inv["id"])
        time.sleep(1)

        task = _find_task_for_invoice(h, inv["id"], inv.get("invoice_no"))
        assert task is not None, "auto accounting task not found for tax invoice"
        assert "Tax Invoice" in (task.get("work") or "")
        assert task.get("project_id") == project_id
        # project-based fields should be populated
        assert task.get("project_name") not in (None, "")


# ------------------ Invoice update syncs task ------------------

class TestInvoiceUpdateSync:
    def test_full_payment_marks_task_done_then_revert(self, h, client_id):
        # create a proforma
        payload = {
            "client_id": client_id,
            "type": "proforma",
            "client_name": "AutoTask QA Pay",
            "client_mobile": "9999999997",
            "invoice_date": "2026-01-17",
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 0,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        assert r.status_code in (200, 201), r.text
        inv = r.json()
        CREATED_INVOICE_IDS.append(inv["id"])
        inv_id = inv["id"]
        time.sleep(0.8)

        task = _find_task_for_invoice(h, inv_id, inv.get("invoice_no") if "inv" in dir() else None)
        assert task is not None
        assert task["status"] == "pending"

        # Full payment
        payload["received_amount"] = 10800
        r2 = requests.put(f"{API}/invoices/{inv_id}", headers=h, json=payload, timeout=20)
        assert r2.status_code == 200, r2.text
        time.sleep(0.8)
        task2 = _find_task_for_invoice(h, inv_id, inv.get("invoice_no") if "inv" in dir() else None)
        assert task2["status"] == "done", f"expected done, got {task2['status']}"
        assert task2.get("completed_at")
        assert "Balance: ₹0" in (task2.get("notes") or "") or "0.00" in (task2.get("notes") or "")

        # Revert payment -> pending
        payload["received_amount"] = 0
        r3 = requests.put(f"{API}/invoices/{inv_id}", headers=h, json=payload, timeout=20)
        assert r3.status_code == 200, r3.text
        time.sleep(0.8)
        task3 = _find_task_for_invoice(h, inv_id, inv.get("invoice_no") if "inv" in dir() else None)
        assert task3["status"] == "pending", f"expected pending after revert, got {task3['status']}"
        assert task3.get("completed_at") in (None, "")

    def test_rename_invoice_no_syncs_task(self, h, client_id):
        payload = {
            "client_id": client_id,
            "type": "proforma",
            "client_name": "AutoTask QA Rename",
            "client_mobile": "9999999996",
            "invoice_date": "2026-01-18",
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 0,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        assert r.status_code in (200, 201), r.text
        inv = r.json()
        CREATED_INVOICE_IDS.append(inv["id"])
        time.sleep(0.6)

        new_no = (inv["invoice_no"] or "") + "-RENAMED"
        payload["invoice_no"] = new_no
        r2 = requests.put(f"{API}/invoices/{inv['id']}", headers=h, json=payload, timeout=20)
        assert r2.status_code == 200, r2.text
        time.sleep(0.8)

        task = _find_task_for_invoice(h, inv["id"], inv.get("invoice_no"))
        assert task is not None
        assert task.get("invoice_no") == new_no or new_no in (task.get("work") or ""), f"work not synced: {task.get('work')}"


# ------------------ Invoice delete ------------------

class TestInvoiceDelete:
    def test_delete_pending_invoice_removes_task(self, h, client_id):
        payload = {
            "client_id": client_id,
            "type": "proforma",
            "client_name": "AutoTask QA Del Pending",
            "client_mobile": "9999999995",
            "invoice_date": "2026-01-19",
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 0,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        inv = r.json()
        time.sleep(0.6)
        assert _find_task_for_invoice(h, inv["id"], inv.get("invoice_no")) is not None

        rd = requests.delete(f"{API}/invoices/{inv['id']}", headers=h, timeout=15)
        assert rd.status_code in (200, 204), rd.text
        time.sleep(0.5)
        assert _find_task_for_invoice(h, inv["id"], inv.get("invoice_no")) is None, "task should be deleted when invoice deleted (pending)"

    def test_delete_paid_invoice_keeps_done_task(self, h, client_id):
        payload = {
            "client_id": client_id,
            "type": "proforma",
            "client_name": "AutoTask QA Del Done",
            "client_mobile": "9999999994",
            "invoice_date": "2026-01-20",
            "items": [{"service_description": "x", "qty": 1, "rate": 10000}],
            "gst_percent": 18,
            "received_amount": 10800,
        }
        r = requests.post(f"{API}/invoices", headers=h, json=payload, timeout=20)
        assert r.status_code in (200, 201), r.text
        inv = r.json()
        time.sleep(0.8)
        task = _find_task_for_invoice(h, inv["id"], inv.get("invoice_no"))
        assert task is not None
        assert task["status"] == "done"

        rd = requests.delete(f"{API}/invoices/{inv['id']}", headers=h, timeout=15)
        assert rd.status_code in (200, 204), rd.text
        time.sleep(0.5)

        task2 = _find_task_for_invoice(h, inv["id"], inv.get("invoice_no"))
        assert task2 is not None, "done task should remain after invoice delete"
        LINGERING_TASK_IDS.append(task2["id"])


# ------------------ Cleanup ------------------

def test_zz_cleanup(h):
    # delete remaining invoices
    for inv_id in CREATED_INVOICE_IDS:
        try:
            requests.delete(f"{API}/invoices/{inv_id}", headers=h, timeout=15)
        except Exception:
            pass
    # delete lingering done tasks
    for tid in LINGERING_TASK_IDS:
        try:
            requests.delete(f"{API}/tasks/{tid}", headers=h, timeout=15)
        except Exception:
            pass
    # restore default accountant
    requests.put(f"{API}/settings/accounting-defaults", headers=h, json={"default_accountant_id": ADMIN_ID}, timeout=15)
