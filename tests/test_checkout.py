"""Checkout uses current server prices and commits each purchase atomically."""
from decimal import Decimal
import sqlite3

import pytest
from mysql.connector import Error

from conftest import TestCursor, register, sign_in, token
from commerce_helpers import checkout_form, execute, post_form, scalar


def test_empty_cart_cannot_check_out(client, database):
    sign_in(client)
    response = client.get("/checkout/")
    assert response.status_code == 302 and response.location.endswith("/cart/")
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0


@pytest.mark.parametrize("fulfillment_type,shipping,total", [("pickup", "0.00", "59.54"), ("delivery", "0.00", "59.54")])
def test_checkout_commits_order_lines_totals_stock_and_clears_cart(client, app, database, fulfillment_type, shipping, total):
    app.config.update(CHECKOUT_TAX_RATE="0.0825", DELIVERY_FEE="4.99", PICKUP_ADDRESS="Our bookstore pickup desk")
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    post_form(client, "/cart/add/2", quantity="1")
    data = checkout_form(client, fulfillment_type)
    data.update(total_cost="0.01", price="0.01", tax_amount="-100", member_id="2", status="delivered")
    response = client.post("/checkout/", data=data)
    assert response.status_code == 302
    assert response.location.startswith("/orders/")
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        order = dict(connection.execute("SELECT * FROM Orders").fetchone())
        lines = connection.execute("SELECT book_id,quantity,price FROM OrderLine ORDER BY book_id").fetchall()
        assert [tuple(row) for row in lines] == [(1, 2, 12.50), (2, 1, 30)]
        assert connection.execute("SELECT stock FROM Books WHERE book_id=1").fetchone()[0] == 18
        assert connection.execute("SELECT stock FROM Books WHERE book_id=2").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM CartItems WHERE member_id=1").fetchone()[0] == 0
    assert order["member_id"] == 1 and order["status"] == "pending"
    assert order["fulfillment_type"] == fulfillment_type
    assert (Decimal(str(order["total_cost"])) - Decimal(str(order["tax_amount"]))
            - Decimal(str(order["shipping_cost"]))) == Decimal("55.00")
    assert Decimal(str(order["tax_amount"])) == Decimal("4.54")
    assert Decimal(str(order["shipping_cost"])) == Decimal(shipping)
    assert Decimal(str(order["total_cost"])) == Decimal(total)
    expected_address = "Our bookstore pickup desk" if fulfillment_type == "pickup" else "22 Reader Lane, San Jose, CA 95112"
    assert order["fulfillment_address"] == expected_address
    receipt = client.get(response.location)
    assert receipt.status_code == 200
    assert "Garden Paths" in receipt.text and "Ocean Notes" in receipt.text
    assert f"${total}" in receipt.text


def test_tax_uses_decimal_half_up_rounding(client, app, database):
    app.config.update(CHECKOUT_TAX_RATE="0.10", DELIVERY_FEE="0.00")
    execute(database, "UPDATE Books SET price=0.05 WHERE book_id=1")
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    response = client.post("/checkout/", data=checkout_form(client))
    assert response.status_code == 302
    assert Decimal(str(scalar(database, "SELECT tax_amount FROM Orders"))) == Decimal("0.01")
    assert Decimal(str(scalar(database, "SELECT total_cost FROM Orders"))) == Decimal("0.06")


@pytest.mark.parametrize("values", [
    {"fulfillment_type": "drone"},
    {"fulfillment_type": ""},
    {"fulfillment_type": "delivery", "fulfillment_address": ""},
    {"fulfillment_type": "delivery", "fulfillment_address": "   "},
    {"fulfillment_type": "delivery", "fulfillment_address": "x" * 256},
])
def test_invalid_fulfillment_keeps_cart_and_inventory(client, database, values):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    data = checkout_form(client)
    data.update(values)
    response = client.post("/checkout/", data=data)
    assert response.status_code == 400
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 2
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


@pytest.mark.parametrize("field", ["quote_token", "checkout_token"])
@pytest.mark.parametrize("value", ["", "tampered-not-issued-by-server"])
def test_missing_or_tampered_checkout_tokens_never_place_order(client, database, field, value):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    data = checkout_form(client)
    data[field] = value
    response = client.post("/checkout/", data=data)
    assert response.status_code in (400, 409)
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


