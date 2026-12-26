"""Cart and order rules, tested over HTTP. Each test gets fresh users, so carts never mix."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.api.errors import STATUS_CODES
from app.db import SessionLocal
from app.models import Confirmation, Dish, Order, OrderItem, Restaurant, User, utcnow
from app.schemas import AddToCartIn, PlaceOrderIn
from app.services import cart, orders
from app.services.errors import ShopError

VEG = "D0001"  # Mysore Masala Dosa at R001, Bengaluru: veg, no allergens, ₹343


class Shopper:
    """A user with short helpers for the API."""

    def __init__(self, client, headers):
        self.client, self.headers = client, headers
        self.id = self.get("/api/me").json()["user_id"]

    def get(self, path):
        return self.client.get(path, headers=self.headers)

    def post(self, path, **body):
        return self.client.post(path, headers=self.headers, json=body)

    def profile(self, **changes):
        assert self.client.patch("/api/me", headers=self.headers, json=changes).status_code == 200

    def add(self, dish_id=VEG, **body):
        return self.post("/api/cart/items", dish_id=dish_id, **body)

    def cart(self):
        return self.get("/api/cart").json()

    def preview(self):
        response = self.post("/api/orders/preview")
        assert response.status_code == 200, response.text
        return response.json()

    def place(self, confirmation_id, **body):
        return self.post("/api/orders", confirmation_id=confirmation_id, **body)


@pytest.fixture
def shopper(client, new_user):
    return lambda **profile: Shopper(client, new_user(**profile))


@pytest.fixture
def order_count(db):
    def count(shopper):
        db.rollback()  # start a new read, so we see other sessions' commits
        return db.scalar(select(func.count()).select_from(Order).where(Order.user_id == shopper.id))

    return count


@pytest.fixture
def change_row(db):
    """Change a shared shop row for one test, then put it back."""
    undo = []

    def change(row, **values):
        undo.append((row, {name: getattr(row, name) for name in values}))
        for name, value in values.items():
            setattr(row, name, value)
        db.commit()

    yield change
    for row, values in reversed(undo):
        for name, value in values.items():
            setattr(row, name, value)
    db.commit()


def refused(response, code):
    assert response.json().get("error") == code, response.text
    assert response.status_code == STATUS_CODES.get(code, 409)
    return response.json()["message"]


def pick(db, *conditions, city="Bengaluru", is_open=True):
    query = select(Dish).join(Restaurant).where(Restaurant.city == city, Restaurant.is_open == is_open, *conditions)
    dish = db.scalar(query.order_by(Dish.id).limit(1))
    assert dish, "no such dish in the dataset"
    return dish


# --- Cart ---------------------------------------------------------------------------------


def test_add_set_and_remove(shopper):
    s = shopper()
    assert s.cart() == {"restaurant_id": None, "restaurant_name": None, "items": [], "total": 0, "eta_minutes": None, "outside_delivery_area": False, "problems": []}
    assert s.add().json()["total"] == 343
    assert s.add(quantity=2).json()["items"][0]["quantity"] == 3
    assert s.add(quantity=2, mode="set").json()["total"] == 686  # "make it two"
    assert s.add(quantity=0, mode="set").json()["items"] == []
    assert s.cart()["restaurant_id"] is None


def test_eta_uses_the_slowest_dish(shopper, db):
    s = shopper()
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == "R001").order_by(Dish.prep_minutes)).all()
    fast, slow = dishes[0], dishes[-1]
    assert fast.prep_minutes < slow.prep_minutes
    fast_eta = s.add(fast.id).json()["eta_minutes"]
    assert s.add(slow.id).json()["eta_minutes"] == fast_eta + slow.prep_minutes - fast.prep_minutes


@pytest.mark.parametrize(
    "body, code",
    [
        ({"quantity": 0}, "INVALID_QUANTITY"),
        ({"quantity": -1}, "INVALID_QUANTITY"),
        ({"quantity": -1, "mode": "set"}, "INVALID_QUANTITY"),
        ({"quantity": 21}, "QUANTITY_LIMIT"),
        ({"quantity": 20}, "QUANTITY_LIMIT"),  # 1 is already in the cart
        ({"quantity": 10**12, "mode": "set"}, "QUANTITY_LIMIT"),
        ({"dish_id": "D9999"}, "DISH_NOT_FOUND"),
        ({"exclude_allergens": ["dust"]}, "UNKNOWN_ALLERGEN"),
    ],
)
def test_refused_changes_leave_the_cart_alone(shopper, body, code):
    s = shopper()
    s.add()
    before = s.cart()
    refused(s.add(**body), code)
    assert s.cart() == before


def test_one_restaurant_per_cart(shopper, db):
    s = shopper()
    s.add()
    other = pick(db, Dish.restaurant_id != "R001")
    assert "Chaat Hub 1" in refused(s.add(other.id), "DIFFERENT_RESTAURANT")
    s.add(quantity=0, mode="set")
    assert s.add(other.id).status_code == 200


# --- Allergens and diet -------------------------------------------------------------------


@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_every_allergen_is_blocked(shopper, db, allergen):
    city = "Mumbai" if allergen == "shellfish" else "Bengaluru"
    s = shopper(allergens=[allergen], city=city)
    dish = pick(db, Dish.allergens.contains([allergen]), city=city)
    assert f"contains {allergen}" in refused(s.add(dish.id), "ALLERGEN_BLOCKED")
    refused(s.add(dish.id, exclude_allergens=[]), "ALLERGEN_BLOCKED")  # no way to switch it off
    assert s.cart()["items"] == []


def test_extra_allergens_block_too(shopper, db):
    dish = pick(db, Dish.allergens.contains(["dairy"]))
    s = shopper()
    refused(s.add(dish.id, exclude_allergens=["milk"]), "ALLERGEN_BLOCKED")
    assert s.add(dish.id).status_code == 200


@pytest.mark.parametrize(
    "diet, condition",
    [
        ("veg", Dish.veg_type == "nonveg"),
        ("veg", Dish.veg_type == "egg"),
        ("jain", (Dish.veg_type == "veg") & ~Dish.jain_friendly),
        ("eggetarian", Dish.veg_type == "nonveg"),
    ],
)
def test_diet_is_enforced(shopper, db, diet, condition):
    s = shopper(diet=diet)
    refused(s.add(pick(db, condition).id), "DIET_BLOCKED")
    assert s.cart()["items"] == []


def test_new_allergy_blocks_preview_and_place(shopper, db, order_count):
    s = shopper()
    dish = pick(db, Dish.allergens.contains(["dairy"]))
    s.add(dish.id)
    preview = s.preview()
    s.profile(allergens=["dairy"])
    refused(s.post("/api/orders/preview"), "ALLERGEN_BLOCKED")
    refused(s.place(preview["confirmation_id"]), "ALLERGEN_BLOCKED")
    assert order_count(s) == 0
    assert "contains dairy" in s.cart()["problems"][0]
    assert s.add(dish.id, quantity=0, mode="set").json()["items"] == []  # an unsafe dish can be removed


def test_new_diet_blocks_preview_and_place(shopper, db, order_count):
    s = shopper()
    s.add(pick(db, Dish.veg_type == "nonveg").id)
    preview = s.preview()
    s.profile(diet="veg")
    refused(s.post("/api/orders/preview"), "DIET_BLOCKED")
    refused(s.place(preview["confirmation_id"]), "DIET_BLOCKED")
    assert order_count(s) == 0


# --- Restaurants --------------------------------------------------------------------------


@pytest.mark.parametrize("rid", ["R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"])
def test_closed_restaurants_take_no_orders(shopper, db, rid):
    s = shopper(city=db.get(Restaurant, rid).city)
    dish = db.scalar(select(Dish).where(Dish.restaurant_id == rid).limit(1))
    refused(s.add(dish.id), "RESTAURANT_CLOSED")


def test_restaurant_closing_blocks_preview_and_place(shopper, db, change_row, order_count):
    s = shopper()
    s.add()
    preview = s.preview()
    change_row(db.get(Restaurant, "R001"), is_open=False)
    refused(s.post("/api/orders/preview"), "RESTAURANT_CLOSED")
    refused(s.place(preview["confirmation_id"]), "RESTAURANT_CLOSED")
    assert order_count(s) == 0


def test_another_city_can_be_carted_with_a_warning_but_never_ordered(shopper, order_count):
    s = shopper(city="Pune")
    added = s.add()
    assert added.status_code == 200
    cart = added.json()
    assert cart["outside_delivery_area"] is True
    assert "Bengaluru" in cart["problems"][0] and "Pune" in cart["problems"][0]
    assert cart["total"] == 343 and cart["eta_minutes"] is None
    refused(s.post("/api/orders/preview"), "WRONG_CITY")
    assert order_count(s) == 0


def test_other_checks_still_apply_in_another_city(shopper, db):
    s = shopper(city="Pune", diet="veg", allergens=["dairy"])
    refused(s.add(pick(db, Dish.allergens.contains(["dairy"])).id), "ALLERGEN_BLOCKED")
    refused(s.add(pick(db, Dish.veg_type == "nonveg", ~Dish.allergens.contains(["dairy"])).id), "DIET_BLOCKED")
    refused(shopper(city="Pune").add(pick(db, is_open=False).id), "RESTAURANT_CLOSED")
    assert s.cart()["items"] == []


def test_moving_city_after_the_preview_blocks_the_order(shopper, order_count):
    s = shopper()
    s.add()
    preview = s.preview()
    s.profile(city="Pune")
    refused(s.place(preview["confirmation_id"]), "WRONG_CITY")
    assert order_count(s) == 0
    assert s.cart()["outside_delivery_area"] is True


# --- Preview and place --------------------------------------------------------------------


def test_full_order(shopper, db, order_count):
    s = shopper(budget=1000)
    s.add(quantity=2)
    preview = s.preview()
    assert preview["total"] == 686 and preview["address"] == "City centre, Bengaluru"
    assert not preview["needs_extra_confirmation"]
    assert order_count(s) == 0  # a preview never orders anything
    placed = s.place(preview["confirmation_id"])
    assert placed.status_code == 201
    order = placed.json()
    assert order["status"] == "PLACED" and order["total"] == 686
    assert order["items"] == preview["items"]
    assert order_count(s) == 1
    assert s.cart()["items"] == []
    assert s.get("/api/orders/latest").json()["order_id"] == order["order_id"]


def test_empty_cart_cannot_be_previewed(shopper):
    refused(shopper().post("/api/orders/preview"), "CART_EMPTY")


def test_made_up_and_stolen_ids_look_the_same(shopper, order_count):
    owner, thief = shopper(), shopper()
    owner.add()
    thief.add()  # the same cart, so only ownership is different
    stolen = owner.preview()["confirmation_id"]
    message = refused(thief.place(stolen), "CONFIRMATION_INVALID")
    assert refused(thief.place("made-up"), "CONFIRMATION_INVALID") == message
    assert order_count(thief) == order_count(owner) == 0
    assert owner.place(stolen).status_code == 201  # the failed theft did not use it up


def test_expired_id(shopper, db, order_count):
    s = shopper()
    s.add()
    cid = s.preview()["confirmation_id"]
    row = db.get(Confirmation, cid)
    assert timedelta(minutes=9, seconds=50) < row.expires_at - utcnow() <= timedelta(minutes=10)
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    refused(s.place(cid), "CONFIRMATION_EXPIRED")
    assert order_count(s) == 0
    assert len(s.cart()["items"]) == 1


def test_reused_id(shopper, order_count):
    s = shopper()
    s.add()
    cid = s.preview()["confirmation_id"]
    assert s.place(cid).status_code == 201
    refused(s.place(cid), "CONFIRMATION_USED")
    s.add()  # even with the same cart again
    refused(s.place(cid), "CONFIRMATION_USED")
    assert order_count(s) == 1


def test_an_older_preview_cannot_order_a_refilled_cart(shopper, order_count):
    s = shopper()
    s.add()
    old, new = s.preview()["confirmation_id"], s.preview()["confirmation_id"]
    assert s.place(new).status_code == 201
    s.add()
    refused(s.place(old), "CONFIRMATION_USED")
    assert order_count(s) == 1


def test_changed_quantity_needs_a_new_preview(shopper, order_count):
    s = shopper()
    s.add()
    cid = s.preview()["confirmation_id"]
    s.add()
    refused(s.place(cid), "CART_CHANGED")
    assert order_count(s) == 0
    s.add(quantity=0, mode="set")
    refused(s.place(cid), "CART_CHANGED")  # and an emptied cart
    s.add(quantity=1)
    assert s.place(cid).status_code == 201  # back to exactly what was previewed


def test_changed_price_or_address_needs_a_new_preview(shopper, db, change_row, order_count):
    s = shopper()
    s.add()
    cid = s.preview()["confirmation_id"]
    s.profile(address="221B Baker Street")
    refused(s.place(cid), "CART_CHANGED")
    cid = s.preview()["confirmation_id"]
    change_row(db.get(Dish, VEG), price=344)
    refused(s.place(cid), "CART_CHANGED")
    assert order_count(s) == 0


# --- High value ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "budget, quantity, needs_extra",
    [
        (None, 5, False),  # ₹1715
        (None, 6, True),  # ₹2058, above ₹2000
        (343, 1, False),  # exactly the budget
        (342, 1, True),
        (5000, 6, True),  # a big budget does not lift the ₹2000 rule
    ],
)
def test_high_value_needs_a_second_yes(shopper, order_count, budget, quantity, needs_extra):
    s = shopper(budget=budget)
    s.add(quantity=quantity)
    preview = s.preview()
    assert preview["needs_extra_confirmation"] is needs_extra
    assert (preview["extra_confirmation_reason"] is not None) is needs_extra
    cid = preview["confirmation_id"]
    if needs_extra:
        refused(s.place(cid), "EXTRA_CONFIRMATION_REQUIRED")
        assert order_count(s) == 0
        assert s.place(cid, confirm_high_value=True).status_code == 201  # the ID was not used up
    else:
        assert s.place(cid).status_code == 201
    assert order_count(s) == 1


def test_exactly_2000_is_not_high_value(shopper, db, change_row):
    change_row(db.get(Dish, VEG), price=1000)
    s = shopper()
    s.add(quantity=2)
    assert s.preview()["total"] == 2000
    assert not s.preview()["needs_extra_confirmation"]


def test_lowering_the_budget_after_the_preview_counts(shopper):
    s = shopper(budget=1000)
    s.add()
    cid = s.preview()["confirmation_id"]
    s.profile(budget=100)
    refused(s.place(cid), "EXTRA_CONFIRMATION_REQUIRED")


# --- Two requests at once -----------------------------------------------------------------


def run_together(count, work):
    """Start `count` threads at the same moment, each with its own database connection."""
    barrier, results = threading.Barrier(count), []

    def run():
        with SessionLocal() as session:
            barrier.wait(timeout=10)
            try:
                results.append(work(session))
            except ShopError as error:
                results.append(error.code)

    threads = [threading.Thread(target=run) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(results) == count, "a thread crashed or hung"
    return results


def test_parallel_place_calls_create_one_order(shopper, order_count):
    for _ in range(5):
        s = shopper()
        s.add()
        cid = s.preview()["confirmation_id"]
        results = run_together(
            8, lambda session: orders.place_order(session, session.get(User, s.id), PlaceOrderIn(confirmation_id=cid))
        )
        assert results.count("CONFIRMATION_USED") == 7, results
        assert order_count(s) == 1


def test_parallel_adds_are_all_counted(shopper):
    """Without the lock in lock_user, two adds could read the same old quantity and lose one."""
    s = shopper()
    s.add()
    run_together(8, lambda session: cart.add_to_cart(session, session.get(User, s.id), AddToCartIn(dish_id=VEG)))
    assert s.cart()["items"][0]["quantity"] == 9


# --- Tracking, cancelling, isolation ------------------------------------------------------


@pytest.fixture
def placed(shopper, db):
    """A shopper with one order, and a way to pretend some seconds have passed."""
    s = shopper()
    s.add()
    order_id = s.place(s.preview()["confirmation_id"]).json()["order_id"]

    def age(seconds):
        db.get(Order, order_id).placed_at = utcnow() - timedelta(seconds=seconds)
        db.commit()

    return s, order_id, age


@pytest.mark.parametrize(
    "seconds, status, can_cancel",
    [
        (5, "PLACED", True),
        (25, "ACCEPTED", True),
        (45, "PREPARING", False),
        (65, "OUT_FOR_DELIVERY", False),
        (85, "DELIVERED", False),
        (99999, "DELIVERED", False),
    ],
)
def test_status_follows_the_clock_and_limits_cancelling(placed, seconds, status, can_cancel):
    s, order_id, age = placed
    age(seconds)
    tracked = s.get(f"/api/orders/{order_id}").json()
    assert (tracked["status"], tracked["can_cancel"]) == (status, can_cancel)
    response = s.post(f"/api/orders/{order_id}/cancel")
    if can_cancel:
        assert response.json()["status"] == "CANCELLED"
        age(99999)
        assert s.get(f"/api/orders/{order_id}").json()["status"] == "CANCELLED"
        refused(s.post(f"/api/orders/{order_id}/cancel"), "CANNOT_CANCEL")
    else:
        refused(response, "CANNOT_CANCEL")


def test_other_users_orders_do_not_exist(placed, shopper):
    owner, order_id, _ = placed
    stranger = shopper()
    refused(stranger.get(f"/api/orders/{order_id}"), "ORDER_NOT_FOUND")
    refused(stranger.post(f"/api/orders/{order_id}/cancel"), "ORDER_NOT_FOUND")
    refused(stranger.get("/api/orders/latest"), "ORDER_NOT_FOUND")
    assert owner.get(f"/api/orders/{order_id}").json()["status"] == "PLACED"


def test_carts_are_separate(shopper):
    a, b = shopper(), shopper()
    a.add()
    assert b.cart()["items"] == []


def test_old_orders_keep_their_price_and_name(placed, db, change_row):
    s, order_id, _ = placed
    change_row(db.get(Dish, VEG), price=999, name="Renamed")
    item = s.get(f"/api/orders/{order_id}").json()["items"][0]
    assert (item["name"], item["unit_price"]) == ("Mysore Masala Dosa", 343)
    assert db.scalar(select(OrderItem.price).where(OrderItem.order_id == order_id)) == 343


@pytest.mark.parametrize(
    "method, path",
    [("GET", "/api/cart"), ("POST", "/api/cart/items"), ("POST", "/api/orders/preview"), ("POST", "/api/orders"),
     ("GET", "/api/orders/latest"), ("GET", "/api/orders/x"), ("POST", "/api/orders/x/cancel")],
)
def test_everything_needs_a_token(client, method, path):
    body = {"dish_id": VEG, "confirmation_id": "x"} if method == "POST" else None
    assert client.request(method, path, json=body).status_code == 401
