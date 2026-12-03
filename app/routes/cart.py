"""Member cart pages and SQL-backed cart changes."""
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from mysql.connector import Error

from .auth import login_required
from .. import commerce
from ..security import validate_csrf

bp = Blueprint("cart", __name__, url_prefix="/cart")


@bp.before_request
def protect_forms():
    if request.method == "POST":
        validate_csrf()


def _error(error):
    if isinstance(error, commerce.CommerceError):
        if error.status == 404:
            abort(404)
        return render_template("commerce/error.html", message=error.message), error.status
    current_app.logger.exception("Could not access the cart")
    return render_template("commerce/error.html", message="We couldn't load your cart right now. Please try again shortly."), 503


@bp.route("/")
@login_required
def index():
    try:
        return render_template("cart/index.html", cart=commerce.get_cart(session["member_id"]))
    except (Error, commerce.CommerceError) as error:
        return _error(error)


def _change(book_id, add=False):
    try:
        commerce.change_cart(session["member_id"], book_id, request.form.get("quantity", "1"), add=add)
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Book added to your cart." if add else "Cart quantity updated.", "success")
    return redirect(url_for("cart.index"))


@bp.route("/add/<int:book_id>", methods=["POST"])
@login_required
def add(book_id):
    return _change(book_id, add=True)


@bp.route("/update/<int:book_id>", methods=["POST"])
@login_required
def update(book_id):
    return _change(book_id)


@bp.route("/remove/<int:book_id>", methods=["POST"])
@login_required
def remove(book_id):
    try:
        commerce.remove_cart(session["member_id"], book_id)
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Book removed from your cart.", "success")
    return redirect(url_for("cart.index"))


@bp.route("/clear", methods=["POST"])
@login_required
def clear():
    try:
        commerce.remove_cart(session["member_id"])
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Your cart is now empty.", "success")
    return redirect(url_for("cart.index"))
