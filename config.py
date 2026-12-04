"""Local settings can be supplied through environment variables."""
import os
import secrets

# Set a persistent SECRET_KEY to keep sessions across local server restarts.
SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"

MYSQL_HOST = os.environ.get("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
MYSQL_USER = os.environ.get("MYSQL_USER", "root")
MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE", "bookstore")

# Demo values are strings so checkout can calculate exact cents with Decimal.
# CDTFA City of San Jose rate verified December 4, 2026; paid own-fleet delivery is taxable.
CHECKOUT_TAX_RATE = os.environ.get("CHECKOUT_TAX_RATE", "0.10")
DELIVERY_FEE = os.environ.get("DELIVERY_FEE", "10.00")
FREE_DELIVERY_OVER = os.environ.get("FREE_DELIVERY_OVER", "30.00")
DELIVERY_TAXABLE = True
MAX_CONTENT_LENGTH = 8 * 1024 * 1024
BOOK_COVER_FOLDER = os.environ.get("BOOK_COVER_FOLDER")
PICKUP_ADDRESS = os.environ.get(
    "PICKUP_ADDRESS", "Store pickup at 1 Washington Sq, San Jose, CA 95192"
)
MAX_CART_QUANTITY = 99
