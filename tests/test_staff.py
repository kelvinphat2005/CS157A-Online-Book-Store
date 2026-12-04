"""Staff workflows, validation, access control, and protection against stale edits."""
from decimal import Decimal
import sqlite3
import time

from itsdangerous.timed import TimestampSigner
from mysql.connector import Error
import pytest

from app import staff_books
from conftest import TestCursor, sign_in, token
from staff_helpers import active_form, edit_book_form, hidden, new_book_form, quick_form


def rows(database, sql, args=()):
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, args)]


def change(database, sql, args=()):
    with sqlite3.connect(database) as connection:
        connection.execute(sql, args)


def writes(app):
    return [(sql, args) for connection in app.test_connections for sql, args in connection.queries
            if sql.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"}]


@pytest.fixture
def admin(client):
    assert sign_in(client, email="admin@example.test").status_code == 302
    return client


@pytest.mark.parametrize("method,path", [
    ("get", "/staff/"), ("get", "/staff/books/new"), ("get", "/staff/books/1/edit"),
    ("post", "/staff/books/new"), ("post", "/staff/books/1/edit"),
    ("post", "/staff/books/1/update"), ("post", "/staff/books/1/status"),
])
@pytest.mark.parametrize("member", ["guest", "customer"])
def test_every_staff_route_requires_an_admin(client, app, method, path, member):
    if member == "customer":
        sign_in(client)
    before = len(app.test_connections)
    response = getattr(client, method)(path)
    assert response.status_code == (403 if member == "customer" else 302)
    assert len(app.test_connections) == before and not writes(app)


@pytest.mark.parametrize("path", ["/staff/books/new", "/staff/books/1/edit",
                                  "/staff/books/1/update", "/staff/books/1/status"])
@pytest.mark.parametrize("csrf", ["", "wrong-token", "😈"])
def test_all_staff_mutations_require_csrf(admin, app, path, csrf):
    before = len(app.test_connections)
    response = admin.post(path, data={"csrf_token": csrf})
    assert response.status_code == 400
    assert len(app.test_connections) == before and not writes(app)


def test_inventory_has_all_books_and_working_controls(admin):
    response = admin.get("/staff/")
    assert response.status_code == 200
    assert 'href="/orders/manage"' in response.text and 'href="/staff/books/new"' in response.text
    assert "Hidden Draft" in response.text and "Inactive" in response.text
    assert response.text.count('class="staff-quick-form"') == 4
    assert 'action="/staff/books/1/status"' in response.text
    assert 'href="/staff/books/1/edit"' in response.text
    assert 'aria-current="page">Staff' in admin.get("/staff/books/new").text


def test_empty_inventory_has_an_add_book_link(admin, database):
    change(database, "DELETE FROM Books")
    response = admin.get("/staff/")
    assert response.status_code == 200 and "A fresh shelf" in response.text
    assert 'href="/staff/books/new"' in response.text


def test_create_book_is_visible_in_public_catalog_and_detail(admin, database):
    data = new_book_form(admin, title="  The Lantern Library  ", price="19.9", stock="008")
    response = admin.post("/staff/books/new", data=data)
    assert response.status_code == 302 and response.location == "/staff/"
    book = rows(database, "SELECT * FROM Books WHERE title='The Lantern Library'")[0]
    assert book["stock"] == 8 and Decimal(str(book["price"])) == Decimal("19.90")
    assert book["publisher"] == data["publisher"] and book["summary"] == data["summary"]
    assert all(value is not None for value in book.values())
    assert "The Lantern Library" in admin.get("/books/").text
    detail = admin.get(f'/books/{book["book_id"]}')
    assert detail.status_code == 200 and "Evening Press" in detail.text and "$19.90" in detail.text


def test_create_book_and_new_author_together(admin, database):
    data = new_book_form(admin, author_id="new", new_author="  Lucía Reader  ")
    assert admin.post("/staff/books/new", data=data).status_code == 302
    joined = rows(database, "SELECT b.title, a.name FROM Books b JOIN Authors a ON a.author_id=b.author_id WHERE b.title=?",
                  (data["title"],))
    assert joined == [{"title": data["title"], "name": "Lucía Reader"}]


def test_new_author_choice_reuses_existing_name_case_insensitively(admin, database):
    data = new_book_form(admin, author_id="new", new_author="ada writer")
    assert admin.post("/staff/books/new", data=data).status_code == 302
    assert len(rows(database, "SELECT * FROM Authors")) == 2
    assert rows(database, "SELECT author_id FROM Books WHERE title=?", (data["title"],))[0]["author_id"] == 1


@pytest.mark.parametrize("field,value", [
    ("title", ""), ("title", "   "), ("title", "t" * 256), ("title", "bad\x00title"),
    ("title", "two\nlines"), ("publisher", ""), ("publisher", "p" * 101),
    ("publisher", "bad\x7fpublisher"), ("summary", " "), ("summary", "s" * 5001),
    ("summary", "bad\x00summary"), ("author_id", ""), ("author_id", "0"),
    ("author_id", "-1"), ("author_id", "1 OR 1=1"), ("author_id", "99999999999"),
    ("is_active", "true"), ("is_active", ""), ("is_active", "2"),
])
def test_required_book_fields_and_lengths_are_enforced(admin, app, database, field, value):
    data = new_book_form(admin, **{field: value})
    before = len(writes(app))
    response = admin.post("/staff/books/new", data=data)
    assert response.status_code == 400 and f'id="{field}-error"' in response.text
    assert len(writes(app)) == before and len(rows(database, "SELECT * FROM Books")) == 4


@pytest.mark.parametrize("name", ["", " ", "a" * 101, "bad\nauthor", "bad\x00author"])
def test_new_author_name_is_validated(admin, database, name):
    data = new_book_form(admin, author_id="new", new_author=name)
    response = admin.post("/staff/books/new", data=data)
    assert response.status_code == 400 and 'id="new_author-error"' in response.text
    assert len(rows(database, "SELECT * FROM Authors")) == 2


@pytest.mark.parametrize("field", ["title", "publisher", "summary", "price", "stock", "author_id", "is_active"])
def test_omitted_fields_cannot_create_incomplete_books(admin, database, field):
    data = new_book_form(admin)
    del data[field]
    assert admin.post("/staff/books/new", data=data).status_code == 400
    assert len(rows(database, "SELECT * FROM Books")) == 4


@pytest.mark.parametrize("price", ["", "-1", "-0", "NaN", "nan", "Infinity", "-inf", "1e2",
                                    "2.675", "1,000.00", "100000000", "99999999.999", "１２.５０", ".99"])
@pytest.mark.parametrize("mode", ["new", "quick"])
def test_price_validation_rejects_nonfinite_invalid_or_out_of_range_values(admin, app, price, mode):
    data = new_book_form(admin, price=price) if mode == "new" else quick_form(admin, price=price)
    path = "/staff/books/new" if mode == "new" else "/staff/books/1/update"
    before = len(writes(app))
    response = admin.post(path, data=data)
    assert response.status_code == 400 and "two decimal places" in response.text
    assert len(writes(app)) == before


@pytest.mark.parametrize("stock", ["", "-1", "1.5", "1e2", "2147483648", "9" * 100,
                                    "NaN", "١٢", "1; DELETE FROM Books"])
def test_stock_validation_rejects_invalid_and_out_of_range_values(admin, app, stock):
    data = quick_form(admin, stock=stock)
    before = len(writes(app))
    response = admin.post("/staff/books/1/update", data=data)
    assert response.status_code == 400 and "whole stock quantity" in response.text
    assert len(writes(app)) == before


@pytest.mark.parametrize("price,stock", [("0", "0"), ("0.01", "1"), ("99999999.99", "2147483647")])
def test_valid_numeric_boundaries_are_saved_exactly(admin, database, price, stock):
    data = quick_form(admin, price=price, stock=stock)
    assert admin.post("/staff/books/1/update", data=data).status_code == 302
    book = rows(database, "SELECT price,stock FROM Books WHERE book_id=1")[0]
    assert Decimal(str(book["price"])) == Decimal(price) and book["stock"] == int(stock)


def test_edit_updates_all_book_details_and_can_change_author(admin, database):
    data = edit_book_form(admin, title="New Garden Paths", author_id="2", publisher="Revised Press",
                          summary="First line\r\nSecond line", stock="12", price="15.25", is_active="0")
    assert admin.post("/staff/books/1/edit", data=data).status_code == 302
    book = rows(database, "SELECT * FROM Books WHERE book_id=1")[0]
    assert (book["title"], book["author_id"], book["publisher"], book["summary"], book["stock"],
            str(book["price"]), book["is_active"]) == (
                "New Garden Paths", 2, "Revised Press", "First line\nSecond line", 12, "15.25", 0)
    assert admin.get("/books/1").status_code == 404


def test_edit_can_add_an_author_and_repair_legacy_empty_metadata(admin, database):
    data = edit_book_form(admin, 4, author_id="new", new_author="Casey Books",
                          publisher="Filled Press", summary="A complete description.")
    assert admin.post("/staff/books/4/edit", data=data).status_code == 302
    book = rows(database, "SELECT * FROM Books WHERE book_id=4")[0]
    assert all(value is not None for value in book.values())
    assert len(rows(database, "SELECT * FROM Authors WHERE name='Casey Books'")) == 1


def test_saving_unchanged_details_is_successful(admin):
    data = edit_book_form(admin)
    assert admin.post("/staff/books/1/edit", data=data).status_code == 302


def test_full_edit_validation_keeps_previous_record_and_user_input(admin, database):
    before = rows(database, "SELECT * FROM Books WHERE book_id=1")
    data = edit_book_form(admin, title="Keep my draft", price="NaN")
    response = admin.post("/staff/books/1/edit", data=data)
    assert response.status_code == 400 and 'value="Keep my draft"' in response.text
    assert rows(database, "SELECT * FROM Books WHERE book_id=1") == before


@pytest.mark.parametrize("mode", ["new", "edit"])
def test_nonexistent_author_is_rejected_without_orphan_records(admin, database, mode):
    before = rows(database, "SELECT * FROM Books")
    data = new_book_form(admin, author_id="999") if mode == "new" else edit_book_form(admin, author_id="999")
    path = "/staff/books/new" if mode == "new" else "/staff/books/1/edit"
    response = admin.post(path, data=data)
    assert response.status_code == 400 and "no longer available" in response.text
    assert rows(database, "SELECT * FROM Books") == before


def test_quick_update_cannot_change_metadata_or_availability(admin, database):
    data = quick_form(admin, title="Injected title", author_id="2", is_active="0", stock="7", price="4.99")
    assert admin.post("/staff/books/1/update", data=data).status_code == 302
    book = rows(database, "SELECT * FROM Books WHERE book_id=1")[0]
    assert (book["title"], book["author_id"], book["is_active"], book["stock"]) == ("Garden Paths", 1, 1, 7)


def test_deactivate_and_reactivate_preserve_reviews_carts_and_order_history(admin, database):
    change(database, "INSERT INTO Orders(order_id,member_id,fulfillment_type,fulfillment_address,total_cost,status,tax_amount,shipping_cost,checkout_token) VALUES (1,1,'pickup','Pickup desk',12.50,'pending',0,0,'historical')")
    change(database, "INSERT INTO OrderLine VALUES (1,1,1,12.50)")
    change(database, "INSERT INTO CartItems VALUES (1,1,2)")
    before = {table: rows(database, f"SELECT * FROM {table}") for table in ("Reviews", "Orders", "OrderLine", "CartItems")}
    assert admin.post("/staff/books/1/status", data=active_form(admin)).status_code == 302
    assert "Garden Paths" not in admin.get("/books/").text
    assert admin.get("/books/1").status_code == 404
    assert admin.get("/orders/1").status_code == 200
    for table, records in before.items():
        assert rows(database, f"SELECT * FROM {table}") == records
    assert admin.post("/staff/books/1/status", data=active_form(admin, active="1")).status_code == 302
    assert "Garden Paths" in admin.get("/books/").text
    assert "Lovely and calm" in admin.get("/books/1").text


def test_new_book_can_start_inactive(admin, database):
    data = new_book_form(admin, is_active="0")
    assert admin.post("/staff/books/new", data=data).status_code == 302
    assert data["title"] not in admin.get("/books/").text
    assert data["title"] in admin.get("/staff/").text


@pytest.mark.parametrize("active", ["", "2", "false", "-1", "1 OR 1=1"])
def test_availability_requires_a_known_value(admin, app, active):
    data = active_form(admin, active=active)
    before = len(writes(app))
    assert admin.post("/staff/books/1/status", data=data).status_code == 400
    assert len(writes(app)) == before


@pytest.mark.parametrize("path", ["edit", "update", "status"])
@pytest.mark.parametrize("value", ["", "tampered-token"])
def test_book_forms_require_a_valid_version_token(admin, app, path, value):
    data = edit_book_form(admin, book_token=value)
    data["is_active"] = "0"
    before = len(writes(app))
    assert admin.post(f"/staff/books/1/{path}", data=data).status_code == 400
    assert len(writes(app)) == before


def test_version_token_cannot_be_used_for_another_book(admin, database):
    before = rows(database, "SELECT * FROM Books WHERE book_id=2")
    assert admin.post("/staff/books/2/update", data=quick_form(admin)).status_code == 400
    assert rows(database, "SELECT * FROM Books WHERE book_id=2") == before


def test_version_token_is_bound_to_the_admin_who_opened_the_form(admin, app, database):
    data = quick_form(admin)
    change(database, "INSERT INTO Members(name,email,password_hash,role) SELECT 'Other admin','other@example.test',password_hash,'admin' FROM Members WHERE member_id=2")
    other = app.test_client()
    sign_in(other, email="other@example.test")
    data["csrf_token"] = token(other, "/staff/")
    before = rows(database, "SELECT * FROM Books")
    assert other.post("/staff/books/1/update", data=data).status_code == 400
    assert rows(database, "SELECT * FROM Books") == before


def test_expired_book_form_is_rejected(admin, monkeypatch, database):
    clock = [int(time.time())]
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: clock[0])
    data = quick_form(admin, stock="10")
    clock[0] += 7201
    assert admin.post("/staff/books/1/update", data=data).status_code == 400
    assert rows(database, "SELECT stock FROM Books WHERE book_id=1")[0]["stock"] == 20


