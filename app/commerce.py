#cart rules checkout transactions and order management
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import re
from secrets import token_hex

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .db import get_db
from . import sales_tax

CENT = Decimal("0.01")
MAX_MONEY = Decimal("99999999.99")
STATUSES = ("pending", "processing", "ready", "shipped", "delivered", "picked_up", "cancelled")


class CommerceError(Exception):
    def __init__(self, message, status=400, field="form"):
        super().__init__(message)
        self.message, self.status, self.field = message, status, field


#round valid nonnegative amounts with decimal arithmetic
def money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise InvalidOperation
        return amount.quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        raise CommerceError("A price is unavailable. Please try again shortly.", 503)


#accept whole cart quantities within the configured limit
def quantity(value):
    text = str(value)
    maximum = current_app.config.get("MAX_CART_QUANTITY", 99)
    if not re.fullmatch(r"[0-9]{1,3}", text) or not 1 <= int(text) <= maximum:
        raise CommerceError(f"Choose a whole quantity between 1 and {maximum}.")
    return int(text)


#validate the configured tax rate delivery fee and pickup address
def pricing_settings():
    try:
        rate = Decimal(str(current_app.config.get("CHECKOUT_TAX_RATE", "0.10")))
        fee = money(current_app.config.get("DELIVERY_FEE", "10.00"))
        address = str(current_app.config.get("PICKUP_ADDRESS", "Books, Books & Books - Store pickup"))
        if (not rate.is_finite() or not 0 <= rate <= 1 or rate.quantize(Decimal("0.00001")) != rate
                or fee > MAX_MONEY or not 1 <= len(address) <= 255):
            raise ValueError
    except (InvalidOperation, ValueError, TypeError):
        raise CommerceError("Checkout settings are unavailable. Please contact the bookstore.", 503)
    return rate, fee, address


#read the free delivery threshold and delivery tax setting
def delivery_policy():
    threshold = money(current_app.config.get("FREE_DELIVERY_OVER", "30.00"))
    taxable = current_app.config.get("DELIVERY_TAXABLE", True)
    if threshold > MAX_MONEY or not isinstance(taxable, bool):
        raise CommerceError("Checkout settings are unavailable. Please contact the bookstore.", 503)
    return threshold, taxable


#calculate delivery and tax while keeping the stored amounts in decimals
def totals_for(cart, fulfillment_type="pickup"):
    rate, fee, _ = pricing_settings()
    threshold, taxable_delivery = delivery_policy()
    subtotal = cart["subtotal"]
    #the threshold is strict so exactly thirty dollars still has a delivery fee
    free_delivery = subtotal > threshold
    shipping = fee if fulfillment_type == "delivery" and not free_delivery else Decimal("0.00")
    taxable_base = subtotal + (shipping if taxable_delivery else Decimal("0.00"))
    tax = money(taxable_base * rate)
    total = subtotal + tax + shipping
    return {"subtotal": subtotal, "tax_amount": tax, "shipping_cost": shipping,
            "total_cost": total, "tax_rate": rate, "taxable_base": taxable_base,
            "free_delivery": free_delivery, "free_delivery_over": threshold,
            "taxable_delivery": taxable_delivery and shipping > 0}


@contextmanager
def transaction():
    """Commit related writes together, or roll them all back after a failure."""
    connection = get_db()
    cursor = None
    try:
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        yield connection, cursor
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()


def lock_member(cursor, member_id):
    #use the same member lock for cart changes and checkout
    cursor.execute("SELECT member_id FROM Members WHERE member_id = %s FOR UPDATE", (member_id,))
    if cursor.fetchone() is None:
        raise CommerceError("Your member account is unavailable. Please sign in again.", 403)


#calculate line totals and flag items that cannot be checked out
def _cart_result(rows):
    items, subtotal, total_quantity = [], Decimal("0.00"), 0
    for row in rows:
        item = dict(row)
        item["price"] = money(row.get("price", 0))
        item["quantity"] = int(row["quantity"])
        item["stock"] = int(row.get("stock") or 0)
        item["is_active"] = bool(row.get("is_active"))
        item["line_total"] = item["price"] * item["quantity"]
        item["available"] = (item["is_active"] and
            1 <= item["quantity"] <= current_app.config.get("MAX_CART_QUANTITY", 99) and
            item["stock"] >= item["quantity"])
        if not item["is_active"]:
            item["problem"] = "This book is no longer available. Remove it to continue."
        elif item["quantity"] > item["stock"]:
            item["problem"] = f"Only {item['stock']} copies are available. Update the quantity or remove this book."
        elif not item["available"]:
            item["problem"] = "Update this book to a valid quantity."
        else:
            item["problem"] = ""
        subtotal += item["line_total"]
        total_quantity += item["quantity"]
        items.append(item)
    return {"items": items, "subtotal": subtotal, "total_quantity": total_quantity,
            "can_checkout": bool(items) and all(i["available"] for i in items) and subtotal <= MAX_MONEY}


