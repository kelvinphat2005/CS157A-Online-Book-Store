#check fresh schema imports and seed records against temporary mysql tables
from decimal import Decimal, ROUND_HALF_UP
import os
from pathlib import Path

import mysql.connector
import pytest

from app.db import TABLES
from test_staff_mysql import records, staff_mysql_app

pytestmark = pytest.mark.skipif(os.environ.get("BOOKSTORE_TEST_MYSQL") != "1",
                                reason="Set BOOKSTORE_TEST_MYSQL=1 to use a real MySQL server.")


def load_submission_scripts(app):
    connection = mysql.connector.connect(**app.staff_mysql_settings)
    cursor = connection.cursor()
    try:
        for name in ("create_schema.sql", "initialize_data.sql"):
            source = (Path(__file__).resolve().parents[1] / name).read_text()
            cursor.execute(source)
            if cursor.with_rows:
                cursor.fetchall()
            while cursor.nextset():
                if cursor.with_rows:
                    cursor.fetchall()
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def test_mysql_submission_scripts_populate_all_tables_without_nulls(staff_mysql_app):
    app = staff_mysql_app
    load_submission_scripts(app)
    for table in TABLES:
        rows = records(app, f"SELECT * FROM {table}")
        assert len(rows) == 15
        assert all(all(value is not None for value in row.values()) for row in rows)
    result = app.test_cli_runner().invoke(args=["check-db", "--require-data"])
    assert result.exit_code == 0, result.output
    assert "all seven tables" in result.output


def test_mysql_sample_receipts_have_consistent_tax_delivery_and_totals(staff_mysql_app):
    app = staff_mysql_app
    load_submission_scripts(app)
    orders = records(app, """SELECT o.*, (SELECT SUM(l.quantity * l.price) FROM OrderLine l
                          WHERE l.order_id = o.order_id) AS subtotal FROM Orders o""")
    for order in orders:
        fee = Decimal("10.00") if order["fulfillment_type"] == "delivery" and order["subtotal"] <= 30 else Decimal("0.00")
        tax = ((order["subtotal"] + fee) * Decimal("0.10")).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        assert order["shipping_cost"] == fee and order["tax_amount"] == tax
        assert order["total_cost"] == order["subtotal"] + fee + tax
        assert order["tax_rate"] == Decimal(".10000")
        assert order["tax_jurisdiction"] == "San Jose, CA"
        assert bool(order["taxable_delivery"]) == bool(fee)
        assert len(order["checkout_token"]) == 64
        assert "San Jose, CA" in order["fulfillment_address"]


def test_mysql_submission_can_be_recreated_from_the_two_named_scripts(staff_mysql_app):
    app = staff_mysql_app
    load_submission_scripts(app)
    records(app, "INSERT INTO Authors(name) VALUES ('Temporary extra author')", write=True)
    load_submission_scripts(app)
    assert all(records(app, f"SELECT COUNT(*) AS n FROM {table}")[0]["n"] == 15 for table in TABLES)


def test_mysql_data_check_detects_nullable_legacy_rows_without_repairing_them(staff_mysql_app):
    app = staff_mysql_app
    load_submission_scripts(app)
    records(app, "UPDATE Books SET publisher=NULL WHERE book_id=1", write=True)
    result = app.test_cli_runner().invoke(args=["check-db", "--require-data"])
    assert result.exit_code == 1 and "No records were changed" in result.output
    assert "Books" in result.output
    assert records(app, "SELECT publisher FROM Books WHERE book_id=1") == [{"publisher": None}]


def test_mysql_connection_check_accepts_a_partial_database_without_seeding_it(staff_mysql_app):
    app = staff_mysql_app
    before = {table: records(app, f"SELECT * FROM {table}") for table in TABLES}
    runner = app.test_cli_runner()
    assert runner.invoke(args=["check-db"]).exit_code == 0
    result = runner.invoke(args=["check-db", "--require-data"])
    assert result.exit_code == 1 and "at least 15" in result.output
    assert before == {table: records(app, f"SELECT * FROM {table}") for table in TABLES}
