#upgrade older bookstore tables without resetting their records
import click
from flask import current_app
from mysql.connector import Error

from .db import get_db
from . import book_covers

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
    """Add missing fields; each MySQL DDL step can run again."""
    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    try:
        #inspect existing columns and indexes before adding anything missing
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
                #column names and definitions come from the dictionary above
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
        if "cover_data" not in book_columns:
            cursor.execute("ALTER TABLE Books ADD COLUMN cover_data MEDIUMBLOB NOT NULL DEFAULT (X'')")
        #import older uploads once. existing files remain available as backups
        cursor.execute("SELECT book_id, cover_filename FROM Books WHERE cover_filename <> '' AND LENGTH(cover_data) = 0 ORDER BY book_id FOR UPDATE")
        imported, missing = 0, []
        for book in cursor.fetchall():
            data = book_covers.legacy_image(book["cover_filename"])
            if data is None:
                missing.append(book["book_id"])
                continue
            cursor.execute("UPDATE Books SET cover_data = %s WHERE book_id = %s AND LENGTH(cover_data) = 0", (data, book["book_id"]))
            imported += cursor.rowcount
        connection.commit()
        return imported, missing
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


#register both names for the non-destructive store upgrade command
def init_app(app):
    @app.cli.command("upgrade-commerce")
    def upgrade_command():
        """Update the database tables without deleting records."""
        try:
            imported, missing = upgrade_commerce()
        except book_covers.CoverError as error:
            raise click.ClickException(error.message) from None
        except Error as error:
            current_app.logger.exception("Could not upgrade commerce tables")
            raise click.ClickException(
                "Could not upgrade the bookstore database. Check MYSQL_* settings and "
                "confirm the original create_schema.sql tables exist. Existing records were not dropped."
            ) from error
        click.echo("Commerce tables are ready. Existing books, members, orders, and reviews were preserved.")
        click.echo(f"Book covers use MySQL storage. Imported {imported} older cover file(s).")
        if missing:
            click.echo("Cover files were unavailable for book IDs: " + ", ".join(map(str, missing)) + ". Upload a cover again or remove its old reference.")

    app.cli.add_command(upgrade_command, "upgrade-store")