@pytest.mark.parametrize("field,value", [("stock", 19), ("price", "14.75"), ("title", "Revised title"),
                                         ("author_id", 2), ("publisher", "New press"),
                                         ("summary", "New summary"), ("is_active", 0)])
def test_stale_edit_never_overwrites_changes_since_form_opened(admin, database, field, value):
    data = edit_book_form(admin, title="My pending draft", stock="30")
    change(database, f"UPDATE Books SET {field}=? WHERE book_id=1", (value,))
    before = rows(database, "SELECT * FROM Books WHERE book_id=1")
    response = admin.post("/staff/books/1/edit", data=data)
    assert response.status_code == 409 and "changed while the form was open" in response.text
    assert rows(database, "SELECT * FROM Books WHERE book_id=1") == before
    assert 'value="My pending draft"' in response.text


@pytest.mark.parametrize("path", ["update", "status"])
def test_quick_update_and_status_toggle_also_reject_stale_inventory(admin, database, path):
    data = quick_form(admin, stock="30") if path == "update" else active_form(admin)
    change(database, "UPDATE Books SET stock=19 WHERE book_id=1")
    response = admin.post(f"/staff/books/1/{path}", data=data)
    assert response.status_code == 409 and "changed while the form was open" in response.text
    assert rows(database, "SELECT stock,is_active FROM Books WHERE book_id=1") == [{"stock": 19, "is_active": 1}]


