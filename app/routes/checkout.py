#checkout form validation and order submission
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from mysql.connector import Error

from .auth import login_required
from .. import commerce
from ..security import validate_csrf

bp = Blueprint("checkout", __name__, url_prefix="/checkout")


#reject checkout submissions without a valid csrf token
@bp.before_request
def protect_forms():
    if request.method == "POST":
        validate_csrf()


#validate the form then save an order or show refreshed checkout totals
@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    values, errors = commerce.checkout_values(
        request.form if request.method == "POST" else request.args,
        default_type="" if request.method == "POST" else "pickup",
        validate_address=request.method == "POST",
    )
    status = 400 if errors else 200
    try:
        if request.method == "POST" and not errors:
            try:
                order_id = commerce.create_order(session["member_id"], values,
                    request.form.get("checkout_token", ""), request.form.get("quote_token", ""))
            except commerce.CommerceError as error:
                if error.status == 503 and error.field == "form":
                    raise
                errors[error.field] = error.message
                status = error.status
            else:
                flash("Order placed successfully. Thank you for shopping with us.", "success")
                return redirect(url_for("orders.detail", order_id=order_id))
        cart = commerce.get_cart(session["member_id"])
        if not cart["items"] and request.method == "GET":
            flash("Add a book to your cart before checking out.", "error")
            return redirect(url_for("cart.index"))
        #refresh signed checkout values when showing errors or recalculated totals
        checkout_token, quote_token = commerce.make_quote(session["member_id"], cart)
        pickup_totals = commerce.totals_for(cart, "pickup")
        delivery_totals = commerce.totals_for(cart, "delivery")
        totals = delivery_totals if values["fulfillment_type"] == "delivery" else pickup_totals
        _, delivery_fee, pickup_address = commerce.pricing_settings()
        return render_template("checkout/index.html", cart=cart, totals=totals,
            pickup_totals=pickup_totals, delivery_totals=delivery_totals,
            values=values, errors=errors, checkout_token=checkout_token, quote_token=quote_token,
            pickup_address=pickup_address, delivery_fee=delivery_fee), status
    except (Error, commerce.CommerceError):
        current_app.logger.exception("Could not complete checkout")
        return render_template("commerce/error.html", message="We couldn't complete checkout right now. Your cart has been kept. Please try again shortly."), 503
