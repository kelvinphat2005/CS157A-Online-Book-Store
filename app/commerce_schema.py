"""Add commerce storage to an existing database without dropping user records."""
import click
from flask import current_app
from mysql.connector import Error

from .db import get_db

CART_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS CartItems (
    member_id INT NOT NULL,
    book_id INT NOT NULL,
    quantity INT NOT NULL,
    PRIMARY KEY (member_id, book_id),
    CONSTRAINT fk_cartitems_member FOREIGN KEY (member_id)
        REFERENCES Members(member_id) ON DELETE CASCADE,
    CONSTRAINT fk_cartitems_book FOREIGN KEY (book_id)
        REFERENCES Books(book_id) ON DELETE CASCADE,
    CONSTRAINT chk_cartitems_quantity CHECK (quantity BETWEEN 1 AND 99)
) ENGINE = InnoDB
"""


def upgrade_commerce():
    """DDL may commit automatically in MySQL; every step is safe to run again."""
    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SHOW COLUMNS FROM Orders")
        columns = {row["Field"] for row in cursor.fetchall()}
        additions = {
            "tax_amount": "DECIMAL(10, 2) NOT NULL DEFAULT 0.00",
            "shipping_cost": "DECIMAL(10, 2) NOT NULL DEFAULT 0.00",
            "checkout_token": "VARCHAR(64) NOT NULL DEFAULT ''",
            "tax_rate": "DECIMAL(6, 5) NOT NULL DEFAULT 0",
            "tax_jurisdiction": "VARCHAR(100) NOT NULL DEFAULT ''",
            "taxable_delivery": "BOOLEAN NOT NULL DEFAULT FALSE",
        }
        for column, definition in additions.items():
            if column not in columns:
                # These identifiers and definitions are fixed code, never form input.
                cursor.execute(f"ALTER TABLE Orders ADD COLUMN {column} {definition}")
        cursor.execute("SHOW INDEX FROM Orders WHERE Key_name = 'ix_orders_checkout'")
        if not cursor.fetchall():
            cursor.execute("CREATE INDEX ix_orders_checkout ON Orders(member_id, checkout_token)")
        cursor.execute("""
            SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'Orders'
              AND CONSTRAINT_TYPE = 'CHECK'
        """)
        checks = {row["CONSTRAINT_NAME"] for row in cursor.fetchall()}
        for name, column in (
            ("chk_orders_tax_amount", "tax_amount"),
            ("chk_orders_shipping_cost", "shipping_cost"),
        ):
            if name not in checks:
                cursor.execute(f"ALTER TABLE Orders ADD CONSTRAINT {name} CHECK ({column} >= 0)")
        if "chk_orders_tax_rate" not in checks:
            cursor.execute("ALTER TABLE Orders ADD CONSTRAINT chk_orders_tax_rate CHECK (tax_rate BETWEEN 0 AND 1)")
        cursor.execute(CART_TABLE_SQL)
        cursor.execute("SHOW COLUMNS FROM Books")
        book_columns = {row["Field"] for row in cursor.fetchall()}
        if "cover_filename" not in book_columns:
            cursor.execute("ALTER TABLE Books ADD COLUMN cover_filename VARCHAR(64) NOT NULL DEFAULT ''")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def init_app(app):
    @app.cli.command("upgrade-commerce")
    def upgrade_command():
        """Add cover filenames and receipt/tax fields while preserving existing rows."""
        try:
            upgrade_commerce()
        except Error as error:
            current_app.logger.exception("Could not upgrade commerce tables")
            raise click.ClickException(
                "Could not upgrade the bookstore database. Check MYSQL_* settings and "
                "confirm the original Schema.sql tables exist. Existing records were not dropped."
            ) from error
        click.echo("Commerce tables are ready. Existing books, members, orders, and reviews were preserved.")

    app.cli.add_command(upgrade_command, "upgrade-store")
