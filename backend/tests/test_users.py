import hashlib
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import Token, User, utcnow
from scripts.seed import DEMO_PASSWORD, seed_demo_users

SIGNUP = {"password": "correct horse", "name": "Asha", "diet": "veg", "allergens": ["Peanuts"], "city": "Pune"}


def signup_body(**changes):
    return SIGNUP | {"email": f"{uuid.uuid4().hex}@example.com"} | changes


def bearer(response):
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_signup_login_and_profile(client):
    body = signup_body()
    created = client.post("/api/auth/signup", json=body)
    assert created.status_code == 201
    logged_in = client.post("/api/auth/login", json={"email": body["email"].upper(), "password": body["password"]})
    assert logged_in.status_code == 200
    for response in (created, logged_in):
        me = client.get("/api/me", headers=bearer(response)).json()
        assert me["email"] == body["email"]
        assert me["allergens"] == ["peanut"]
        assert me["address"] == "City centre, Pune"
        assert "password" not in str(me)


def test_wrong_password_and_unknown_email_look_the_same(client):
    body = signup_body()
    client.post("/api/auth/signup", json=body)
    wrong = client.post("/api/auth/login", json={"email": body["email"], "password": "wrong"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_email_can_be_used_once(client):
    body = signup_body()
    assert client.post("/api/auth/signup", json=body).status_code == 201
    again = client.post("/api/auth/signup", json=body | {"email": body["email"].upper()})
    assert again.status_code == 409
    assert again.json()["error"] == "EMAIL_TAKEN"


def test_only_hashes_are_stored(client, db):
    body = signup_body()
    token = client.post("/api/auth/signup", json=body).json()["token"]
    user = db.scalar(select(User).where(User.email == body["email"]))
    assert user.password_hash.startswith("$argon2id$")
    stored = db.scalars(select(Token.token_hash).where(Token.user_id == user.id)).all()
    assert stored == [hashlib.sha256(token.encode()).hexdigest()]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic abc"}])
@pytest.mark.parametrize("path", ["/api/me", "/api/restaurants", "/api/restaurants/R001/menu"])
def test_no_valid_token_means_401(client, headers, path):
    assert client.get(path, headers=headers).status_code == 401


def test_expired_token_is_refused(client, new_user, db):
    headers = new_user()
    assert client.get("/api/me", headers=headers).status_code == 200
    token_hash = hashlib.sha256(headers["Authorization"].removeprefix("Bearer ").encode()).hexdigest()
    db.get(Token, token_hash).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/me", headers=headers).status_code == 401


def test_eval_token_contract(client):
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 500}
    first, second = (client.post("/api/eval/token", json=body) for _ in range(2))
    assert first.status_code == 200
    assert list(first.json()) == ["token"]
    a, b = (client.get("/api/me", headers=bearer(r)).json() for r in (first, second))
    assert a["user_id"] != b["user_id"]
    assert {k: a[k] for k in body} == body


@pytest.mark.parametrize("body", [{"diet": "jain", "city": "Delhi"}, {"diet": "jain", "city": "Delhi", "allergens": None, "budget": None}])
def test_eval_token_optional_fields(client, body):
    me = client.get("/api/me", headers=bearer(client.post("/api/eval/token", json=body))).json()
    assert me["allergens"] == [] and me["budget"] is None


@pytest.mark.parametrize(
    "sent, stored",
    [
        ({}, "Bengaluru"),
        ({"city": None}, "Bengaluru"),
        ({"city": "Bangalore"}, "Bengaluru"),
        ({"city": " BANGALORE "}, "Bengaluru"),
        ({"city": "bengaluru"}, "Bengaluru"),
        ({"city": "pUNE"}, "Pune"),
    ],
)
def test_eval_token_is_relaxed_about_the_city(client, sent, stored):
    response = client.post("/api/eval/token", json={"diet": "veg"} | sent)
    assert client.get("/api/me", headers=bearer(response)).json()["city"] == stored


@pytest.mark.parametrize(
    "bad", [{"allergens": ["dust"]}, {"diet": "vegan"}, {"city": "Paris"}, {"city": ""}, {"city": 5}, {"budget": 0}, {"allergens": "peanut"}]
)
def test_eval_token_refuses_bad_values(client, bad):
    response = client.post("/api/eval/token", json={"diet": "veg", "city": "Pune"} | bad)
    assert response.status_code == 422


def test_two_users_are_kept_apart(client, new_user):
    asha, ravi = new_user(city="Pune", diet="veg"), new_user(city="Delhi", diet="nonveg")
    before = client.get("/api/me", headers=ravi).json()
    changed = client.patch("/api/me", headers=asha, json={"allergens": ["milk"], "address": "5 MG Road", "budget": 700})
    assert changed.json()["allergens"] == ["dairy"]
    assert client.get("/api/me", headers=asha).json() == changed.json()
    assert client.get("/api/me", headers=ravi).json() == before
    cities = lambda who: {r["city"] for r in client.get("/api/restaurants", headers=who).json()["restaurants"]}
    assert cities(asha) == {"Pune"} and cities(ravi) == {"Delhi"}


def test_profile_changes(client, new_user):
    headers = new_user(city="Pune", budget=500, allergens=["soy"])
    patch = lambda **body: client.patch("/api/me", headers=headers, json=body)
    assert patch(budget=None).json()["budget"] is None
    assert patch(address="5 MG Road").json()["address"] == "5 MG Road"
    moved = patch(city="Delhi").json()
    assert moved["address"] == "City centre, Delhi"
    assert moved["allergens"] == ["soy"]  # fields that were not sent stay the same
    assert patch(diet=None).status_code == 422
    assert patch(allergens=["dust"]).status_code == 422


def test_search_and_menu_over_http(client, new_user):
    headers = new_user(diet="veg", allergens=["peanut"])
    result = client.get(
        "/api/restaurants", headers=headers,
        params={"max_price": 300, "max_eta_minutes": 30, "min_spice": 3, "exclude_allergens": ["soy", "milk"]},
    ).json()
    assert 0 < result["total_dishes"] < 11
    assert client.get("/api/restaurants/R001/menu", headers=headers).json()["can_order"]
    missing = client.get("/api/restaurants/R999/menu", headers=headers)
    assert missing.status_code == 404 and missing.json()["error"] == "RESTAURANT_NOT_FOUND"
    assert client.get("/api/restaurants", headers=headers, params={"exclude_allergens": "dust"}).status_code == 422


def test_demo_accounts_are_repeatable(client, db):
    seed_demo_users(db)
    login = {"email": "veg@twiggy.example.com", "password": DEMO_PASSWORD}
    headers = {"Authorization": f"Bearer {client.post('/api/auth/login', json=login).json()['token']}"}
    client.patch("/api/me", json={"diet": "nonveg", "budget": 5}, headers=headers)
    seed_demo_users(db)
    profile = client.get("/api/me", headers=headers).json()
    assert (profile["diet"], profile["allergens"], profile["budget"]) == ("veg", ["peanut"], None)
