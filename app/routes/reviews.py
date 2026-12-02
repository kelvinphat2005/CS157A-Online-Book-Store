"""Members write and delete their own book reviews from the book detail page.

Reviews are shown by books.detail; these routes only accept the review form's
POSTs and send the member back to that page. Reviews has UNIQUE(member_id,
book_id), so each member can review a book once.

TODO: edit route (POST /edit: UPDATE ... WHERE book_id AND member_id).
Open questions: only members who ordered the book may review it? Can admins
delete any review?
"""
from flask import Blueprint, abort, current_app, flash, redirect, request, session, url_for
from mysql.connector import Error, IntegrityError

from ..db import get_db
from ..security import validate_csrf

bp = Blueprint("reviews", __name__, url_prefix="/books/<int:book_id>/reviews")

MAX_LENGTH = 2000


def _back(book_id):
    return redirect(url_for("books.detail", book_id=book_id) + "#reviews-heading")


@bp.before_request
def require_member():
    # login_required would send them back to this POST-only URL after sign-in,
    # so return them to the book page instead.
    book_id = request.view_args["book_id"]
    if "member_id" not in session:
        return redirect(url_for("auth.login", next=url_for("books.detail", book_id=book_id)))
    validate_csrf()


def _book_is_active(cursor, book_id):
    cursor.execute("SELECT 1 AS found FROM Books WHERE book_id = %s AND is_active = TRUE", (book_id,))
    return cursor.fetchone() is not None


@bp.route("/", methods=["POST"])
def create(book_id):
    rating = request.form.get("rating", "")
    text = request.form.get("review_text", "").strip()
    if rating not in {"1", "2", "3", "4", "5"}:
        flash("Choose a rating from 1 to 5 stars.", "error")
        return _back(book_id)
    if not text or len(text) > MAX_LENGTH:
        flash(f"Write a review between 1 and {MAX_LENGTH} characters.", "error")
        return _back(book_id)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        if not _book_is_active(cursor, book_id):
            abort(404)
        cursor.execute(
            "SELECT 1 AS found FROM Reviews WHERE book_id = %s AND member_id = %s",
            (book_id, session["member_id"]),
        )
        if cursor.fetchone() is not None:
            flash("You've already reviewed this book.", "error")
            return _back(book_id)
        cursor.execute(
            "INSERT INTO Reviews (book_id, member_id, rating, review_text) VALUES (%s, %s, %s, %s)",
            (book_id, session["member_id"], int(rating), text),
        )
        db.commit()
    except IntegrityError:
        # Two posts at once can both pass the check above; the UNIQUE key stops the second.
        db.rollback()
        flash("You've already reviewed this book.", "error")
        return _back(book_id)
    except Error:
        db.rollback()
        current_app.logger.exception("Could not save a review of book %s", book_id)
        flash("We couldn't save your review right now. Please try again shortly.", "error")
        return _back(book_id)
    finally:
        cursor.close()

    flash("Thanks! Your review is posted.", "success")
    return _back(book_id)


@bp.route("/delete", methods=["POST"])
def delete(book_id):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        # member_id in the WHERE clause means members can only delete their own review.
        cursor.execute(
            "DELETE FROM Reviews WHERE book_id = %s AND member_id = %s",
            (book_id, session["member_id"]),
        )
        db.commit()
    except Error:
        db.rollback()
        current_app.logger.exception("Could not delete a review of book %s", book_id)
        flash("We couldn't delete your review right now. Please try again shortly.", "error")
        return _back(book_id)
    finally:
        cursor.close()

    flash("Your review was deleted.", "success")
    return _back(book_id)
