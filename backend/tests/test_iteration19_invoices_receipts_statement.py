"""
Backend tests for Tax Invoices enhancements + Receipts + Monthly Statement.
Covers:
- GET /api/invoices/paginated (summary + payment_status derivation + filters)
- GET /api/invoices/export/excel (xlsx signature + filters)
- POST/GET/PUT/DELETE /api/receipts (CRUD + auto receipt_no)
- GET /api/reports/monthly-statement (billed/without_bill/payments aggregation)
- GET /api/reports/monthly-statement/excel + /pdf
"""
import os
import io
import zipfile
from datetime import datetime, timezone

import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://beginner-coder-hub-2.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_USER = "rutvij0213"
ADMIN_PASS = "Rutvij4141*"


@pytest.fixture(scope="session")
def token():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS}, timeout=30)
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:300]}"
    return r.json()["token"]


@pytest.fixture(scope="session")
def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------
# Invoices paginated / status derivation / filters
# ------------------------------------------------------------------
class TestInvoicesPaginated:
    def test_paginated_structure_and_summary(self, auth):
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "limit": 100}, headers=auth, timeout=30)
        assert r.status_code == 200, r.text[:300]
        js = r.json()
        assert "data" in js and "total" in js and "summary" in js
        s = js["summary"]
        for k in ("count", "payable_total", "received_total", "balance_total", "paid_count", "partial_count", "pending_count"):
            assert k in s, f"missing summary key {k}"
        # verify payment_status field on each row
        for inv in js["data"]:
            assert inv.get("payment_status") in ("paid", "partial", "pending"), f"bad status: {inv.get('payment_status')} on {inv.get('invoice_no')}"

    def test_status_derivation_consistency(self, auth):
        """Verify payment_status is consistent with received vs payable computation."""
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "limit": 200}, headers=auth, timeout=30)
        assert r.status_code == 200
        for inv in r.json()["data"]:
            items = inv.get("items") or []
            if items:
                base = sum(float(it.get("qty", 1) or 0) * float(it.get("rate", 0) or 0) for it in items)
            else:
                base = float(inv.get("qty", 1) or 0) * float(inv.get("rate", 0) or 0)
            gst = float(inv.get("gst_percent", 18) or 0)
            tds = float(inv.get("tds_percent", 0) or 0)
            payable = round(base + base * gst / 100 - base * tds / 100, 2)
            received = float(inv.get("received_amount", 0) or 0)
            bal = round(payable - received, 2)
            if payable <= 0:
                expected = "paid"
            elif bal <= 0.5:
                expected = "paid"
            elif received <= 0.5:
                expected = "pending"
            else:
                expected = "partial"
            assert inv["payment_status"] == expected, f"{inv.get('invoice_no')}: got {inv['payment_status']}, expected {expected} (payable={payable}, received={received})"

    @pytest.mark.parametrize("status", ["paid", "partial", "pending"])
    def test_filter_by_payment_status(self, auth, status):
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "payment_status": status, "limit": 100}, headers=auth, timeout=30)
        assert r.status_code == 200
        for inv in r.json()["data"]:
            assert inv["payment_status"] == status

    def test_month_year_filter(self, auth):
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "month": 2, "year": 2026, "limit": 100}, headers=auth, timeout=30)
        assert r.status_code == 200
        for inv in r.json()["data"]:
            d = inv.get("invoice_date", "")
            if d:
                assert d.startswith("2026-02"), f"date {d} not in Feb 2026"

    def test_from_to_date_filter(self, auth):
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "from_date": "2026-01-01", "to_date": "2026-12-31", "limit": 100}, headers=auth, timeout=30)
        assert r.status_code == 200
        for inv in r.json()["data"]:
            d = inv.get("invoice_date", "")
            if d:
                assert "2026-01-01" <= d <= "2026-12-31"

    def test_pagination_after_filter(self, auth):
        r = requests.get(f"{API}/invoices/paginated", params={"type": "tax", "payment_status": "pending", "page": 1, "limit": 2}, headers=auth, timeout=30)
        assert r.status_code == 200
        js = r.json()
        assert len(js["data"]) <= 2


