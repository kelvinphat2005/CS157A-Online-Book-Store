"""Real MySQL transactions, locking and upgrades in disposable databases.

Set BOOKSTORE_TEST_MYSQL=1 and MYSQL_HOST/PORT/USER/PASSWORD. These tests create
random bookstore_commerce_test_* databases and drop only their own databases.
SQLite behavior tests deliberately do not claim to prove concurrency safety.
"""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from pathlib import Path
import re
from threading import Barrier
from uuid import uuid4

import mysql.connector
import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from commerce_helpers import checkout_form, post_form
from conftest import PASSWORD, sign_in
from tax_helpers import install_tax_lookup

pytestmark = pytest.mark.skipif(
    os.environ.get("BOOKSTORE_TEST_MYSQL") != "1",
    reason="Set BOOKSTORE_TEST_MYSQL=1 to exercise a real MySQL server.",
)


@pytest.fixture
def commerce_mysql_app(tmp_path):
    settings = {
        "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("MYSQL_PORT", "3306")),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
    }
    database = "bookstore_commerce_test_" + uuid4().hex
    connection = mysql.connector.connect(**settings)
    cursor = connection.cursor()
    cursor.execute(f"CREATE DATABASE {database}")
    cursor.execute(f"USE {database}")
    try:
        source = (Path(__file__).resolve().parents[1] / "Schema.sql").read_text()
        source = re.sub(r"(?m)^--.*$", "", source)
        for statement in source.split(";"):
            if statement.strip():
                cursor.execute(statement)
        password_hash = generate_password_hash(PASSWORD)
        cursor.executemany(
            "INSERT INTO Members(member_id,name,email,password_hash,role) VALUES (%s,%s,%s,%s,%s)",
            [(1, "Customer Reader", "customer@example.test", password_hash, "customer"),
             (2, "Other Reader", "other@example.test", password_hash, "customer"),
             (3, "Staff Reader", "admin@example.test", password_hash, "admin")],
        )
        cursor.execute("INSERT INTO Authors(author_id,name) VALUES (1,'Ada Writer')")
        cursor.executemany(
            """INSERT INTO Books(book_id,title,author_id,publisher,summary,stock,is_active,price)
               VALUES (%s,%s,1,'Leaf Press','Sample book',20,TRUE,%s)""",
            [(1, "Garden Paths", "12.50"), (2, "Ocean Notes", "30.00")],
        )
        connection.commit()
        application = create_app({
            "TESTING": True, "SECRET_KEY": "commerce-test-key-only",
            "MYSQL_HOST": settings["host"], "MYSQL_PORT": settings["port"],
            "MYSQL_USER": settings["user"], "MYSQL_PASSWORD": settings["password"],
            "MYSQL_DATABASE": database, "CHECKOUT_TAX_RATE": "0.0825",
            "DELIVERY_FEE": "4.99", "PICKUP_ADDRESS": "Bookstore pickup desk",
            "BOOK_COVER_FOLDER": str(tmp_path / "covers"),
        })
        application.commerce_mysql_settings = dict(settings, database=database)
        install_tax_lookup(application)
        yield application
    finally:
        connection.rollback()
        cursor.execute(f"DROP DATABASE {database}")
        cursor.close()
        connection.close()


def db_rows(application, statement, params=(), *, write=False):
    connection = mysql.connector.connect(**application.commerce_mysql_settings)
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(statement, params)
        if write:
            connection.commit()
            return []
        return cursor.fetchall()
    finally:
        cursor.close()
        connection.close()


def one_value(application, statement):
    row = db_rows(application, statement)[0]
    return next(iter(row.values()))


def logged_in(application, email="customer@example.test"):
    client = application.test_client()
    assert sign_in(client, email=email).status_code == 302
    return client


def duplicate_browser(application, client):
    copied = application.test_client()
    copied.set_cookie("session", client.get_cookie("session").value)
    return copied


def race(requests):
    barrier = Barrier(len(requests))
    def run(client, path, data):
        barrier.wait(timeout=15)
        return client.post(path, data=data)
    with ThreadPoolExecutor(max_workers=len(requests)) as executor:
        futures = [executor.submit(run, *request) for request in requests]
        return [future.result(timeout=30) for future in futures]


def test_mysql_checkout_uses_real_schema_and_persisted_snapshots(commerce_mysql_app):
    app = commerce_mysql_app
    client = logged_in(app)
    assert post_form(client, "/cart/add/1", quantity="2").status_code == 302
    assert post_form(client, "/cart/add/2", quantity="1").status_code == 302
    response = client.post("/checkout/", data=checkout_form(client, "delivery"))
    assert response.status_code == 302
    order = db_rows(app, "SELECT * FROM Orders")[0]
    assert order["total_cost"] == Decimal("59.54")
    assert order["tax_amount"] == Decimal("4.54")
    assert order["shipping_cost"] == Decimal("0.00")
    assert one_value(app, "SELECT COUNT(*) FROM OrderLine") == 2
    assert one_value(app, "SELECT COUNT(*) FROM CartItems") == 0
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=1") == 18
    assert client.get(response.location).status_code == 200


def test_mysql_two_customers_cannot_purchase_the_same_last_copy(commerce_mysql_app):
    app = commerce_mysql_app
    db_rows(app, "UPDATE Books SET stock=1 WHERE book_id=1", write=True)
    first, second = logged_in(app), logged_in(app, "other@example.test")
    for client in (first, second):
        assert post_form(client, "/cart/add/1", quantity="1").status_code == 302
    forms = checkout_form(first), checkout_form(second)
    responses = race([(first, "/checkout/", forms[0]), (second, "/checkout/", forms[1])])
    assert sorted(response.status_code for response in responses) == [302, 409]
    assert one_value(app, "SELECT COUNT(*) FROM Orders") == 1
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=1") == 0
    assert one_value(app, "SELECT SUM(quantity) FROM OrderLine") == 1
    assert one_value(app, "SELECT COUNT(*) FROM CartItems") == 1