def test_conflicted_edit_refreshes_inventory_and_can_be_reviewed_and_saved(admin, database):
    data = edit_book_form(admin, title="My pending draft", stock="30")
    change(database, "UPDATE Books SET stock=19,price=13.75,is_active=0 WHERE book_id=1")
    response = admin.post("/staff/books/1/edit", data=data)
    assert response.status_code == 409 and 'name="stock" value="19"' in response.text
    assert 'name="price" value="13.75"' in response.text
    data.update(book_token=hidden(response, "book_token"), stock="19", price="13.75", is_active="0")
    assert admin.post("/staff/books/1/edit", data=data).status_code == 302
    assert rows(database, "SELECT title,stock FROM Books WHERE book_id=1") == [{"title": "My pending draft", "stock": 19}]


@pytest.mark.parametrize("path", ["edit", "update", "status"])
def test_a_removed_book_is_not_reported_as_successfully_updated(admin, database, path):
    data = edit_book_form(admin)
    change(database, "DELETE FROM Books WHERE book_id=1")
    assert admin.post(f"/staff/books/1/{path}", data=data).status_code == 404


def test_edit_missing_book_returns_404(admin):
    assert admin.get("/staff/books/999/edit").status_code == 404


@pytest.mark.parametrize("path", ["update", "status"])
def test_get_requests_cannot_modify_inventory(admin, database, path):
    before = rows(database, "SELECT * FROM Books")
    assert admin.get(f"/staff/books/1/{path}").status_code == 405
    assert rows(database, "SELECT * FROM Books") == before