# ------------------------------------------------------------------
# Excel export
# ------------------------------------------------------------------
class TestInvoiceExcelExport:
    def test_excel_zip_signature_and_status_filter(self, auth):
        r = requests.get(f"{API}/invoices/export/excel", params={"type": "tax", "payment_status": "pending"}, headers=auth, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert r.content[:2] == b"PK", "not a valid xlsx (missing PK zip sig)"
        assert len(r.content) > 500
        # inspect sheet contains expected header cells
        z = zipfile.ZipFile(io.BytesIO(r.content))
        shared = ""
        for name in z.namelist():
            if name.endswith("sharedStrings.xml") or name.endswith("sheet1.xml"):
                shared += z.read(name).decode("utf-8", errors="ignore")
        assert "Balance" in shared, "Balance column missing"
        assert "Payment Status" in shared or "Status" in shared

    def test_excel_month_year_filter(self, auth):
        r = requests.get(f"{API}/invoices/export/excel", params={"type": "tax", "month": 2, "year": 2026}, headers=auth, timeout=60)
        assert r.status_code == 200
        assert r.content[:2] == b"PK"


# ------------------------------------------------------------------
# Receipts CRUD
# ------------------------------------------------------------------
@pytest.fixture(scope="session")
def created_receipt(auth):
    payload = {
        "date": "2026-02-15",
        "client_id": "",
        "client_name": "TEST_Receipt_Client",
        "project_id": "",
        "project_name": "TEST_Project",
        "description": "TEST_ pytest without-bill receipt",
        "amount": 12345.67,
        "mode": "cash",
        "reference": "TESTREF-01",
        "notes": "created by pytest",
    }
    r = requests.post(f"{API}/receipts", json=payload, headers=auth, timeout=30)
    assert r.status_code == 200, f"create receipt failed: {r.status_code} {r.text[:300]}"
    doc = r.json()
    assert doc.get("id")
    yield doc
    # teardown
    requests.delete(f"{API}/receipts/{doc['id']}", headers=auth, timeout=30)


class TestReceiptsCRUD:
    def test_create_generates_receipt_no(self, created_receipt):
        rn = created_receipt.get("receipt_no", "")
        assert rn.startswith("CC-RCP-"), f"bad receipt_no format: {rn}"
        # pattern CC-RCP-YYYY_YYYY-#### or CC-RCP-YYYY-YY-####
        parts = rn.split("-")
        assert len(parts) >= 4
        assert parts[-1].isdigit() and len(parts[-1]) == 4

    def test_get_persisted(self, auth, created_receipt):
        # verify list returns it
        r = requests.get(f"{API}/receipts", params={"month": 2, "year": 2026}, headers=auth, timeout=30)
        assert r.status_code == 200
        ids = [x["id"] for x in r.json()]
        assert created_receipt["id"] in ids

    def test_filter_by_mode(self, auth, created_receipt):
        r = requests.get(f"{API}/receipts", params={"mode": "cash"}, headers=auth, timeout=30)
        assert r.status_code == 200
        for x in r.json():
            assert (x.get("mode") or "").lower() == "cash"

    def test_search_q(self, auth, created_receipt):
        r = requests.get(f"{API}/receipts", params={"q": "TESTREF-01"}, headers=auth, timeout=30)
        assert r.status_code == 200
        assert any(x["id"] == created_receipt["id"] for x in r.json())

    def test_from_to_date_filter(self, auth, created_receipt):
        r = requests.get(f"{API}/receipts", params={"from_date": "2026-02-01", "to_date": "2026-02-28"}, headers=auth, timeout=30)
        assert r.status_code == 200
        for x in r.json():
            assert "2026-02-01" <= x.get("date", "") <= "2026-02-28"

    def test_update_receipt(self, auth, created_receipt):
        upd = {
            "date": created_receipt["date"],
            "client_id": created_receipt.get("client_id", ""),
            "client_name": "TEST_Receipt_Updated",
            "project_id": "",
            "project_name": "",
            "description": "updated",
            "amount": 999.99,
            "mode": "upi",
            "reference": "UPD-1",
            "notes": "",
        }
        r = requests.put(f"{API}/receipts/{created_receipt['id']}", json=upd, headers=auth, timeout=30)
        assert r.status_code == 200, r.text[:300]
        doc = r.json()
        assert doc["client_name"] == "TEST_Receipt_Updated"
        assert float(doc["amount"]) == 999.99
        assert doc["mode"] == "upi"

    def test_delete_missing_returns_404(self, auth):
        r = requests.delete(f"{API}/receipts/does-not-exist-xyz", headers=auth, timeout=30)
        assert r.status_code == 404


# ------------------------------------------------------------------
# Monthly Statement
# ------------------------------------------------------------------
class TestMonthlyStatement:
    def test_invalid_month_400(self, auth):
        r = requests.get(f"{API}/reports/monthly-statement", params={"month": 13, "year": 2026}, headers=auth, timeout=30)
        assert r.status_code == 400
        r = requests.get(f"{API}/reports/monthly-statement", params={"month": 0, "year": 2026}, headers=auth, timeout=30)
        assert r.status_code == 400

    def test_structure_and_totals(self, auth, created_receipt):
        r = requests.get(f"{API}/reports/monthly-statement", params={"month": 2, "year": 2026}, headers=auth, timeout=60)
        assert r.status_code == 200, r.text[:300]
        js = r.json()
        for k in ("billed", "without_bill", "payments", "totals"):
            assert k in js
        tot = js["totals"]
        for section in ("billed", "without_bill", "payments"):
            assert section in tot
        b = tot["billed"]
        for k in ("count", "base", "gst", "payable", "received", "balance"):
            assert k in b
        wb = tot["without_bill"]
        assert "count" in wb and "amount" in wb
        pm = tot["payments"]
        for k in ("count", "amount", "by_mode"):
            assert k in pm
        assert "grand_total_collected" in tot
        # our TEST_ receipt should be included in without_bill list
        receipts_ids = [x.get("receipt_no") for x in js["without_bill"]]
        assert created_receipt["receipt_no"] in receipts_ids
        # payments section should also include our receipt (source=receipt)
        receipt_in_payments = [p for p in js["payments"] if p.get("source") == "receipt" and p.get("invoice_no") == created_receipt["receipt_no"]]
        assert receipt_in_payments, "without-bill receipt not included in payments section"

    def test_excel_export(self, auth):
        r = requests.get(f"{API}/reports/monthly-statement/excel", params={"month": 2, "year": 2026}, headers=auth, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert r.content[:2] == b"PK"
        z = zipfile.ZipFile(io.BytesIO(r.content))
        # expect 4 worksheet xmls
        sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/sheet")]
        assert len(sheets) == 4, f"expected 4 sheets, got {len(sheets)}"

    def test_pdf_export(self, auth):
        r = requests.get(f"{API}/reports/monthly-statement/pdf", params={"month": 2, "year": 2026}, headers=auth, timeout=60)
        assert r.status_code == 200, r.text[:300]
        assert r.content[:4] == b"%PDF", "not a PDF file"
