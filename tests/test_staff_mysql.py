"""Staff persistence, transactions, and races against a real MySQL server.

Opt in with BOOKSTORE_TEST_MYSQL=1. Each test creates and removes only its own
random bookstore_staff_test_* database; the configured project database is unused.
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

from app import create_app
from commerce_helpers import checkout_form, post_form
from conftest import sign_in
from staff_helpers import active_form, edit_book_form, new_book_form, quick_form
from tax_helpers import install_tax_lookup

pytestmark = pytest.mark.skipif(os.environ.get("BOOKSTORE_TEST_MYSQL") != "1",
                                reason="Set BOOKSTORE_TEST_MYSQL=1 to use a real MySQL server.")


@pytest.fixture
def staff_mysql_app(password_hash, tmp_path):
    settings = dict(host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
                    port=int(os.environ.get("MYSQL_PORT", "3306")),
                    user=os.environ.get("MYSQL_USER", "root"),
                    password=os.environ.get("MYSQL_PASSWORD", ""))
    database = "bookstore_staff_test_" + uuid4().hex
    connection = mysql.connector.connect(**settings)
    cursor = connection.cursor()
    cursor.execute(f"CREATE DATABASE {database} CHARACTER SET utf8mb4")
    try:
        cursor.execute(f"USE {database}")
        source = (Path(__file__).resolve().parents[1] / "Schema.sql").read_text()
        source = re.sub(r"(?m)^--.*$", "", source)
        for statement in source.split(";"):
            if statement.strip():
                cursor.execute(statement)
        cursor.executemany(
            "INSERT INTO Members(member_id,name,email,password_hash,role) VALUES (%s,%s,%s,%s,%s)",
            [(1, "Customer Reader", "customer@example.test", password_hash, "customer"),
             (2, "Staff Reader", "admin@example.test", password_hash, "admin")],
        )
        cursor.execute("INSERT INTO Authors(author_id,name) VALUES (1,'Ada Writer')")
        cursor.execute("""INSERT INTO Books(book_id,title,author_id,publisher,summary,stock,price,is_active)
                          VALUES (1,'Garden Paths',1,'Leaf Press','A walk through gardens.',20,12.50,TRUE)""")
        cursor.execute("INSERT INTO Reviews(book_id,member_id,rating,review_text) VALUES (1,1,5,'Wonderful.')")
        connection.commit()
        app = create_app(dict(TESTING=True, SECRET_KEY="staff-mysql-tests-only", MYSQL_HOST=settings["host"],
                              MYSQL_PORT=settings["port"], MYSQL_USER=settings["user"], MYSQL_PASSWORD=settings["password"],
                              MYSQL_DATABASE=database, CHECKOUT_TAX_RATE="0.0825", DELIVERY_FEE="4.99",
                              BOOK_COVER_FOLDER=str(tmp_path / "covers")))
        app.staff_mysql_settings = dict(settings, database=database)
        install_tax_lookup(app)
        yield app
    finally:
        connection.rollback()
        cursor.execute(f"DROP DATABASE {database}")
        cursor.close()
        connection.close()


def records(app, sql, args=(), write=False):
    connection = mysql.connector.connect(**app.staff_mysql_settings)
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(sql, args)
        if write:
            connection.commit()
            return []
        return cursor.fetchall()
    finally:
        cursor.close()
        connection.close()


def logged_in(app, admin=True):
    client = app.test_client()
    email = "admin@example.test" if admin else "customer@example.test"
    assert sign_in(client, email=email).status_code == 302
    return client


def test_mysql_staff_creates_book_and_author_with_exact_price(staff_mysql_app):
    app = staff_mysql_app
    admin = logged_in(app)
    data = new_book_form(admin, author_id="new", new_author="Lucía Reader", price="19.90")
    assert admin.post("/staff/books/new", data=data).status_code == 302
    found = records(app, "SELECT b.*,a.name FROM Books b JOIN Authors a ON a.author_id=b.author_id WHERE title=%s", (data["title"],))[0]
    assert found["price"] == Decimal("19.90") and found["name"] == "Lucía Reader"
    assert all(value is not None for value in found.values())
    assert data["title"] in admin.get("/books/").text


def test_mysql_staff_saves_numeric_schema_limits(staff_mysql_app):
    admin = logged_in(staff_mysql_app)
    data = quick_form(admin, price="99999999.99", stock="2147483647")
    assert admin.post("/staff/books/1/update", data=data).status_code == 302
    assert records(staff_mysql_app, "SELECT price,stock FROM Books WHERE book_id=1") == [
        {"price": Decimal("99999999.99"), "stock": 2147483647}]


def test_mysql_competing_admin_saves_do_not_overwrite_each_other(staff_mysql_app):
    app = staff_mysql_app
    admins = [logged_in(app), logged_in(app)]
    forms = [quick_form(admins[0], stock="7", price="14.25"), quick_form(admins[1], stock="11", price="18.50")]
    barrier = Barrier(2)
    def save(index):
        barrier.wait(timeout=10)
        return admins[index].post("/staff/books/1/update", data=forms[index])
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, (0, 1)))
    assert sorted(response.status_code for response in responses) == [302, 409]
    winner = next(i for i, response in enumerate(responses) if response.status_code == 302)
    assert records(app, "SELECT stock,price FROM Books WHERE book_id=1") == [
        {"stock": int(forms[winner]["stock"]), "price": Decimal(forms[winner]["price"])}]


def test_mysql_old_staff_form_cannot_restore_stock_sold_by_checkout(staff_mysql_app):
    app = staff_mysql_app
    admin, customer = logged_in(app), logged_in(app, admin=False)
    old_form = quick_form(admin, stock="20", price="13.00")
    assert post_form(customer, "/cart/add/1", quantity="1").status_code == 302
    assert customer.post("/checkout/", data=checkout_form(customer)).status_code == 302
    response = admin.post("/staff/books/1/update", data=old_form)
    assert response.status_code == 409
    assert records(app, "SELECT stock,price FROM Books WHERE book_id=1") == [{"stock": 19, "price": Decimal("12.50")}]


def test_mysql_staff_price_change_invalidates_an_open_customer_quote(staff_mysql_app):
    app = staff_mysql_app
    admin, customer = logged_in(app), logged_in(app, admin=False)
    post_form(customer, "/cart/add/1", quantity="1")
    quote = checkout_form(customer)
    assert admin.post("/staff/books/1/update", data=quick_form(admin, price="15.00")).status_code == 302
    assert customer.post("/checkout/", data=quote).status_code == 409
    assert records(app, "SELECT * FROM Orders") == []
    assert records(app, "SELECT stock FROM Books WHERE book_id=1") == [{"stock": 20}]


def test_mysql_deactivation_preserves_history_and_blocks_new_checkout(staff_mysql_app):
    app = staff_mysql_app
    admin, customer = logged_in(app), logged_in(app, admin=False)
    post_form(customer, "/cart/add/1", quantity="1")
    ordered = customer.post("/checkout/", data=checkout_form(customer))
    assert ordered.status_code == 302
    post_form(customer, "/cart/add/1", quantity="1")
    quote = checkout_form(customer)
    assert admin.post("/staff/books/1/status", data=active_form(admin)).status_code == 302
    assert customer.post("/checkout/", data=quote).status_code == 409
    assert customer.get(ordered.location).status_code == 200
    assert len(records(app, "SELECT * FROM Reviews")) == 1
    assert len(records(app, "SELECT * FROM Orders")) == len(records(app, "SELECT * FROM OrderLine")) == 1
    assert records(app, "SELECT stock FROM Books WHERE book_id=1") == [{"stock": 19}]
    assert admin.post("/staff/books/1/status", data=active_form(admin, active="1")).status_code == 302
    assert customer.get("/books/1").status_code == 200


@pytest.mark.parametrize("mode", ["new", "edit"])
def test_mysql_failed_book_write_rolls_back_its_new_author(staff_mysql_app, mode):
    app = staff_mysql_app
    admin = logged_in(app)
    event = "INSERT" if mode == "new" else "UPDATE"
    records(app, f"CREATE TRIGGER fail_staff_write BEFORE {event} ON Books FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced staff test failure'", write=True)
    data = new_book_form(admin, author_id="new", new_author="Must roll back") if mode == "new" else edit_book_form(admin, author_id="new", new_author="Must roll back")
    path = "/staff/books/new" if mode == "new" else "/staff/books/1/edit"
    assert admin.post(path, data=data).status_code == 503
    assert records(app, "SELECT * FROM Authors WHERE name='Must roll back'") == []
    assert records(app, "SELECT title,stock,price FROM Books") == [
        {"title": "Garden Paths", "stock": 20, "price": Decimal("12.50")}]


def test_mysql_edit_keeps_the_original_order_price_snapshot(staff_mysql_app):
    app = staff_mysql_app
    admin, customer = logged_in(app), logged_in(app, admin=False)
    post_form(customer, "/cart/add/1", quantity="1")
    ordered = customer.post("/checkout/", data=checkout_form(customer))
    assert ordered.status_code == 302
    data = edit_book_form(admin, price="25.00", stock="19", summary="Updated description.")
    assert admin.post("/staff/books/1/edit", data=data).status_code == 302
    assert records(app, "SELECT price FROM OrderLine") == [{"price": Decimal("12.50")}]
    assert "$12.50" in customer.get(ordered.location).text


def test_mysql_staff_save_and_checkout_race_keep_inventory_consistent(staff_mysql_app):
    app = staff_mysql_app
    records(app, "UPDATE Books SET stock=1 WHERE book_id=1", write=True)
    admin, customer = logged_in(app), logged_in(app, admin=False)
    staff_form = quick_form(admin, stock="2")
    post_form(customer, "/cart/add/1", quantity="1")
    quote = checkout_form(customer)
    barrier = Barrier(2)
    def perform(kind):
        barrier.wait(timeout=10)
        return admin.post("/staff/books/1/update", data=staff_form) if kind == "staff" else customer.post("/checkout/", data=quote)
    with ThreadPoolExecutor(max_workers=2) as pool:
        staff_response, customer_response = list(pool.map(perform, ("staff", "checkout")))
    assert customer_response.status_code == 302 and staff_response.status_code in (302, 409)
    expected_stock = 1 if staff_response.status_code == 302 else 0
    assert records(app, "SELECT stock FROM Books WHERE book_id=1") == [{"stock": expected_stock}]
    assert len(records(app, "SELECT * FROM Orders")) == 1