def test_user_text_is_stored_as_data_and_escaped_on_staff_and_public_pages(admin, app, database):
    text = '<script>alert("x")</script>'
    title = "Reader's guide; DROP TABLE Books; --"
    data = new_book_form(admin, title=title, summary=text, author_id="new", new_author=text)
    assert admin.post("/staff/books/new", data=data).status_code == 302
    book = rows(database, "SELECT book_id FROM Books WHERE title=?", (title,))[0]
    for page in (admin.get("/staff/"), admin.get(f'/staff/books/{book["book_id"]}/edit'), admin.get(f'/books/{book["book_id"]}')):
        assert text not in page.text and "&lt;script&gt;" in page.text
    for statement, params in writes(app):
        assert "DROP TABLE" not in statement and text not in statement


@pytest.mark.parametrize("path", ["/staff/", "/staff/books/new", "/staff/books/1/edit"])
def test_database_outage_has_a_retry_message_instead_of_an_empty_inventory(admin, monkeypatch, path):
    def unavailable():
        raise Error("Private database details")
    monkeypatch.setattr(staff_books, "get_db", unavailable)
    response = admin.get(path)
    assert response.status_code == 503 and "Please try again shortly" in response.text
    assert "Private database details" not in response.text and "A fresh shelf" not in response.text


