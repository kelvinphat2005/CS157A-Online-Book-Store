"""Real MySQL cover persistence, file rollback, migration, and pricing checks."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
import os
from threading import Barrier

import pytest

from commerce_helpers import checkout_form, post_form
from staff_helpers import edit_book_form, new_book_form
from test_book_covers import cover_files, picture
from test_staff_mysql import staff_mysql_app, logged_in, records

pytestmark = pytest.mark.skipif(os.environ.get("BOOKSTORE_TEST_MYSQL") != "1",
                                reason="Set BOOKSTORE_TEST_MYSQL=1 to use a real MySQL server.")


@pytest.fixture
def shop(staff_mysql_app):
    staff_mysql_app.config.update(CHECKOUT_TAX_RATE="0.10", FREE_DELIVERY_OVER="30.00", DELIVERY_TAXABLE=True, DELIVERY_FEE="10.00")
    return staff_mysql_app


def test_mysql_cover_filename_and_image_are_persisted_and_served(shop):
    admin = logged_in(shop)
    data = new_book_form(admin, author_id="new", new_author="Cover Author")
    data["cover"] = (BytesIO(picture()), "book.png")
    assert admin.post("/staff/books/new", data=data, content_type="multipart/form-data").status_code == 302
    book = records(shop, "SELECT * FROM Books WHERE title=%s", (data["title"],))[0]
    name = book["cover_filename"]
    assert isinstance(name, str) and len(name) == 36 and cover_files(shop)[0].name == name
    assert shop.test_client().get("/book-covers/" + name).status_code == 200
    assert name in admin.get(f'/staff/books/{book["book_id"]}').text


def test_mysql_two_cover_replacements_do_not_overwrite_each_other(shop):
    admins = [logged_in(shop), logged_in(shop)]
    forms = [edit_book_form(admins[0]), edit_book_form(admins[1])]
    forms[0]["cover"] = (BytesIO(picture(color="red")), "red.png")
    forms[1]["cover"] = (BytesIO(picture(color="blue")), "blue.png")
    barrier = Barrier(2)
    def replace(index):
        barrier.wait(timeout=10)
        return admins[index].post("/staff/books/1/edit", data=forms[index], content_type="multipart/form-data")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(replace, (0, 1)))
    assert sorted(response.status_code for response in responses) == [302, 409]
    name = records(shop, "SELECT cover_filename FROM Books WHERE book_id=1")[0]["cover_filename"]
    assert [p.name for p in cover_files(shop)] == [name]


@pytest.mark.parametrize("mode", ["new", "edit"])
def test_mysql_failed_cover_write_rolls_back_new_author_and_new_image(shop, mode):
    admin = logged_in(shop)
    event = "INSERT" if mode == "new" else "UPDATE"
    records(shop, f"CREATE TRIGGER fail_cover_write BEFORE {event} ON Books FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced cover failure'", write=True)
    data = new_book_form(admin, author_id="new", new_author="Roll back cover") if mode == "new" else edit_book_form(admin, author_id="new", new_author="Roll back cover")
    data["cover"] = (BytesIO(picture()), "cover.png")
    response = admin.post("/staff/books/new" if mode == "new" else "/staff/books/1/edit", data=data, content_type="multipart/form-data")
    assert response.status_code == 503
    assert records(shop, "SELECT * FROM Authors WHERE name='Roll back cover'") == []
    assert cover_files(shop) == []
    assert records(shop, "SELECT cover_filename FROM Books") == [{"cover_filename": ""}]


@pytest.mark.parametrize("subtotal,shipping,tax,total", [
    ("29.99", "10.00", "4.00", "43.99"),
    ("30.00", "10.00", "4.00", "44.00"),
    ("30.01", "0.00", "3.00", "33.01"),
])
def test_mysql_persists_san_jose_tax_and_free_delivery_boundaries(shop, subtotal, shipping, tax, total):
    records(shop, "UPDATE Books SET price=%s WHERE book_id=1", (subtotal,), write=True)
    customer = logged_in(shop, admin=False)
    post_form(customer, "/cart/add/1", quantity="1")
    response = customer.post("/checkout/", data=checkout_form(customer, "delivery"))
    assert response.status_code == 302
    order = records(shop, "SELECT * FROM Orders")[0]
    assert order["tax_rate"] == Decimal("0.10000") and order["tax_jurisdiction"] == "San Jose, CA"
    assert order["tax_amount"] == Decimal(tax) and order["shipping_cost"] == Decimal(shipping)
    assert order["total_cost"] == Decimal(total) and bool(order["taxable_delivery"]) == (Decimal(shipping) > 0)


def test_mysql_duplicate_delivery_submissions_keep_one_order_and_one_stock_decrement(shop):
    one = logged_in(shop, admin=False)
    two = shop.test_client()
    post_form(one, "/cart/add/1", quantity="1")
    form = checkout_form(one, "delivery")
    two.set_cookie("session", one.get_cookie("session").value)
    barrier = Barrier(2)
    def submit(client):
        barrier.wait(timeout=10)
        return client.post("/checkout/", data=dict(form))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, (one, two)))
    assert [response.status_code for response in responses] == [302, 302]
    assert responses[0].location == responses[1].location
    assert len(records(shop, "SELECT * FROM Orders")) == len(records(shop, "SELECT * FROM OrderLine")) == 1
    assert records(shop, "SELECT stock FROM Books WHERE book_id=1") == [{"stock": 19}]


def test_mysql_upgrade_adds_cover_and_tax_fields_without_changing_legacy_records(shop):
    customer = logged_in(shop, admin=False)
    post_form(customer, "/cart/add/1", quantity="1")
    placed = customer.post("/checkout/", data=checkout_form(customer))
    assert placed.status_code == 302
    before_books = records(shop, "SELECT book_id,title,stock,price FROM Books")
    before_orders = records(shop, "SELECT order_id,total_cost,tax_amount,shipping_cost FROM Orders")
    records(shop, "ALTER TABLE Orders DROP CHECK chk_orders_tax_rate", write=True)
    records(shop, "ALTER TABLE Orders DROP COLUMN tax_rate, DROP COLUMN tax_jurisdiction, DROP COLUMN taxable_delivery", write=True)
    records(shop, "ALTER TABLE Books DROP COLUMN cover_filename", write=True)
    runner = shop.test_cli_runner()
    first = runner.invoke(args=["upgrade-store"])
    assert first.exit_code == 0, first.output
    assert records(shop, "SELECT book_id,title,stock,price FROM Books") == before_books
    assert records(shop, "SELECT order_id,total_cost,tax_amount,shipping_cost FROM Orders") == before_orders
    assert records(shop, "SELECT cover_filename FROM Books") == [{"cover_filename": ""}]
    assert records(shop, "SELECT tax_rate,tax_jurisdiction,taxable_delivery FROM Orders") == [
        {"tax_rate": Decimal("0.00000"), "tax_jurisdiction": "", "taxable_delivery": 0}]
    original = records(shop, "SELECT * FROM Books"), records(shop, "SELECT * FROM Orders")
    repeated = runner.invoke(args=["upgrade-store"])
    assert repeated.exit_code == 0 and (records(shop, "SELECT * FROM Books"), records(shop, "SELECT * FROM Orders")) == original
    assert customer.get(placed.location).status_code == 200


def test_mysql_cover_change_does_not_reprice_an_open_customer_quote(shop):
    customer, admin = logged_in(shop, admin=False), logged_in(shop)
    post_form(customer, "/cart/add/1", quantity="1")
    quote = checkout_form(customer)
    data = edit_book_form(admin)
    data["cover"] = (BytesIO(picture()), "new.png")
    assert admin.post("/staff/books/1/edit", data=data, content_type="multipart/form-data").status_code == 302
    assert customer.post("/checkout/", data=quote).status_code == 302
    assert records(shop, "SELECT price FROM OrderLine") == [{"price": Decimal("12.50")}]