def test_replayed_checkout_creates_exactly_one_order(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    data = checkout_form(client)
    first = client.post("/checkout/", data=data)
    assert first.status_code == 302
    second = client.post("/checkout/", data=data)
    assert second.status_code == 302 and second.location == first.location
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 1
    assert scalar(database, "SELECT COUNT(*) FROM OrderLine") == 1
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 18


def test_old_checkout_retry_does_not_consume_a_new_cart(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    original_form = checkout_form(client)
    first = client.post("/checkout/", data=original_form)
    assert first.status_code == 302
    post_form(client, "/cart/add/2", quantity="1")
    replay = client.post("/checkout/", data=original_form)
    assert replay.status_code == 302 and replay.location == first.location
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 1
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=2") == 1
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=2") == 3


@pytest.mark.parametrize("change", ["price", "quantity", "tax", "shipping"])
def test_stale_quote_requires_review_before_ordering(client, app, database, change):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    data = checkout_form(client)
    if change == "price":
        execute(database, "UPDATE Books SET price=15.00 WHERE book_id=1")
    elif change == "quantity":
        post_form(client, "/cart/update/1", quantity="2")
    elif change == "tax":
        app.config["CHECKOUT_TAX_RATE"] = "0.1234"
    else:
        app.config["DELIVERY_FEE"] = "12.34"
    response = client.post("/checkout/", data=data)
    assert response.status_code == 409
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


@pytest.mark.parametrize("statement", [
    "UPDATE Books SET stock=0 WHERE book_id=1",
    "UPDATE Books SET is_active=FALSE WHERE book_id=1",
])
def test_inventory_changes_after_review_cannot_oversell(client, database, statement):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    data = checkout_form(client)
    execute(database, statement)
    response = client.post("/checkout/", data=data)
    assert response.status_code == 409
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 2


def test_checkout_failure_rolls_back_order_lines_stock_and_cart(client, database, monkeypatch):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    post_form(client, "/cart/add/2", quantity="1")
    data = checkout_form(client)
    original = TestCursor.execute
    inserted = []
    def fail_second_line(self, statement, params=()):
        if "INSERT INTO ORDERLINE" in " ".join(statement.upper().split()):
            inserted.append(params)
            if len(inserted) == 2:
                raise Error("simulated-write-failure-private-details")
        return original(self, statement, params)
    monkeypatch.setattr(TestCursor, "execute", fail_second_line)
    response = client.post("/checkout/", data=data)
    assert len(inserted) == 2
    assert response.status_code == 503
    assert "simulated-write-failure-private-details" not in response.text
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT COUNT(*) FROM OrderLine") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=2") == 3
    assert scalar(database, "SELECT COUNT(*) FROM CartItems WHERE member_id=1") == 2


def test_receipt_preserves_purchase_prices_after_catalog_and_fee_changes(client, app, database):
    app.config.update(CHECKOUT_TAX_RATE="0.10", DELIVERY_FEE="4.99")
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    response = client.post("/checkout/", data=checkout_form(client, "delivery"))
    assert response.status_code == 302
    execute(database, "UPDATE Books SET price=99.99 WHERE book_id=1")
    app.config.update(CHECKOUT_TAX_RATE="0.50", DELIVERY_FEE="50.00")
    receipt = client.get(response.location)
    assert receipt.status_code == 200
    assert "$12.50" in receipt.text and "$32.99" in receipt.text
    assert "$99.99" not in receipt.text and "$50.00" not in receipt.text


def test_checkout_quote_is_bound_to_member(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    first_member_quote = checkout_form(client)
    post_form(client, "/auth/logout")
    register(client, name="Another Reader", email="another@example.test")
    sign_in(client, email="another@example.test")
    post_form(client, "/cart/add/1", quantity="1")
    first_member_quote["csrf_token"] = token(client, "/")
    response = client.post("/checkout/", data=first_member_quote)
    assert response.status_code in (400, 409)
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0


@pytest.mark.parametrize("setting,value", [
    ("CHECKOUT_TAX_RATE", "NaN"), ("CHECKOUT_TAX_RATE", "1.10"),
    ("DELIVERY_FEE", "-0.01"), ("PICKUP_ADDRESS", ""),
])
def test_invalid_server_pricing_configuration_shows_safe_error(client, app, database, setting, value):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    app.config[setting] = value
    response = client.get("/checkout/")
    assert response.status_code == 503
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


def test_delivery_get_preference_does_not_validate_address_before_submission(client):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    response = client.get("/checkout/", query_string={"fulfillment_type": "delivery"})
    assert response.status_code == 200
    assert "Enter a delivery address using" not in response.text


@pytest.mark.parametrize("fulfillment_type,expected", [("pickup", 302), ("delivery", 409)])
def test_checkout_enforces_money_limit_for_selected_fulfillment_only(client, app, database, fulfillment_type, expected):
    app.config.update(CHECKOUT_TAX_RATE="0.00", DELIVERY_FEE="4.99", FREE_DELIVERY_OVER="99999999.99")
    execute(database, "UPDATE Books SET price=99999999.99 WHERE book_id=1")
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    response = client.post("/checkout/", data=checkout_form(client, fulfillment_type))
    assert response.status_code == expected
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == (1 if fulfillment_type == "pickup" else 0)
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == (19 if fulfillment_type == "pickup" else 20)


def test_multiline_delivery_address_is_normalized_and_saved(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="1")
    address = "123 Reader Lane\r\nApt 4"
    data = checkout_form(client, "delivery", fulfillment_address=address)
    response = client.post("/checkout/", data=data)
    assert response.status_code == 302
    saved = scalar(database, "SELECT fulfillment_address FROM Orders")
    assert saved == "123 Reader Lane Apt 4, San Jose, CA 95112"
    receipt = client.get(response.location)
    assert receipt.status_code == 200 and saved in receipt.text
