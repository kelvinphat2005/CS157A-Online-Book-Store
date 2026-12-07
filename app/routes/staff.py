#manager inventory forms and product previews
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from mysql.connector import Error

from .. import book_covers, staff_books
from ..security import validate_csrf
from .auth import admin_required

bp = Blueprint("staff", __name__, url_prefix="/staff")


#show a safe manager page when inventory queries fail
def _unavailable():
    return render_template("staff/error.html"), 503


#read inventory and preserve the values from an invalid quick edit
def _inventory_page(status=200, errors=None, editing_id=None, quick_values=None):
    try:
        books = staff_books.inventory()
    except Error:
        current_app.logger.exception("Could not load inventory")
        return _unavailable()
    return render_template("staff/index.html", books=books, errors=errors or {},
                           editing_id=editing_id, quick_values=quick_values or {},
                           version_token=staff_books.version_token), status


#load author choices and a revision token for the book form
def _form_page(values, errors, book=None, status=200):
    try:
        authors = staff_books.authors()
    except Error:
        current_app.logger.exception("Could not load authors")
        return _unavailable()
    return render_template("staff/book_form.html", values=values, errors=errors, book=book,
                           authors=authors, max_stock=staff_books.MAX_STOCK,
                           max_summary=staff_books.MAX_SUMMARY,
                           book_token=staff_books.version_token(book) if book else ""), status


#validate a replacement image and prevent conflicting remove requests
def _cover_input(errors):
    try:
        cover = book_covers.prepare(request.files.get("cover"))
        remove = request.form.get("remove_cover", "")
        if remove not in {"", "1"}:
            raise book_covers.CoverError("Choose whether to remove the current cover.")
        if cover and remove:
            raise book_covers.CoverError("Choose a replacement cover or remove the current cover, rather than both.")
        return cover, remove == "1"
    except book_covers.CoverError as error:
        errors["cover"] = error.message
        return None, False


#show inventory only after the manager access check
@bp.route("/")
@admin_required
def index():
    return _inventory_page()


#let managers preview active or inactive products
@bp.route("/books/<int:book_id>")
@admin_required
def preview_book(book_id):
    try:
        book = staff_books.preview_book(book_id)
    except staff_books.BookError:
        abort(404)
    except Error:
        current_app.logger.exception("Could not preview book %s", book_id)
        return _unavailable()
    return render_template("staff/book_preview.html", book=book)


#validate submitted book fields and the optional cover before inserting
@bp.route("/books/new", methods=["GET", "POST"])
@admin_required
def create_book():
    values, errors, status = staff_books.blank_values(), {}, 200
    if request.method == "POST":
        validate_csrf()
        values, errors = staff_books.validate_values(request.form)
        cover, _ = _cover_input(errors)
        status = 400
        if not errors:
            try:
                staff_books.create_book(values, cover)
            except book_covers.CoverError as error:
                errors["cover"], status = error.message, error.status
            except staff_books.BookError as error:
                errors[error.field], status = error.message, error.status
            except Error:
                current_app.logger.exception("Could not create book")
                return _unavailable()
            else:
                flash("Book added to inventory.", "success")
                return redirect(url_for("staff.index"))
    return _form_page(values, errors, status=status)


#verify the form revision before saving book and cover changes
@bp.route("/books/<int:book_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_book(book_id):
    errors, status, values = {}, 200, None
    if request.method == "POST":
        validate_csrf()
        values, errors = staff_books.validate_values(request.form)
        cover, remove_cover = _cover_input(errors)
        status = 400
        if not errors:
            try:
                revision = staff_books.read_version(request.form.get("book_token", ""), book_id)
                staff_books.update_book(book_id, values, revision, cover=cover, remove_cover=remove_cover)
            except book_covers.CoverError as error:
                errors["cover"], status = error.message, error.status
            except staff_books.BookError as error:
                if error.status == 404:
                    abort(404)
                errors[error.field], status = error.message, error.status
            except Error:
                current_app.logger.exception("Could not update book %s", book_id)
                return _unavailable()
            else:
                flash("Book details saved.", "success")
                return redirect(url_for("staff.index"))
    try:
        book = staff_books.get_book(book_id)
    except staff_books.BookError:
        abort(404)
    except Error:
        current_app.logger.exception("Could not load book %s", book_id)
        return _unavailable()
    if values is None:
        values = staff_books.values_for(book)
    elif status == 409:
        current = staff_books.values_for(book)
        for key in ("stock", "price", "is_active"):
            values[key] = current[key]
    return _form_page(values, errors, book, status)


@bp.route("/books/<int:book_id>/update", methods=["POST"])
@admin_required
def update_book(book_id):
    """Update stock and price from the inventory table."""
    validate_csrf()
    values, errors = staff_books.validate_values(request.form, quick=True)
    status = 400
    if not errors:
        try:
            revision = staff_books.read_version(request.form.get("book_token", ""), book_id)
            staff_books.update_book(book_id, values, revision, quick=True)
        except staff_books.BookError as error:
            if error.status == 404:
                abort(404)
            errors[error.field], status = error.message, error.status
            if status == 409:
                values = {}
        except Error:
            current_app.logger.exception("Could not update inventory for book %s", book_id)
            return _unavailable()
        else:
            flash("Stock and price saved.", "success")
            return redirect(url_for("staff.index"))
    return _inventory_page(status, errors, book_id, values)


#hide or restore a listing while preserving past order records
@bp.route("/books/<int:book_id>/status", methods=["POST"])
@admin_required
def set_active(book_id):
    validate_csrf()
    try:
        value = request.form.get("is_active", "")
        if value not in {"0", "1"}:
            raise staff_books.BookError("Choose Available or Inactive.")
        revision = staff_books.read_version(request.form.get("book_token", ""), book_id)
        staff_books.set_active(book_id, value == "1", revision)
    except staff_books.BookError as error:
        if error.status == 404:
            abort(404)
        return _inventory_page(error.status, {"form": error.message}, book_id)
    except Error:
        current_app.logger.exception("Could not change book availability for %s", book_id)
        return _unavailable()
    flash("Book is available in the catalog." if value == "1" else
          "Book deactivated. Its orders and reviews are preserved.", "success")
    return redirect(url_for("staff.index"))