#join saved cart items with current book data and optionally lock them
def _cart_rows(cursor, member_id, lock=False):
    if not lock:
        cursor.execute("""
            SELECT c.book_id, c.quantity, b.title, b.price, b.stock, b.is_active, a.name AS author
            FROM CartItems c JOIN Books b ON b.book_id = c.book_id
            JOIN Authors a ON a.author_id = b.author_id
            WHERE c.member_id = %s ORDER BY c.book_id
        """, (member_id,))
        return cursor.fetchall()
    cursor.execute("SELECT book_id, quantity FROM CartItems WHERE member_id = %s ORDER BY book_id FOR UPDATE", (member_id,))
    entries, rows = cursor.fetchall(), []
    #lock books in id order to avoid conflicting checkout locks
    for entry in entries:
        cursor.execute("""
            SELECT book_id, title, price, stock, is_active, author_id
            FROM Books WHERE book_id = %s FOR UPDATE
        """, (entry["book_id"],))
        row = cursor.fetchone()
        if row is None:
            raise CommerceError("A book in your cart is unavailable. Please review your cart.", 409)
        cursor.execute("SELECT name AS author FROM Authors WHERE author_id = %s", (row["author_id"],))
        author = cursor.fetchone()
        row["author"] = author["author"] if author else "Unknown author"
        row["quantity"] = entry["quantity"]
        rows.append(row)
    return rows


#read the signed-in member's cart and close its query cursor
def get_cart(member_id):
    cursor = get_db().cursor(dictionary=True)
    try:
        return _cart_result(_cart_rows(cursor, member_id))
    finally:
        cursor.close()


def change_cart(member_id, book_id, requested_quantity, add=False):
    """Insert or update a saved quantity after checking the current stock."""
    requested_quantity = quantity(requested_quantity)
    with transaction() as (_, cursor):
        lock_member(cursor, member_id)
        cursor.execute("SELECT book_id, stock, is_active FROM Books WHERE book_id = %s FOR UPDATE", (book_id,))
        book = cursor.fetchone()
        if not book or not book["is_active"]:
            raise CommerceError("This book is unavailable.", 404)
        cursor.execute("SELECT quantity FROM CartItems WHERE member_id = %s AND book_id = %s FOR UPDATE", (member_id, book_id))
        existing = cursor.fetchone()
        if not add and existing is None:
            raise CommerceError("This book is not in your cart.", 404)
        wanted = requested_quantity + (int(existing["quantity"]) if add and existing else 0)
        if wanted > current_app.config.get("MAX_CART_QUANTITY", 99):
            raise CommerceError("The quantity for this book exceeds the cart limit.")
        if wanted > int(book["stock"]):
            raise CommerceError(f"Only {book['stock']} copies are available.", 409)
        if existing:
            cursor.execute("UPDATE CartItems SET quantity = %s WHERE member_id = %s AND book_id = %s", (wanted, member_id, book_id))
        else:
            cursor.execute("INSERT INTO CartItems(member_id, book_id, quantity) VALUES (%s, %s, %s)", (member_id, book_id, wanted))


def remove_cart(member_id, book_id=None):
    """Delete one cart item or clear the signed-in member's cart."""
    with transaction() as (_, cursor):
        lock_member(cursor, member_id)
        if book_id is None:
            cursor.execute("DELETE FROM CartItems WHERE member_id = %s", (member_id,))
        else:
            cursor.execute("DELETE FROM CartItems WHERE member_id = %s AND book_id = %s", (member_id, book_id))


#use a separate signing salt for checkout quotes
def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="bookstore-checkout-v1")


#detect changes to cart items prices or checkout settings
def _fingerprint(cart):
    rate, fee, pickup = pricing_settings()
    threshold, taxable_delivery = delivery_policy()
    payload = {"items": [(i["book_id"], i["quantity"], str(i["price"])) for i in cart["items"]],
               "rate": str(rate), "delivery_fee": str(fee), "pickup_address": pickup,
               "free_delivery_over": str(threshold), "taxable_delivery": taxable_delivery}
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


#sign the current cart and bind it to a member and retry token
def make_quote(member_id, cart, checkout_token=None):
    checkout_token = checkout_token or token_hex(32)
    signed = _serializer().dumps({"member_id": member_id, "cart": _fingerprint(cart), "token": checkout_token})
    return checkout_token, signed


