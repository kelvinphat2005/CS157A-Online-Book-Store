#customer order history and manager order actions
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from mysql.connector import Error

from .auth import admin_required, login_required
from .. import commerce
from ..security import validate_csrf

bp = Blueprint("orders", __name__, url_prefix="/orders")


#check csrf tokens before cancellation or status changes
@bp.before_request
def protect_forms():
    if request.method == "POST":
        validate_csrf()


#handle missing orders and database failures without exposing query details
def _error(error):
    if isinstance(error, commerce.CommerceError):
        if error.status == 404:
            abort(404)
        return render_template("commerce/error.html", message=error.message), error.status
    current_app.logger.exception("Could not access orders")
    return render_template("commerce/error.html", message="We couldn't load orders right now. Please try again shortly."), 503


#show the signed-in member's order history
@bp.route("/")
@login_required
def index():
    try:
        return render_template("orders/index.html", orders=commerce.list_orders(session["member_id"]), unavailable=False)
    except (Error, commerce.CommerceError) as error:
        return _error(error)


#load the authorized receipt and the actions allowed for its current status
@bp.route("/<int:order_id>")
@login_required
def detail(order_id):
    try:
        admin = session.get("role") == "admin"
        order, lines = commerce.order_detail(order_id, session["member_id"], admin=admin)
        return render_template("orders/detail.html", order=order, lines=lines,
            can_cancel=order["member_id"] == session["member_id"] and order["status"] == "pending",
            status_choices=commerce.status_choices(order) if admin else [])
    except (Error, commerce.CommerceError) as error:
        return _error(error)


#cancel an owned pending order and restore its purchased stock once
@bp.route("/<int:order_id>/cancel", methods=["POST"])
@login_required
def cancel(order_id):
    try:
        commerce.change_order_status(order_id, session["member_id"], "cancelled")
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Order cancelled. Reserved copies have been returned to stock.", "success")
    return redirect(url_for("orders.detail", order_id=order_id))


#let managers view all orders with an optional allowed status filter
@bp.route("/manage")
@admin_required
def manage():
    status_filter = request.args.get("status", "")
    if status_filter not in commerce.STATUSES:
        status_filter = ""
    try:
        return render_template("orders/manage.html", orders=commerce.list_orders(status_filter=status_filter),
            statuses=commerce.STATUSES, status_filter=status_filter)
    except (Error, commerce.CommerceError) as error:
        return _error(error)


#apply manager status changes through the shared transition rules
@bp.route("/<int:order_id>/status", methods=["POST"])
@admin_required
def update_status(order_id):
    try:
        commerce.change_order_status(order_id, session["member_id"], request.form.get("status", ""), admin=True)
    except (Error, commerce.CommerceError) as error:
        return _error(error)
    flash("Order status updated.", "success")
    return redirect(url_for("orders.detail", order_id=order_id))