@pytest.mark.parametrize("mode", ["new", "edit"])
def test_failed_book_write_rolls_back_a_new_author_too(admin, database, monkeypatch, mode):
    data = new_book_form(admin, author_id="new", new_author="Rolled back author") if mode == "new" else edit_book_form(admin, author_id="new", new_author="Rolled back author")
    before_books = rows(database, "SELECT * FROM Books")
    original = TestCursor.execute
    def fail_book_write(cursor, sql, args=()):
        if sql.lstrip().startswith(("INSERT INTO Books", "UPDATE Books")):
            raise Error("Simulated write failure")
        return original(cursor, sql, args)
    monkeypatch.setattr(TestCursor, "execute", fail_book_write)
    path = "/staff/books/new" if mode == "new" else "/staff/books/1/edit"
    response = admin.post(path, data=data)
    assert response.status_code == 503
    assert rows(database, "SELECT * FROM Books") == before_books
    assert rows(database, "SELECT * FROM Authors WHERE name='Rolled back author'") == []


def test_staff_requests_close_their_connections_and_cursors(admin, app):
    admin.get("/staff/")
    admin.get("/staff/books/new")
    admin.post("/staff/books/1/update", data=quick_form(admin, stock="7"))
    assert all(connection.closed for connection in app.test_connections)
    assert all(cursor.closed for connection in app.test_connections for cursor in connection.cursors)
