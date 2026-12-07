#export complete demo records and covers as sql inserts
from decimal import Decimal
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import click
from mysql.connector import Error

from . import book_covers
from .db import connection_error_message, get_db

COLUMNS = {
    "Authors": ("author_id", "name"),
    "Members": ("member_id", "name", "email", "password_hash", "role"),
    "Books": ("book_id", "title", "author_id", "publisher", "summary", "stock", "is_active", "price", "cover_filename", "cover_data"),
    "Orders": ("order_id", "member_id", "fulfillment_type", "fulfillment_address", "total_cost", "tax_amount", "shipping_cost", "checkout_token", "tax_rate", "tax_jurisdiction", "taxable_delivery", "status"),
    "OrderLine": ("order_id", "book_id", "quantity", "price"),
    "Reviews": ("review_id", "book_id", "member_id", "rating", "review_text"),
    "CartItems": ("member_id", "book_id", "quantity"),
}


#encode supported database values as safe mysql literals
def sql_value(value):
    if value is None:
        return "NULL"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex() + "'"
    if isinstance(value, str):
        #hex preserves text exactly, including quotes, backslashes, and unicode
        return "CONVERT(X'" + value.encode("utf-8").hex() + "' USING utf8mb4)"
    if isinstance(value, (bool, int)):
        return str(int(value))
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    raise ValueError("The database contains a value that cannot be exported safely.")


#read a consistent snapshot and check row counts nulls and cover data
def collect_rows(minimum):
    connection = get_db()
    cursor = None
    tables = {}
    try:
        #read one consistent snapshot without taking inventory locks
        connection.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        cursor = connection.cursor(dictionary=True)
        for table, columns in COLUMNS.items():
            fields = ", ".join("`" + column + "`" for column in columns)
            order = "`order_id`, `book_id`" if table == "OrderLine" else (
                "`member_id`, `book_id`" if table == "CartItems" else "`" + columns[0] + "`")
            cursor.execute(f"SELECT {fields} FROM `{table}` ORDER BY {order}")
            rows = cursor.fetchall()
            if len(rows) < minimum:
                raise ValueError(f"{table} has {len(rows)} rows; this export requires at least {minimum}. "
                                 "Use the submission data check before exporting.")
            if any(any(row[column] is None for column in columns) for row in rows):
                raise ValueError(f"{table} contains NULL values. Resolve them before exporting.")
            #a cover needs both its identifier and valid image bytes before it can be exported
            if table == "Books":
                for book in rows:
                    name, data = book["cover_filename"], book["cover_data"]
                    if bool(name) != bool(data):
                        raise ValueError(f"Book #{book['book_id']} has incomplete cover data. "
                                         "Run upgrade-store, or upload/remove its cover before exporting.")
                    if data:
                        if not book_covers.NAME_PATTERN.fullmatch(name):
                            raise ValueError(f"Book #{book['book_id']} has an invalid cover identifier.")
                        book_covers.validate_stored(bytes(data))
            tables[table] = rows
        connection.commit()
        return tables
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()


#write the export beside its destination and replace it only after success
def export_data(destination, minimum=15):
    tables = collect_rows(minimum)
    destination = Path(destination).resolve()
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=destination.parent,
                                prefix=".bookstore-seed-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write("-- Bookstore data snapshot, including account hashes and uploaded covers.\n"
                         "-- Fresh database only: run create_schema.sql first, then this file once.\n"
                         "-- Table names use the project's spelling for Windows/Linux portability.\n\n"
                         "SET NAMES utf8mb4;\n"
                         "SET @bookstore_old_sql_mode = @@SESSION.sql_mode;\n"
                         "SET SESSION sql_mode = CONCAT_WS(',', NULLIF(@@SESSION.sql_mode, ''), 'NO_AUTO_VALUE_ON_ZERO');\n"
                         "START TRANSACTION;\n")
            for table, columns in COLUMNS.items():
                output.write(f"\n-- {table}: {len(tables[table])} rows\n")
                fields = ", ".join("`" + column + "`" for column in columns)
                for row in tables[table]:
                    values = ", ".join(sql_value(row[column]) for column in columns)
                    #one row per statement keeps image imports below packet limits
                    output.write(f"INSERT INTO `{table}` ({fields}) VALUES ({values});\n")
            output.write("\nCOMMIT;\nSET SESSION sql_mode = @bookstore_old_sql_mode;\n")
            output.flush()
            os.fsync(output.fileno())
        #replace the previous seed only after the temporary export has been flushed
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {table: len(rows) for table, rows in tables.items()}


#register the command that exports demo records and stored images
def init_app(app):
    @app.cli.command("export-data")
    @click.option("--output", type=click.Path(path_type=Path), default=Path("initialize_data.sql"), show_default=True)
    @click.option("--minimum-rows", type=click.IntRange(min=0), default=15, show_default=True,
                  help="Minimum rows in every exported table. Use 0 only for a working-data snapshot.")
    def export_command(output, minimum_rows):
        """Export current records and cover bytes to a fresh-install SQL seed."""
        try:
            counts = export_data(output, minimum_rows)
        except Error as error:
            raise click.ClickException(connection_error_message(error)) from None
        except (ValueError, book_covers.CoverError) as error:
            raise click.ClickException(str(error)) from None
        except OSError:
            raise click.ClickException("The SQL export could not be written. Check the output directory and its permissions.") from None
        click.echo("Exported " + ", ".join(f"{table}={count}" for table, count in counts.items()))
        click.echo(f"Saved {output.resolve()}. Uploaded image bytes are included; no image folder is needed when restoring this export.")
