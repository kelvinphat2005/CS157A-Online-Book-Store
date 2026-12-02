from flask import Blueprint, current_app, render_template
from mysql.connector import Error

from ..db import get_db
from .auth import admin_required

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
