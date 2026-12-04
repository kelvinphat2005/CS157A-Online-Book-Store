from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
import json
import re

from flask import current_app, session
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .db import get_db
from . import book_covers

MAX_STOCK = 2147483647
MAX_SUMMARY = 5000
EDIT_FIELDS = ("title", "author_id", "publisher", "summary", "stock", "price", "is_active")
BOOK_FIELDS = (*EDIT_FIELDS, "cover_filename")
BOOK_COLUMNS = "book_id, " + ", ".join(BOOK_FIELDS)


class BookError(Exception):
    def __init__(self, message, status=400, field="form"):
        super().__init__(message)
        self.message, self.status, self.field = message, status, field


def blank_values():
    return dict(title="", author_id="", new_author="", publisher="", summary="",
                stock="0", price="", is_active="1")


def values_for(book):
    values = {key: "" if book[key] is None else str(book[key]) for key in BOOK_FIELDS}
    values.update(price=format(Decimal(str(book["price"])), ".2f"),
                  is_active="1" if book["is_active"] else "0", new_author="")
    return values


def validate_values(form, quick=False):
    """Validate fields and keep invalid input for redisplay."""
    fields = ("stock", "price") if quick else (*EDIT_FIELDS, "new_author")
    values = {key: form.get(key, "").strip() for key in fields}
    errors = {}
    stock = values["stock"]
    if not re.fullmatch(r"[0-9]{1,10}", stock) or int(stock) > MAX_STOCK:
        errors["stock"] = f"Use a whole stock quantity from 0 to {MAX_STOCK}."
    else:
        values["stock"] = str(int(stock))

    # Require a plain price with no more than two decimal places.
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", values["price"]):
        errors["price"] = "Use a price from 0 to 99999999.99, with at most two decimal places."
    else:
        values["price"] = format(Decimal(values["price"]), ".2f")

    if not quick:
        for field, label, maximum in (("title", "Title", 255), ("publisher", "Publisher", 100)):
            value = values[field]
            if not value or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value):
                errors[field] = f"{label} is required; use 1 to {maximum} characters on one line."
        values["summary"] = values["summary"].replace("\r\n", "\n").replace("\r", "\n")
        summary = values["summary"]
        if (not summary or len(summary) > MAX_SUMMARY
                or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in summary)):
            errors["summary"] = f"A description is required; use 1 to {MAX_SUMMARY} characters."
        author = values["author_id"]
        if author == "new":
            name = values["new_author"]
            if not name or len(name) > 100 or any(ord(c) < 32 or ord(c) == 127 for c in name):
                errors["new_author"] = "Enter a new author name using 1 to 100 characters on one line."
        elif not re.fullmatch(r"[0-9]{1,10}", author) or not 1 <= int(author) <= MAX_STOCK:
            errors["author_id"] = "Choose an existing author or select Add a new author."
        else:
            values["author_id"] = str(int(author))
        if values["is_active"] not in {"0", "1"}:
            errors["is_active"] = "Choose Available or Inactive."
    return values, errors


def _fetch(sql, params=()):
    cursor = get_db().cursor(dictionary=True)
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def inventory():
    return _fetch("""
        SELECT b.*, a.name AS author FROM Books b
        JOIN Authors a ON a.author_id = b.author_id ORDER BY b.title, b.book_id
    """)


def authors():
    return _fetch("SELECT author_id, name FROM Authors ORDER BY name, author_id")


def get_book(book_id):
    found = _fetch(f"SELECT {BOOK_COLUMNS} FROM Books WHERE book_id = %s", (book_id,))
    if not found:
        raise BookError("Book not found.", 404)
    return found[0]


def preview_book(book_id):
    found = _fetch("""SELECT b.*, a.name AS author FROM Books b
                      JOIN Authors a ON a.author_id = b.author_id WHERE b.book_id = %s""", (book_id,))
    if not found:
        raise BookError("Book not found.", 404)
    return found[0]


def _revision(book):
    state = {field: book[field] for field in BOOK_FIELDS}
    state["price"] = format(Decimal(str(book["price"])), ".2f")
    state["is_active"] = bool(book["is_active"])
    return sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="staff-book-form-v1")


def version_token(book):
    return _signer().dumps({"book_id": book["book_id"], "member_id": session["member_id"],
                            "revision": _revision(book)})


