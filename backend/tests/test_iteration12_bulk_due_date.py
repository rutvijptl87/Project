# Bulk due-date endpoint: accounting tasks -> follow_up_date, engineering -> due_date
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
CREDS = {"username": "rutvij0213", "password": "Rutvij4141*"}


@pytest.fixture(scope="module")
def s():
    sess = requests.Session()
    r = sess.post(f"{BASE_URL}/api/auth/login", json=CREDS)
    if r.status_code != 200:
        pytest.skip("login failed")
    d = r.json()
    tok = d.get("token") or d.get("access_token")
    sess.headers.update({"Authorization": f"Bearer {tok}"})
    sess.user = d.get("user") or {}
    return sess


@pytest.fixture(scope="module")
def created(s):
    ids = []
    yield ids
    if ids:
        r = s.post(f"{BASE_URL}/api/tasks/bulk-delete", json={"ids": ids})
        print("cleanup", r.status_code, r.text[:200])


@pytest.fixture(scope="module")
def project_id(s):
    r = s.get(f"{BASE_URL}/api/projects", params={"limit": 1})
    assert r.status_code == 200
    d = r.json()
    items = d if isinstance(d, list) else (d.get("items") or d.get("projects") or [])
    assert items
    return items[0]["id"]


def _fetch(s, ids, category):
    r = s.get(f"{BASE_URL}/api/tasks/paginated", params={"category": category, "q": "QA bulk date", "limit": 100})
    assert r.status_code == 200, r.text
    items = r.json().get("data") or []
    return {t["id"]: t for t in items if t["id"] in ids}


def test_accounting_set_and_shift(s, created, project_id):
    uid = s.user.get("id")
    acc = []
    for fud in ("2026-07-01", None):
        r = s.post(f"{BASE_URL}/api/tasks", json={"category": "accounting", "project_id": project_id,
                                                   "work": "QA bulk date", "assigned_to_user_id": uid,
                                                   "follow_up_date": fud})
        assert r.status_code in (200, 201), r.text
        tid = r.json()["id"]
        created.append(tid); acc.append(tid)
    r = s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": acc, "mode": "set", "date": "2026-08-20"})
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 2
    got = _fetch(s, acc, "accounting")
    assert len(got) == 2
    for t in got.values():
        assert t["follow_up_date"] == "2026-08-20"
    r = s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": acc, "mode": "shift", "days": 7})
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 2 and r.json()["skipped"] == 0
    got = _fetch(s, acc, "accounting")
    for t in got.values():
        assert t["follow_up_date"] == "2026-08-27"
    # negative shift
    r = s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": acc, "mode": "shift", "days": -27})
    assert r.json()["updated"] == 2
    for t in _fetch(s, acc, "accounting").values():
        assert t["follow_up_date"] == "2026-07-31"


def test_engineering_set(s, created, project_id):
    r = s.post(f"{BASE_URL}/api/tasks", json={"category": "engineering", "project_id": project_id,
                                               "work": "QA bulk date", "assigned_to_user_id": s.user.get("id"),
                                               "due_date": "2026-07-01"})
    assert r.status_code in (200, 201), r.text
    tid = r.json()["id"]; created.append(tid)
    r = s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": [tid], "mode": "set", "date": "2026-09-01"})
    assert r.status_code == 200 and r.json()["updated"] == 1
    t = _fetch(s, [tid], "engineering")[tid]
    assert t["due_date"] == "2026-09-01"
    assert not t.get("follow_up_date")
    r = s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": [tid], "mode": "shift", "days": 3})
    assert r.json()["updated"] == 1
    assert _fetch(s, [tid], "engineering")[tid]["due_date"] == "2026-09-04"


def test_validation(s):
    assert s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": [], "mode": "set", "date": "2026-08-20"}).status_code == 400
    assert s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": ["x"], "mode": "set", "date": "bad"}).status_code == 400
    assert s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": ["x"], "mode": "shift", "days": 0}).status_code == 400
    assert s.post(f"{BASE_URL}/api/tasks/bulk-due-date", json={"ids": ["x"], "mode": "zzz"}).status_code == 400
