"""Iteration 7 tests: overdue filter on engineering tasks + receipt attachments."""
import io
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://beginner-coder-hub-2.preview.emergentagent.com").rstrip("/")
ADMIN_USER = "rutvij0213"
ADMIN_PASS = "Rutvij4141*"


@pytest.fixture(scope="module")
def token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture(scope="module")
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


# ---------- OVERDUE FILTER ----------

class TestOverdueFilter:
    def test_paginated_returns_total_overdue(self, auth_headers):
        r = requests.get(f"{BASE_URL}/api/tasks/paginated?category=engineering&page=1&page_size=5", headers=auth_headers)
        assert r.status_code == 200
        data = r.json()
        assert "total_overdue" in data
        assert isinstance(data["total_overdue"], int)
        assert data["total_overdue"] >= 0

    def test_overdue_true_returns_only_overdue(self, auth_headers):
        r = requests.get(f"{BASE_URL}/api/tasks/paginated?category=engineering&overdue=true&page=1&page_size=100", headers=auth_headers)
        assert r.status_code == 200
        data = r.json()
        items = data.get("data") or data.get("items") or []
        titles = [(t.get("work") or t.get("title") or "") for t in items]
        if data["total_overdue"] > 0:
            assert any("DueFilter test - inside week" in t for t in titles), f"Expected 'inside week' in overdue; got: {titles}"
            assert not any("DueFilter test - outside week" in t for t in titles), f"'outside week' should NOT be overdue; got: {titles}"

    def test_overdue_excludes_done_and_null_due(self, auth_headers):
        r = requests.get(f"{BASE_URL}/api/tasks/paginated?category=engineering&overdue=true&page=1&page_size=100", headers=auth_headers)
        assert r.status_code == 200
        items = r.json().get("data") or r.json().get("items") or []
        for t in items:
            assert t.get("status") not in ("done", "cancelled"), f"overdue must not include done/cancelled: {t}"
            assert t.get("due_date"), f"overdue must have due_date: {t}"


# ---------- RECEIPT ATTACHMENT ----------

@pytest.fixture(scope="module")
def receipt_id(auth_headers):
    """Create a Without-Bill receipt for attachment tests."""
    payload = {
        "date": "2026-09-27",
        "amount": 1234.56,
        "notes": "TEST_iteration7 attachment receipt",
    }
    r = requests.post(f"{BASE_URL}/api/receipts", json=payload, headers=auth_headers)
    assert r.status_code in (200, 201), r.text
    rid = r.json().get("id")
    assert rid
    yield rid
    # cleanup
    requests.delete(f"{BASE_URL}/api/receipts/{rid}", headers=auth_headers)


def _png_bytes():
    # 1x1 transparent PNG
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000d49444154789c6300010000000500010d0a2db40000000049454e44ae426082"
    )


class TestReceiptAttachment:
    def test_upload_png(self, auth_headers, receipt_id):
        files = {"file": ("test.png", io.BytesIO(_png_bytes()), "image/png")}
        r = requests.post(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", files=files, headers=auth_headers)
        assert r.status_code in (200, 201), r.text
        data = r.json()
        assert data.get("attachment_filename")
        assert data.get("attachment_name") == "test.png"

    def test_get_streams_image(self, auth_headers, receipt_id):
        r = requests.get(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", headers=auth_headers)
        assert r.status_code == 200
        assert r.headers.get("content-type", "").startswith("image/")
        assert len(r.content) > 0

    def test_replace_attachment(self, auth_headers, receipt_id):
        files = {"file": ("second.png", io.BytesIO(_png_bytes()), "image/png")}
        r = requests.post(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", files=files, headers=auth_headers)
        assert r.status_code in (200, 201)
        assert r.json().get("attachment_name") == "second.png"

    def test_reject_txt(self, auth_headers, receipt_id):
        files = {"file": ("bad.txt", io.BytesIO(b"hello"), "text/plain")}
        r = requests.post(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", files=files, headers=auth_headers)
        assert r.status_code == 400, f"txt should be rejected: {r.status_code} {r.text}"

    def test_delete_attachment(self, auth_headers, receipt_id):
        r = requests.delete(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", headers=auth_headers)
        assert r.status_code in (200, 204)
        r2 = requests.get(f"{BASE_URL}/api/receipts/{receipt_id}/attachment", headers=auth_headers)
        assert r2.status_code == 404

    def test_missing_receipt_404(self, auth_headers):
        files = {"file": ("test.png", io.BytesIO(_png_bytes()), "image/png")}
        r = requests.post(f"{BASE_URL}/api/receipts/non-existent-id/attachment", files=files, headers=auth_headers)
        assert r.status_code == 404

    def test_delete_receipt_removes_attachment(self, auth_headers):
        # fresh receipt
        p = {"date": "2026-09-27", "amount": 10.0, "notes": "TEST_cascade"}
        r = requests.post(f"{BASE_URL}/api/receipts", json=p, headers=auth_headers)
        rid = r.json()["id"]
        files = {"file": ("c.png", io.BytesIO(_png_bytes()), "image/png")}
        u = requests.post(f"{BASE_URL}/api/receipts/{rid}/attachment", files=files, headers=auth_headers)
        assert u.status_code in (200, 201)
        d = requests.delete(f"{BASE_URL}/api/receipts/{rid}", headers=auth_headers)
        assert d.status_code in (200, 204)
        g = requests.get(f"{BASE_URL}/api/receipts/{rid}/attachment", headers=auth_headers)
        assert g.status_code == 404


# ---------- MONTHLY STATEMENT SHAPE ----------

class TestStatementWithoutBillShape:
    def test_without_bill_row_has_id_and_attachment_fields(self, auth_headers):
        # Create a receipt with attachment for month
        p = {"date": "2026-09-15", "amount": 55.5, "notes": "TEST_stmt_shape"}
        r = requests.post(f"{BASE_URL}/api/receipts", json=p, headers=auth_headers)
        assert r.status_code in (200, 201)
        rid = r.json()["id"]
        try:
            files = {"file": ("s.png", io.BytesIO(_png_bytes()), "image/png")}
            requests.post(f"{BASE_URL}/api/receipts/{rid}/attachment", files=files, headers=auth_headers)
            s = requests.get(f"{BASE_URL}/api/reports/monthly-statement?year=2026&month=9", headers=auth_headers)
            assert s.status_code == 200
            body = s.json()
            wb = body.get("without_bill") or body.get("without_bill_receipts") or []
            match = [x for x in wb if x.get("id") == rid]
            assert match, f"receipt {rid} not found in without_bill list"
            row = match[0]
            for key in ("id", "attachment_filename", "attachment_name"):
                assert key in row, f"missing {key} in without_bill row: {row}"
        finally:
            requests.delete(f"{BASE_URL}/api/receipts/{rid}", headers=auth_headers)