def test_mysql_simultaneous_duplicate_submit_creates_only_one_order(commerce_mysql_app):
    app = commerce_mysql_app
    client = logged_in(app)
    post_form(client, "/cart/add/1", quantity="2")
    data = checkout_form(client)
    copied = duplicate_browser(app, client)
    responses = race([(client, "/checkout/", data), (copied, "/checkout/", data)])
    assert [response.status_code for response in responses] == [302, 302]
    assert responses[0].location == responses[1].location
    assert one_value(app, "SELECT COUNT(*) FROM Orders") == 1
    assert one_value(app, "SELECT COUNT(*) FROM OrderLine") == 1
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=1") == 18


def test_mysql_transaction_failure_rolls_back_every_write(commerce_mysql_app):
    app = commerce_mysql_app
    client = logged_in(app)
    post_form(client, "/cart/add/1", quantity="2")
    post_form(client, "/cart/add/2", quantity="1")
    data = checkout_form(client)
    db_rows(app, """
        CREATE TRIGGER reject_second_orderline BEFORE INSERT ON OrderLine
        FOR EACH ROW BEGIN
            IF NEW.book_id=2 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='test-only-orderline-rejection';
            END IF;
        END
    """, write=True)
    response = client.post("/checkout/", data=data)
    assert response.status_code == 503
    assert "test-only-orderline-rejection" not in response.text
    assert one_value(app, "SELECT COUNT(*) FROM Orders") == 0
    assert one_value(app, "SELECT COUNT(*) FROM OrderLine") == 0
    assert one_value(app, "SELECT COUNT(*) FROM CartItems") == 2
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=2") == 20


def test_mysql_concurrent_cancel_restock_happens_once(commerce_mysql_app):
    app = commerce_mysql_app
    client = logged_in(app)
    post_form(client, "/cart/add/1", quantity="2")
    ordered = client.post("/checkout/", data=checkout_form(client))
    assert ordered.status_code == 302
    order_id = one_value(app, "SELECT order_id FROM Orders")
    with client.session_transaction() as session:
        data = {"csrf_token": session["_csrf_token"]}
    copied = duplicate_browser(app, client)
    responses = race([
        (client, f"/orders/{order_id}/cancel", data),
        (copied, f"/orders/{order_id}/cancel", data),
    ])
    assert [response.status_code for response in responses] == [302, 302]
    assert one_value(app, "SELECT stock FROM Books WHERE book_id=1") == 20
    assert one_value(app, "SELECT status FROM Orders") == "cancelled"
    assert one_value(app, "SELECT COUNT(*) FROM OrderLine") == 1


def test_mysql_upgrade_is_repeatable_and_preserves_books_orders_and_carts(commerce_mysql_app):
    app = commerce_mysql_app
    client = logged_in(app)
    post_form(client, "/cart/add/1", quantity="1")
    ordered = client.post("/checkout/", data=checkout_form(client))
    post_form(client, "/cart/add/2", quantity="2")
    expected = [one_value(app, f"SELECT COUNT(*) FROM {table}") for table in ("Books", "Members", "Orders", "OrderLine", "CartItems")]
    for _ in range(2):
        result = app.test_cli_runner().invoke(args=["upgrade-commerce"])
        assert result.exit_code == 0, result.output
    actual = [one_value(app, f"SELECT COUNT(*) FROM {table}") for table in ("Books", "Members", "Orders", "OrderLine", "CartItems")]
    assert actual == expected
    assert client.get(ordered.location).status_code == 200
    assert one_value(app, "SELECT quantity FROM CartItems WHERE book_id=2") == 2


def test_mysql_upgrade_accepts_original_schema_without_dropping_historical_orders(commerce_mysql_app):
    app = commerce_mysql_app
    app.config["CHECKOUT_TAX_RATE"] = "0.00"
    client = logged_in(app)
    post_form(client, "/cart/add/1", quantity="2")
    ordered = client.post("/checkout/", data=checkout_form(client))
    assert ordered.status_code == 302
    db_rows(app, "DROP TABLE CartItems", write=True)
    # The original schema's FK owns a member_id index. Preserve that support
    # before removing the newer composite index during this downgrade fixture.
    db_rows(app, "CREATE INDEX ix_original_orders_member ON Orders(member_id)", write=True)
    db_rows(app, "ALTER TABLE Orders DROP INDEX ix_orders_checkout", write=True)
    db_rows(app, "ALTER TABLE Orders DROP COLUMN tax_amount, DROP COLUMN shipping_cost, DROP COLUMN checkout_token", write=True)
    for _ in range(2):
        result = app.test_cli_runner().invoke(args=["upgrade-commerce"])
        assert result.exit_code == 0, result.output
    assert one_value(app, "SELECT COUNT(*) FROM Members") == 3
    assert one_value(app, "SELECT COUNT(*) FROM Books") == 2
    assert one_value(app, "SELECT COUNT(*) FROM Orders") == 1
    assert one_value(app, "SELECT COUNT(*) FROM OrderLine") == 1
    assert one_value(app, "SELECT total_cost FROM Orders") == Decimal("25.00")
    assert one_value(app, "SELECT tax_amount FROM Orders") == Decimal("0.00")
    assert one_value(app, "SELECT shipping_cost FROM Orders") == Decimal("0.00")
    assert client.get(ordered.location).status_code == 200
    assert post_form(client, "/cart/add/2", quantity="1").status_code == 302
