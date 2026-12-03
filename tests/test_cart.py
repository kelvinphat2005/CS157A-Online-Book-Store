"""Persistent per-member cart behavior, stock validation and form protection."""
import pytest
from mysql.connector import Error

from app import db as db_module
from commerce_helpers import execute, post_form, scalar
from conftest import register, sign_in


@pytest.mark.parametrize("path", ["/cart/", "/checkout/", "/orders/", "/orders/1"])
def test_commerce_requires_login(client, path):
    response = client.get(path)
    assert response.status_code == 302
    assert "/auth/login?next=" in response.location


def test_empty_cart_has_browse_action(client):
    sign_in(client)
    response = client.get("/cart/")
    assert response.status_code == 200
    assert 'href="/books/"' in response.text
    assert "empty" in response.text.lower()


def test_add_merges_then_update_remove_and_clear(client, database):
    sign_in(client)
    assert post_form(client, "/cart/add/1", quantity="2").status_code == 302
    assert post_form(client, "/cart/add/1", quantity="3").status_code == 302
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 5
    assert scalar(database, "SELECT COUNT(*) FROM CartItems") == 1
    response = client.get("/cart/")
    assert "Garden Paths" in response.text and "$62.50" in response.text
    assert post_form(client, "/cart/update/1", quantity="4").status_code == 302
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 4
    assert post_form(client, "/cart/add/2", quantity="1").status_code == 302
    assert post_form(client, "/cart/remove/1").status_code == 302
    assert scalar(database, "SELECT COUNT(*) FROM CartItems") == 1
    assert post_form(client, "/cart/clear").status_code == 302
    assert scalar(database, "SELECT COUNT(*) FROM CartItems") == 0
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


@pytest.mark.parametrize("quantity", ["", "0", "-1", "1.5", "1e2", "abc", "100", "999999999999999999", "1; DROP TABLE Books"])
def test_invalid_quantities_do_not_change_cart(client, database, quantity):
    sign_in(client)
    response = post_form(client, "/cart/add/1", quantity=quantity)
    assert response.status_code == 400
    assert scalar(database, "SELECT COUNT(*) FROM CartItems") == 0
    assert scalar(database, "SELECT COUNT(*) FROM Books") == 4


@pytest.mark.parametrize("book_id,quantity,expected", [(999, "1", 404), (3, "1", 404), (4, "1", 409), (2, "4", 409)])
def test_missing_inactive_and_overstock_cannot_be_added(client, database, book_id, quantity, expected):
    sign_in(client)
    assert post_form(client, f"/cart/add/{book_id}", quantity=quantity).status_code == expected
    assert scalar(database, "SELECT COUNT(*) FROM CartItems") == 0


def test_addition_checks_combined_quantity_and_update_preserves_prior_value(client, database):
    sign_in(client)
    post_form(client, "/cart/add/2", quantity="2")
    assert post_form(client, "/cart/add/2", quantity="2").status_code == 409
    assert post_form(client, "/cart/update/2", quantity="4").status_code == 409
    assert post_form(client, "/cart/update/2", quantity="0").status_code == 400
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=2") == 2


@pytest.mark.parametrize("path", ["/cart/add/1", "/cart/update/1", "/cart/remove/1", "/cart/clear", "/checkout/", "/orders/1/cancel", "/orders/1/status"])
@pytest.mark.parametrize("csrf", ["", "not-this-session", "😈"])
def test_every_commerce_mutation_requires_csrf(client, path, csrf):
    sign_in(client)
    response = client.post(path, data={"csrf_token": csrf, "quantity": "1"})
    assert response.status_code == 400


def test_cart_survives_logout_and_is_isolated_from_another_account(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    post_form(client, "/auth/logout")
    assert register(client, email="other@example.test", name="Other Reader").status_code == 302
    sign_in(client, email="other@example.test")
    assert "Garden Paths" not in client.get("/cart/").text
    post_form(client, "/cart/add/2", quantity="1")
    post_form(client, "/cart/remove/1")
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 2
    post_form(client, "/auth/logout")
    sign_in(client)
    text = client.get("/cart/").text
    assert "Garden Paths" in text and "Ocean Notes" not in text


def test_changed_availability_is_visible_without_losing_cart(client, database):
    sign_in(client)
    post_form(client, "/cart/add/1", quantity="2")
    execute(database, "UPDATE Books SET stock=0 WHERE book_id=1")
    response = client.get("/cart/")
    assert response.status_code == 200 and "Garden Paths" in response.text
    assert scalar(database, "SELECT quantity FROM CartItems WHERE member_id=1 AND book_id=1") == 2


def test_database_failure_is_retryable_and_does_not_leak_details(client, monkeypatch):
    sign_in(client)
    def unavailable(**settings):
        raise Error("private-db-password-and-host")
    monkeypatch.setattr(db_module.mysql.connector, "connect", unavailable)
    for path in ("/cart/", "/orders/"):
        response = client.get(path)
        assert response.status_code == 503
        assert "private-db-password-and-host" not in response.text
