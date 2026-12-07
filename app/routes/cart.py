#signed-in customer cart pages and form actions
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from mysql.connector import Error

from .auth import login_required
from .. import commerce
from ..security import validate_csrf

bp = Blueprint("cart", __name__, url_prefix="/cart")


#check csrf tokens before changing saved cart records
@bp.before_request
def protect_forms():
    if request.method == "POST":
        validate_csrf()


#show validation errors or a safe database-unavailable message
def _error(error):
    if isinstance(error, commerce.CommerceError):
        if error.status == 404:
            abort(404)
        return render_template("commerce/error.html", message=error.message), error.status
    current_app.logger.exception("Could not access the cart")
    return render_template("commerce/error.html", message="We couldn't load your cart right now. Please try again shortly."), 503


#load only the signed-in member's saved cart
@bp.route("/")
@login_required
def index():
    try:
        return render_template("cart/index.html", cart=commerce.get_cart(session["member_id"]))
    except (Error, commerce.CommerceError) as error:
        return _error(error)


#share quantity validation between adding and updating cart items
def _change(book_id, add=False):
    try:
        commerce.change_cart(session["member_id"], book_id, request.form.get("quantity", "1"), add=add)
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Book added to your cart." if add else "Cart quantity updated.", "success")
    return redirect(url_for("cart.index"))


#add the requested copies to the member's existing cart quantity
@bp.route("/add/<int:book_id>", methods=["POST"])
@login_required
def add(book_id):
    return _change(book_id, add=True)


#replace the member's saved quantity after checking stock
@bp.route("/update/<int:book_id>", methods=["POST"])
@login_required
def update(book_id):
    return _change(book_id)


#delete the selected book from this member's cart
@bp.route("/remove/<int:book_id>", methods=["POST"])
@login_required
def remove(book_id):
    try:
        commerce.remove_cart(session["member_id"], book_id)
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Book removed from your cart.", "success")
    return redirect(url_for("cart.index"))


#delete all cart items owned by the signed-in member
@bp.route("/clear", methods=["POST"])
@login_required
def clear():
    try:
        commerce.remove_cart(session["member_id"])
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Your cart is now empty.", "success")
    return redirect(url_for("cart.index"))
