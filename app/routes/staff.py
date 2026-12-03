from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from mysql.connector import Error

from ..db import get_db
from .auth import admin_required
from ..security import validate_csrf

bp = Blueprint("staff", __name__, url_prefix="/staff")

INVENTORY_QUERY = """
SELECT b.book_id, b.title, a.name AS author, b.price, b.stock, b.is_active
FROM Books b
JOIN Authors a ON a.author_id = b.author_id
ORDER BY b.title
"""

@bp.route("/")
@admin_required
def index():
    cursor = get_db().cursor(dictionary=True)
    try:
        cursor.execute(INVENTORY_QUERY)
        books = cursor.fetchall()
    except Error:
        current_app.logger.exception("Could not load inventory")
        books = []
    finally:
        cursor.close()
    return render_template("staff/index.html", books=books)

@bp.route("/books/<int:book_id>/update", methods=["POST"])
@admin_required
def update_book(book_id):
    """Change one book's stock and price."""
    validate_csrf()
    stock_text = request.form.get("stock", "").strip()
    price_text = request.form.get("price", "").strip()

    try:
        stock = int(stock_text)
        price = round(float(price_text), 2)
    except ValueError:
        flash("Stock must be a whole number and price must be a number.")
        return redirect(url_for("staff.index"))
    if stock<0 or price<0:
        flash("Stock and price can't be negative.")
        return redirect(url_for("staff.index"))

    connection = get_db()
    cursor = connection.cursor()
    try: 
        cursor.execute(
            "UPDATE Books SET stock = %s, price = %s WHERE book_id = %s",
            (stock, price, book_id),
        )
        connection.commit()
        flash("Book updated")
    except Error:
        connection.rollback()
        current_app.logger.exception("Could not update book %s", book_id)
        flash("Could not update the book. Please try again.")
    finally:
        cursor.close()

    return redirect(url_for("staff.index"))




    
    