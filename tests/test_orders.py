"""Customers own their orders; staff transitions and cancellation preserve stock."""
import pytest

from commerce_helpers import execute, post_form, scalar, seed_order
from conftest import sign_in


def test_history_is_scoped_to_current_member(client, database):
    own = seed_order(database, member_id=1)
    other = seed_order(database, member_id=2)
    sign_in(client)
    response = client.get("/orders/")
    assert response.status_code == 200 and "Customer Reader" in response.text
    assert f'href="/orders/{own}"' in response.text
    assert f'href="/orders/{other}"' not in response.text


def test_order_detail_includes_saved_book_quantities_prices_and_fulfillment(client, database):
    order_id = seed_order(database)
    sign_in(client)
    response = client.get(f"/orders/{order_id}")
    assert response.status_code == 200
    assert "Garden Paths" in response.text and "Ada Writer" in response.text
    assert "$12.50" in response.text and "$25.00" in response.text
    assert "Store pickup" in response.text


def test_cross_member_detail_and_cancel_are_not_exposed(client, database):
    order_id = seed_order(database, member_id=2)
    sign_in(client)
    before = scalar(database, "SELECT stock FROM Books WHERE book_id=1")
    assert client.get(f"/orders/{order_id}").status_code == 404
    assert post_form(client, f"/orders/{order_id}/cancel", member_id="2").status_code == 404
    assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == "pending"
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == before


def test_unknown_order_is_404(client):
    sign_in(client)
    assert client.get("/orders/987654").status_code == 404
    assert post_form(client, "/orders/987654/cancel").status_code == 404


def test_customer_cancellation_preserves_order_and_restores_inventory_once(client, database):
    order_id = seed_order(database)
    sign_in(client)
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 18
    assert post_form(client, f"/orders/{order_id}/cancel").status_code == 302
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == "cancelled"
    assert scalar(database, "SELECT COUNT(*) FROM Orders") == 1
    assert scalar(database, "SELECT COUNT(*) FROM OrderLine") == 1
    assert post_form(client, f"/orders/{order_id}/cancel").status_code == 302
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


@pytest.mark.parametrize("status", ["processing", "ready", "shipped", "delivered", "picked_up"])
def test_customer_cannot_cancel_an_order_already_being_fulfilled(client, database, status):
    order_id = seed_order(database, status=status)
    sign_in(client)
    response = post_form(client, f"/orders/{order_id}/cancel")
    assert response.status_code == 409
    assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == status
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 18


def test_order_management_is_admin_only(client, database):
    order_id = seed_order(database)
    sign_in(client)
    assert client.get("/orders/manage").status_code == 403
    assert post_form(client, f"/orders/{order_id}/status", status="processing").status_code == 403
    assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == "pending"


@pytest.mark.parametrize("fulfillment_type,statuses", [
    ("pickup", ["processing", "ready", "picked_up"]),
    ("delivery", ["processing", "shipped", "delivered"]),
])
def test_admin_follows_pickup_or_delivery_status_progression(client, database, fulfillment_type, statuses):
    order_id = seed_order(database, fulfillment_type=fulfillment_type)
    sign_in(client, email="admin@example.test")
    assert client.get("/orders/manage").status_code == 200
    assert client.get(f"/orders/{order_id}").status_code == 200
    for status in statuses:
        response = post_form(client, f"/orders/{order_id}/status", status=status)
        assert response.status_code == 302, response.text
        assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == status
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 18


@pytest.mark.parametrize("fulfillment_type,status", [("pickup", "shipped"), ("delivery", "ready"), ("delivery", "delivered"), ("pickup", "picked_up")])
def test_admin_cannot_skip_or_cross_fulfillment_states(client, database, fulfillment_type, status):
    order_id = seed_order(database, fulfillment_type=fulfillment_type)
    sign_in(client, email="admin@example.test")
    response = post_form(client, f"/orders/{order_id}/status", status=status)
    assert response.status_code == 409
    assert scalar(database, "SELECT status FROM Orders WHERE order_id=?", (order_id,)) == "pending"


def test_admin_cancellation_during_processing_restores_stock_once(client, database):
    order_id = seed_order(database, status="processing")
    sign_in(client, email="admin@example.test")
    assert post_form(client, f"/orders/{order_id}/status", status="cancelled").status_code == 302
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert post_form(client, f"/orders/{order_id}/status", status="cancelled").status_code == 302
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


def test_order_address_is_escaped_on_detail(client, database):
    order_id = seed_order(database, fulfillment_type="delivery")
    execute(database, "UPDATE Orders SET fulfillment_address=? WHERE order_id=?", ("<script>privateAttack()</script>", order_id))
    sign_in(client)
    response = client.get(f"/orders/{order_id}")
    assert response.status_code == 200
    assert "<script>privateAttack()</script>" not in response.text
    assert "&lt;script&gt;privateAttack()&lt;/script&gt;" in response.text
