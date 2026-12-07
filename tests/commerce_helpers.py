#shared checkout forms and temporary order records for tests
import html
import re
import sqlite3

from conftest import token


def post_form(client, path, **values):
    values.setdefault("csrf_token", token(client, "/"))
    return client.post(path, data=values)


#read fresh quote and csrf tokens before posting a checkout form
def checkout_form(client, fulfillment_type="pickup", **values):
    response = client.get("/checkout/")
    assert response.status_code == 200, response.text
    hidden = dict(re.findall(r'name="([^"]+)"\s+value="([^"]*)"', response.text))
    fields = {
        name: html.unescape(hidden[name])
        for name in ("csrf_token", "checkout_token", "quote_token")
    }
    fields.update(fulfillment_type=fulfillment_type, fulfillment_address="22 Reader Lane",
                  delivery_city="San Jose", delivery_state="CA", delivery_zip="95112")
    fields.update(values)
    return fields


def scalar(database, statement, params=()):
    with sqlite3.connect(database) as connection:
        return connection.execute(statement, params).fetchone()[0]


def execute(database, statement, params=()):
    with sqlite3.connect(database) as connection:
        connection.execute(statement, params)


#create a receipt and matching stock change for order workflow tests
def seed_order(database, member_id=1, status="pending", fulfillment_type="pickup", quantity=2):
    with sqlite3.connect(database) as connection:
        cursor = connection.execute(
            """INSERT INTO Orders(member_id,fulfillment_type,fulfillment_address,
               total_cost,status) VALUES (?,?,?,?,?)""",
            (member_id, fulfillment_type, "Store pickup", quantity * 12.50, status),
        )
        order_id = cursor.lastrowid
        connection.execute(
            "INSERT INTO OrderLine(order_id,book_id,quantity,price) VALUES (?,?,?,?)",
            (order_id, 1, quantity, 12.50),
        )
        connection.execute("UPDATE Books SET stock=stock-? WHERE book_id=1", (quantity,))
    return order_id