def read_version(token, book_id):
    try:
        value = _signer().loads(token, max_age=7200)
        if (not isinstance(value, dict) or value.get("book_id") != book_id
                or value.get("member_id") != session["member_id"]
                or not isinstance(value.get("revision"), str)):
            raise BadSignature("Wrong book or member")
        return value["revision"]
    except (BadSignature, TypeError, ValueError):
        raise BookError("This book form has expired. Reload the page and try again.") from None


@contextmanager
def _transaction():
    """Save book and author changes together, rolling back failed writes."""
    connection = get_db()
    cursor = None
    try:
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        yield cursor
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()


def _locked_book(cursor, book_id, revision):
    # Check the current row while holding the inventory lock.
    cursor.execute(f"SELECT {BOOK_COLUMNS} FROM Books WHERE book_id = %s FOR UPDATE", (book_id,))
    book = cursor.fetchone()
    if not book:
        raise BookError("Book not found.", 404)
    if _revision(book) != revision:
        raise BookError(
            "This book changed while the form was open. Stock, price, and availability "
            "have been refreshed. Review your changes before saving again.", 409,
        )
    return book


def _author_id(cursor, values):
    if values["author_id"] == "new":
        cursor.execute("SELECT author_id FROM Authors WHERE LOWER(name) = LOWER(%s) ORDER BY author_id LIMIT 1",
                       (values["new_author"],))
        author = cursor.fetchone()
        if author:
            return author["author_id"]
        cursor.execute("INSERT INTO Authors(name) VALUES (%s)", (values["new_author"],))
        return cursor.lastrowid
    cursor.execute("SELECT author_id FROM Authors WHERE author_id = %s", (int(values["author_id"]),))
    if cursor.fetchone() is None:
        raise BookError("That author is no longer available. Choose another author.", field="author_id")
    return int(values["author_id"])


def create_book(values, cover=None):
    """Insert an author if needed, then insert the book and its cover filename."""
    filename = ""
    try:
        with _transaction() as cursor:
            author_id = _author_id(cursor, values)
            if cover:
                filename = book_covers.save(cover)
            cursor.execute("""
                INSERT INTO Books(title, author_id, publisher, summary, stock, price, is_active, cover_filename)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (values["title"], author_id, values["publisher"], values["summary"],
                  int(values["stock"]), Decimal(values["price"]), int(values["is_active"]), filename))
            return cursor.lastrowid
    except Exception:
        book_covers.discard(filename)
        raise


def update_book(book_id, values, revision, quick=False, cover=None, remove_cover=False):
    """Update the locked book only if the submitted form is still current."""
    filename, old_filename = "", ""
    try:
        with _transaction() as cursor:
            book = _locked_book(cursor, book_id, revision)
            if quick:
                cursor.execute("UPDATE Books SET stock = %s, price = %s WHERE book_id = %s",
                               (int(values["stock"]), Decimal(values["price"]), book_id))
            else:
                author_id = _author_id(cursor, values)
                old_filename = book["cover_filename"]
                if cover:
                    filename = book_covers.save(cover)
                current_filename = filename or ("" if remove_cover else old_filename)
                cursor.execute("""
                    UPDATE Books SET title = %s, author_id = %s, publisher = %s, summary = %s,
                         stock = %s, price = %s, is_active = %s, cover_filename = %s WHERE book_id = %s
                """, (values["title"], author_id, values["publisher"], values["summary"],
                      int(values["stock"]), Decimal(values["price"]), int(values["is_active"]), current_filename, book_id))
    except Exception:
        book_covers.discard(filename)
        raise
    if old_filename and (cover or remove_cover):
        # Remove the old cover only after the database save succeeds.
        try:
            if not _fetch("SELECT book_id FROM Books WHERE cover_filename = %s LIMIT 1", (old_filename,)):
                book_covers.discard(old_filename)
        except Exception:
            current_app.logger.warning("An old cover was retained because its references could not be checked")


def set_active(book_id, active, revision):
    """Hide or restore a title without deleting orders or reviews."""
    with _transaction() as cursor:
        _locked_book(cursor, book_id, revision)
        cursor.execute("UPDATE Books SET is_active = %s WHERE book_id = %s", (int(active), book_id))
