#review forms with account ownership checks
from flask import Blueprint, abort, current_app, flash, redirect, request, session, url_for
from mysql.connector import Error, IntegrityError

from ..db import get_db
from ..security import validate_csrf

bp = Blueprint("reviews", __name__, url_prefix="/books/<int:book_id>/reviews")

MAX_LENGTH = 2000


#return to the review section after a form action
def _back(book_id):
    return redirect(url_for("books.detail", book_id=book_id) + "#reviews-heading")


@bp.before_request
def require_member():
    #send readers back to the book page after login
    book_id = request.view_args["book_id"]
    if "member_id" not in session:
        return redirect(url_for("auth.login", next=url_for("books.detail", book_id=book_id)))
    validate_csrf()


#check that the requested book is still available before accepting a review
def _book_is_active(cursor, book_id):
    cursor.execute("SELECT 1 AS found FROM Books WHERE book_id = %s AND is_active = TRUE", (book_id,))
    return cursor.fetchone() is not None


def _validate(form):
    """Return (rating, text, error) from a submitted review form."""
    rating = form.get("rating", "")
    text = form.get("review_text", "").strip()
    if rating not in {"1", "2", "3", "4", "5"}:
        return None, None, "Choose a rating from 1 to 5 stars."
    if not text or len(text) > MAX_LENGTH:
        return None, None, f"Write a review between 1 and {MAX_LENGTH} characters."
    return int(rating), text, None


@bp.route("/", methods=["POST"])
def create(book_id):
    """Insert one rating/review for this member and book."""
    rating, text, error = _validate(request.form)
    if error:
        flash(error, "error")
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
            (book_id, session["member_id"], rating, text),
        )
        db.commit()
    except IntegrityError:
        #the unique member/book key catches duplicate submissions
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


@bp.route("/edit", methods=["POST"])
def edit(book_id):
    """allow users to edit their own reviews"""
    rating, text, error = _validate(request.form)
    if error:
        flash(error, "error")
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
        if cursor.fetchone() is None:
            flash("You haven't reviewed this book yet.", "error")
            return _back(book_id)
        #include member_id so customers can edit only their own reviews
        cursor.execute(
            "UPDATE Reviews SET rating = %s, review_text = %s WHERE book_id = %s AND member_id = %s",
            (rating, text, book_id, session["member_id"]),
        )
        db.commit()
    except Error:
        db.rollback()
        current_app.logger.exception("Could not update a review of book %s", book_id)
        flash("We couldn't update your review right now. Please try again shortly.", "error")
        return _back(book_id)
    finally:
        cursor.close()

    flash("Your review was updated.", "success")
    return _back(book_id)


@bp.route("/delete", methods=["POST"])
def delete(book_id):
    """Delete only a review owned by the signed-in member."""
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        #include member_id so customers can delete only their own reviews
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


@bp.route("/<int:review_id>/remove", methods=["POST"])
def remove(book_id, review_id):
    """allow managers to remove any review"""
    if session.get("role") != "admin":
        abort(403)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(
            "DELETE FROM Reviews WHERE review_id = %s AND book_id = %s",
            (review_id, book_id),
        )
        db.commit()
    except Error:
        db.rollback()
        current_app.logger.exception("Could not remove review %s of book %s", review_id, book_id)
        flash("We couldn't remove that review right now. Please try again shortly.", "error")
        return _back(book_id)
    finally:
        cursor.close()

    flash("Review removed.", "success")
    return _back(book_id)