#validate pickup or delivery fields before creating an order
def checkout_values(form, default_type="pickup", validate_address=True):
    kind = form.get("fulfillment_type", default_type)
    #flatten line breaks from the address textarea
    address = re.sub(r"[\r\n]+", " ", form.get("fulfillment_address", "")).strip()
    city = " ".join(form.get("delivery_city", "" if validate_address else "San Jose").split())
    state = form.get("delivery_state", "" if validate_address else "CA").strip().upper()
    zipcode = form.get("delivery_zip", "").strip()
    errors = {}
    if kind not in ("pickup", "delivery"):
        errors["fulfillment_type"] = "Choose pickup or delivery."
    if validate_address and kind == "delivery":
        if not address or len(address) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in address):
            errors["fulfillment_address"] = "Enter a street address using 1 to 200 characters."
        if city.casefold() != "san jose":
            errors["delivery_city"] = "Delivery is available only within the City of San Jose."
        if state != "CA":
            errors["delivery_state"] = "Delivery is available only in San Jose, California."
        if not re.fullmatch(r"[0-9]{5}", zipcode):
            errors["delivery_zip"] = "Enter the five-digit ZIP code for your San Jose address."
    return {"fulfillment_type": kind, "fulfillment_address": address,
            "delivery_city": city, "delivery_state": state, "delivery_zip": zipcode}, errors


#verify that the checkout quote is current and belongs to this member
def _read_quote(member_id, checkout_token, quote_token):
    try:
        quote = _serializer().loads(quote_token or "", max_age=3600)
    except BadSignature:
        raise CommerceError("Your checkout quote expired. Review the current totals and place your order again.", 409)
    if not isinstance(quote, dict) or quote.get("member_id") != member_id or quote.get("token") != checkout_token:
        raise CommerceError("Your cart or prices changed. Review the current totals before placing your order.", 409)
    return quote


