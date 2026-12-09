# Other Income feature: CRUD, validation, RBAC (engineer), monthly revenue aggregation
import os
import pytest
import requests

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL').rstrip('/')
ADMIN = {"username": "rutvij0213", "password": "Rutvij4141*"}
ENG = {"username": "test_engineer", "password": "EngTest123!"}


def _login(creds):
    r = requests.post(f"{BASE_URL}/api/auth/login", json=creds)
    if r.status_code != 200:
        pytest.skip(f"login failed {creds['username']}: {r.status_code}")
    d = r.json()
    tok = d.get("token") or d.get("access_token")
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def admin():
    return _login(ADMIN)


@pytest.fixture(scope="module")
def eng():
    return _login(ENG)


@pytest.fixture(scope="module")
def state(admin):
    st = {}
    yield st
    if st.get("id"):
        admin.delete(f"{BASE_URL}/api/other-income/{st['id']}")


class TestOtherIncome:
    def test_create(self, admin, state):
        r = admin.post(f"{BASE_URL}/api/other-income", json={"amount": 2500, "received_date": "2026-06-05",
                       "received_from": "TEST_QA walk-in", "mode": "cash", "notes": "qa"})
        assert r.status_code == 200, r.text
        d = r.json()
        assert isinstance(d["id"], str) and d["amount"] == 2500 and d["mode"] == "cash"
        assert d["received_date"] == "2026-06-05" and "_id" not in d
        state["id"] = d["id"]

    def test_list_month(self, admin, state):
        r = admin.get(f"{BASE_URL}/api/other-income", params={"month": "2026-06"})
        assert r.status_code == 200
        d = r.json()
        assert any(i["id"] == state["id"] for i in d["items"])
        assert d["total"] >= 2500
        r2 = admin.get(f"{BASE_URL}/api/other-income", params={"month": "2026-05"})
        assert not any(i["id"] == state["id"] for i in r2.json()["items"])

    def test_update(self, admin, state):
        r = admin.put(f"{BASE_URL}/api/other-income/{state['id']}", json={"amount": 3000, "received_date": "2026-06-05",
                      "received_from": "TEST_QA walk-in", "mode": "upi", "notes": "qa2"})
        assert r.status_code == 200 and r.json()["amount"] == 3000
        items = admin.get(f"{BASE_URL}/api/other-income", params={"month": "2026-06"}).json()["items"]
        row = next(i for i in items if i["id"] == state["id"])
        assert row["amount"] == 3000 and row["mode"] == "upi"

    def test_update_404(self, admin):
        r = admin.put(f"{BASE_URL}/api/other-income/nonexistent-xyz", json={"amount": 10, "received_date": "2026-06-05"})
        assert r.status_code == 404

    def test_monthly_revenue(self, admin, state):
        r = admin.get(f"{BASE_URL}/api/dashboard/monthly-revenue", params={"months": 12})
        assert r.status_code == 200
        m = next((x for x in r.json()["months"] if x["month"] == "2026-06"), None)
        assert m is not None, [x["month"] for x in r.json()["months"]]
        assert m["other_amount"] >= 3000
        assert abs(m["total"] - (m["project_amount"] + m["audit_amount"] + m["other_amount"])) < 0.01

    def test_validation(self, admin):
        r = admin.post(f"{BASE_URL}/api/other-income", json={"amount": 0, "received_date": "2026-06-05"})
        assert r.status_code == 400
        r = admin.post(f"{BASE_URL}/api/other-income", json={"amount": -5, "received_date": "2026-06-05"})
        assert r.status_code == 400
        r = admin.post(f"{BASE_URL}/api/other-income", json={"amount": 100, "received_date": "bad-date"})
        assert r.status_code == 400
        r = admin.post(f"{BASE_URL}/api/other-income", json={"amount": 100, "received_date": "2026-13-40"})
        assert r.status_code == 400

    def test_engineer_denied(self, eng, state):
        assert eng.get(f"{BASE_URL}/api/other-income").status_code == 403
        assert eng.post(f"{BASE_URL}/api/other-income", json={"amount": 10, "received_date": "2026-06-05"}).status_code == 403
        assert eng.put(f"{BASE_URL}/api/other-income/{state['id']}", json={"amount": 10, "received_date": "2026-06-05"}).status_code == 403
        assert eng.delete(f"{BASE_URL}/api/other-income/{state['id']}").status_code == 403

    def test_unauth(self):
        assert requests.get(f"{BASE_URL}/api/other-income").status_code in (401, 403)

    def test_delete(self, admin, state):
        r = admin.delete(f"{BASE_URL}/api/other-income/{state['id']}")
        assert r.status_code == 200
        assert admin.delete(f"{BASE_URL}/api/other-income/{state['id']}").status_code == 404
        items = admin.get(f"{BASE_URL}/api/other-income").json()["items"]
        assert not any(i["id"] == state["id"] for i in items)
        state["id"] = None
