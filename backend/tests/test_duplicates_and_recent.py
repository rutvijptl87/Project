"""Tests for duplicate blocking + recent clients endpoint."""
import os
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "https://beginner-coder-hub-2.preview.emergentagent.com").rstrip("/")
API = f"{BASE_URL}/api"

ADMIN_USER = "rutvij0213"
ADMIN_PASS = "Rutvij4141*"


@pytest.fixture(scope="module")
def auth_client():
    s = requests.Session()
    r = s.post(f"{API}/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASS})
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    token = r.json().get("token") or r.json().get("access_token")
    assert token
    s.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    return s


@pytest.fixture(scope="module")
def created(auth_client):
    """Create a seed client + architect for duplicate tests. Cleans up at end."""
    client_payload = {
        "name": "TEST_DupClient_A",
        "phone": "9876501234",
        "email": "test_dup_a@example.com",
        "company": "TEST Co",
        "address": "x",
        "gstin": "",
        "pan": "",
        "place_of_supply": "",
    }
    r = auth_client.post(f"{API}/clients", json=client_payload)
    assert r.status_code == 200, r.text
    client = r.json()

    arch_payload = {
        "name": "TEST_DupArch_A",
        "phone": "9123456780",
        "email": "test_arch_a@example.com",
        "firm": "TEST Firm",
        "address": "x",
    }
    r = auth_client.post(f"{API}/architects", json=arch_payload)
    assert r.status_code == 200, r.text
    arch = r.json()

    created_ids = {"client": client["id"], "architect": arch["id"], "extra_clients": [], "extra_archs": [], "projects": []}
    yield created_ids, client, arch

    # Cleanup
    for cid in [created_ids["client"]] + created_ids["extra_clients"]:
        auth_client.delete(f"{API}/clients/{cid}")
    for aid in [created_ids["architect"]] + created_ids["extra_archs"]:
        auth_client.delete(f"{API}/architects/{aid}")
    for pid in created_ids["projects"]:
        auth_client.delete(f"{API}/projects/{pid}")


# ------- Duplicate: Clients -------

def test_client_duplicate_name_case_space(auth_client, created):
    _, client, _ = created
    r = auth_client.post(f"{API}/clients", json={
        "name": "  test_dupclient_a  ",  # different casing + spaces
        "phone": "", "email": "", "company": "", "address": "",
        "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 409, f"Expected 409, got {r.status_code} {r.text}"
    detail = r.json().get("detail", {})
    assert detail.get("field") == "name"
    assert detail.get("duplicate", {}).get("id") == client["id"]


def test_client_duplicate_phone_with_country_code(auth_client, created):
    _, client, _ = created
    r = auth_client.post(f"{API}/clients", json={
        "name": "TEST_UniqueName_phone1",
        "phone": "+91 9876501234",
        "email": "", "company": "", "address": "",
        "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 409, r.text
    detail = r.json().get("detail", {})
    assert detail.get("field") == "phone"
    assert detail.get("duplicate", {}).get("id") == client["id"]


def test_client_duplicate_email_different_case(auth_client, created):
    _, client, _ = created
    r = auth_client.post(f"{API}/clients", json={
        "name": "TEST_UniqueName_email1",
        "phone": "", "email": "TEST_DUP_A@EXAMPLE.COM",
        "company": "", "address": "",
        "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 409, r.text
    detail = r.json().get("detail", {})
    assert detail.get("field") == "email"
    assert detail.get("duplicate", {}).get("id") == client["id"]


def test_client_update_self_ok(auth_client, created):
    ids, client, _ = created
    r = auth_client.put(f"{API}/clients/{client['id']}", json={
        "name": client["name"],
        "phone": client["phone"],
        "email": client["email"],
        "company": client.get("company", ""),
        "address": client.get("address", ""),
        "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 200, r.text


def test_client_update_to_other_client_name_409(auth_client, created):
    ids, client, _ = created
    # Create another client
    r = auth_client.post(f"{API}/clients", json={
        "name": "TEST_DupClient_B", "phone": "", "email": "",
        "company": "", "address": "", "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 200, r.text
    other = r.json()
    ids["extra_clients"].append(other["id"])

    r = auth_client.put(f"{API}/clients/{other['id']}", json={
        "name": "TEST_DupClient_A",  # name of first client
        "phone": "", "email": "", "company": "", "address": "",
        "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 409, r.text
    detail = r.json().get("detail", {})
    assert detail.get("field") == "name"
    assert detail.get("duplicate", {}).get("id") == client["id"]


def test_client_create_non_duplicate_ok(auth_client, created):
    ids, _, _ = created
    r = auth_client.post(f"{API}/clients", json={
        "name": "TEST_FreshClient_Z1", "phone": "9000000001",
        "email": "fresh_z1@example.com",
        "company": "", "address": "", "gstin": "", "pan": "", "place_of_supply": "",
    })
    assert r.status_code == 200, r.text
    ids["extra_clients"].append(r.json()["id"])


# ------- Duplicate: Architects -------

def test_architect_duplicate_name(auth_client, created):
    _, _, arch = created
    r = auth_client.post(f"{API}/architects", json={
        "name": "test_duparch_a",
        "phone": "", "email": "", "firm": "", "address": "",
    })
    assert r.status_code == 409, r.text
    detail = r.json().get("detail", {})
    assert detail.get("field") == "name"
    assert detail.get("duplicate", {}).get("id") == arch["id"]


def test_architect_duplicate_phone(auth_client, created):
    _, _, arch = created
    r = auth_client.post(f"{API}/architects", json={
        "name": "TEST_UniqueArch_P1",
        "phone": "+91 91234-56780",
        "email": "", "firm": "", "address": "",
    })
    assert r.status_code == 409, r.text
    detail = r.json().get("detail", {})
    assert detail.get("field") == "phone"
    assert detail.get("duplicate", {}).get("id") == arch["id"]


def test_architect_update_to_other_name(auth_client, created):
    ids, _, arch = created
    r = auth_client.post(f"{API}/architects", json={
        "name": "TEST_DupArch_B", "phone": "", "email": "", "firm": "", "address": "",
    })
    assert r.status_code == 200
    other = r.json()
    ids["extra_archs"].append(other["id"])

    r = auth_client.put(f"{API}/architects/{other['id']}", json={
        "name": "TEST_DupArch_A", "phone": "", "email": "", "firm": "", "address": "",
    })
    assert r.status_code == 409, r.text


def test_architect_create_non_duplicate_ok(auth_client, created):
    ids, _, _ = created
    r = auth_client.post(f"{API}/architects", json={
        "name": "TEST_FreshArch_Z1", "phone": "9000000099",
        "email": "fresh_arch_z1@example.com", "firm": "", "address": "",
    })
    assert r.status_code == 200, r.text
    ids["extra_archs"].append(r.json()["id"])


# ------- Recent Clients -------

def test_recent_clients_shape_and_order(auth_client, created):
    ids, client, _ = created
    # Create 2 fresh clients and projects referencing them, newest last
    extra = []
    for i in range(2):
        r = auth_client.post(f"{API}/clients", json={
            "name": f"TEST_Recent_C{i}", "phone": "", "email": "",
            "company": "", "address": "", "gstin": "", "pan": "", "place_of_supply": "",
        })
        assert r.status_code == 200, r.text
        c = r.json()
        extra.append(c)
        ids["extra_clients"].append(c["id"])

    # Create projects referencing them in order
    proj_ids = []
    for c in extra:
        r = auth_client.post(f"{API}/projects", json={
            "name": f"TEST_RecProj_{c['id'][:6]}",
            "client_id": c["id"],
            "client_name": c["name"],
            "status": "ongoing",
        })
        assert r.status_code == 200, f"Project create failed: {r.text}"
        proj_ids.append(r.json()["id"])
        ids["projects"].append(r.json()["id"])

    r = auth_client.get(f"{API}/clients/recent?limit=5")
    assert r.status_code == 200, r.text
    data = r.json()
    assert isinstance(data, list)
    assert len(data) <= 5
    # Dedup check
    returned_ids = [c["id"] for c in data]
    assert len(returned_ids) == len(set(returned_ids))
    # Newest project's client should be first
    assert returned_ids[0] == extra[-1]["id"], f"Expected newest first; got {returned_ids}"


def test_recent_clients_limit(auth_client):
    r = auth_client.get(f"{API}/clients/recent?limit=3")
    assert r.status_code == 200
    assert len(r.json()) <= 3