def create_order(member_id, values, checkout_token, quote_token):
    """Save receipt/lines, reduce stock, and clear the cart in one transaction."""
    if not re.fullmatch(r"[0-9a-f]{64}", checkout_token or ""):
        raise CommerceError("Reload checkout before placing your order.")
    if values["fulfillment_type"] == "delivery":
        #return completed orders before calling cdtfa
        #verify the address before locking inventory, then recheck the token
        with transaction() as (_, cursor):
            cursor.execute("SELECT order_id FROM Orders WHERE member_id = %s AND checkout_token = %s LIMIT 1", (member_id, checkout_token))
            existing = cursor.fetchone()
            if existing:
                return existing["order_id"]
        _read_quote(member_id, checkout_token, quote_token)
        try:
            sales_tax.verify_delivery(values, pricing_settings()[0])
        except sales_tax.TaxAddressError as error:
            raise CommerceError(error.message, error.status, error.field) from None
    with transaction() as (_, cursor):
        lock_member(cursor, member_id)
        cursor.execute("SELECT order_id FROM Orders WHERE member_id = %s AND checkout_token = %s LIMIT 1", (member_id, checkout_token))
        existing = cursor.fetchone()
        if existing:
            return existing["order_id"]
        #re-read cart prices and stock while holding the member and inventory locks
        cart = _cart_result(_cart_rows(cursor, member_id, lock=True))
        if not cart["items"]:
            raise CommerceError("Your cart is empty. Add a book before checking out.", 409)
        if not cart["can_checkout"]:
            raise CommerceError("A book in your cart is unavailable or exceeds current stock. Review your cart.", 409)
        quote = _read_quote(member_id, checkout_token, quote_token)
        if quote.get("cart") != _fingerprint(cart):
            raise CommerceError("Your cart or prices changed. Review the current totals before placing your order.", 409)
        totals = totals_for(cart, values["fulfillment_type"])
        if totals["total_cost"] > MAX_MONEY:
            raise CommerceError("This order exceeds the checkout limit. Choose pickup or remove some books and try again.", 409)
        address = pricing_settings()[2] if values["fulfillment_type"] == "pickup" else (
            f"{values['fulfillment_address']}, San Jose, CA {values['delivery_zip']}")
        #insert a receipt snapshot so later price or tax changes do not alter past orders
        cursor.execute("""
            INSERT INTO Orders(member_id, fulfillment_type, fulfillment_address, total_cost,
                               status, tax_amount, shipping_cost, checkout_token,
                               tax_rate, tax_jurisdiction, taxable_delivery)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (member_id, values["fulfillment_type"], address, totals["total_cost"], "pending",
              totals["tax_amount"], totals["shipping_cost"], checkout_token,
              totals["tax_rate"], "San Jose, CA", totals["taxable_delivery"]))
        order_id = cursor.lastrowid
        for item in cart["items"]:
            #guard the stock update and roll back the order if the available quantity changed
            cursor.execute("""
                UPDATE Books SET stock = stock - %s
                WHERE book_id = %s AND stock >= %s AND is_active = TRUE
            """, (item["quantity"], item["book_id"], item["quantity"]))
            if cursor.rowcount != 1:
                raise CommerceError("Stock changed while placing the order. Please review your cart.", 409)
            cursor.execute("INSERT INTO OrderLine(order_id, book_id, quantity, price) VALUES (%s, %s, %s, %s)",
                           (order_id, item["book_id"], item["quantity"], item["price"]))
        #clear the saved cart in the same transaction as the receipt and stock changes
        cursor.execute("DELETE FROM CartItems WHERE member_id = %s", (member_id,))
        return order_id


def list_orders(member_id=None, status_filter=None):
    """Read customer order history or the staff order list."""
    cursor = get_db().cursor(dictionary=True)
    sql = """SELECT o.*, m.name AS member_name, m.email AS member_email,
                    (SELECT COALESCE(SUM(l.quantity), 0) FROM OrderLine l
                     WHERE l.order_id = o.order_id) AS item_count
             FROM Orders o JOIN Members m ON m.member_id = o.member_id WHERE 1 = 1"""
    params = []
    if member_id is not None:
        sql += " AND o.member_id = %s"
        params.append(member_id)
    if status_filter:
        sql += " AND o.status = %s"
        params.append(status_filter)
    try:
        cursor.execute(sql + " ORDER BY o.order_id DESC", tuple(params))
        return cursor.fetchall()
    finally:
        cursor.close()


#restrict receipt queries to their owner unless the viewer is a manager
def order_detail(order_id, member_id, admin=False):
    cursor = get_db().cursor(dictionary=True)
    try:
        sql = "SELECT o.*, m.name AS member_name, m.email AS member_email FROM Orders o JOIN Members m ON m.member_id = o.member_id WHERE o.order_id = %s"
        params = (order_id,)
        if not admin:
            sql += " AND o.member_id = %s"
            params += (member_id,)
        cursor.execute(sql, params)
        order = cursor.fetchone()
        if not order:
            raise CommerceError("Order not found.", 404)
        cursor.execute("""
            SELECT l.book_id, l.quantity, l.price, b.title, a.name AS author
            FROM OrderLine l JOIN Books b ON b.book_id = l.book_id
            JOIN Authors a ON a.author_id = b.author_id
            WHERE l.order_id = %s ORDER BY l.book_id
        """, (order_id,))
        lines = cursor.fetchall()
        for line in lines:
            line["price"] = money(line["price"])
            line["line_total"] = line["price"] * line["quantity"]
        order["subtotal"] = sum((line["line_total"] for line in lines), Decimal("0.00"))
        return order, lines
    finally:
        cursor.close()


#allow only the next fulfillment steps or a valid cancellation
def status_choices(order):
    if order["status"] == "pending":
        return ["processing", "cancelled"]
    if order["status"] == "processing":
        return ["ready" if order["fulfillment_type"] == "pickup" else "shipped", "cancelled"]
    return {"ready": ["picked_up"], "shipped": ["delivered"]}.get(order["status"], [])


def change_order_status(order_id, member_id, new_status, admin=False):
    """Update fulfillment status and restore reserved stock on cancellation."""
    with transaction() as (_, cursor):
        owner_id = member_id
        if admin:
            cursor.execute("SELECT member_id FROM Orders WHERE order_id = %s", (order_id,))
            owner = cursor.fetchone()
            if not owner:
                raise CommerceError("Order not found.", 404)
            owner_id = owner["member_id"]
        lock_member(cursor, owner_id)
        cursor.execute("SELECT * FROM Orders WHERE order_id = %s AND member_id = %s FOR UPDATE", (order_id, owner_id))
        order = cursor.fetchone()
        if not order:
            raise CommerceError("Order not found.", 404)
        #repeat status requests do not restore cancelled stock a second time
        if new_status == order["status"]:
            return
        if not admin and (new_status != "cancelled" or order["status"] != "pending"):
            raise CommerceError("Only pending orders can be cancelled.", 409)
        if admin and new_status not in status_choices(order):
            raise CommerceError("That status change is not allowed for this order.", 409)
        if new_status == "cancelled":
            cursor.execute("SELECT book_id, quantity FROM OrderLine WHERE order_id = %s ORDER BY book_id", (order_id,))
            for line in cursor.fetchall():
                cursor.execute("SELECT book_id FROM Books WHERE book_id = %s FOR UPDATE", (line["book_id"],))
                cursor.fetchone()
                cursor.execute("UPDATE Books SET stock = stock + %s WHERE book_id = %s", (line["quantity"], line["book_id"]))
        cursor.execute("UPDATE Orders SET status = %s WHERE order_id = %s", (new_status, order_id))
