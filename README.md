# Online Book Store

This is a project for CS 157A. Our goal is to create an online bookstore that allows for customers to easily find books they want and order them. Giving the option to place the order for pickup near their location or delivery right to them.

## Purpose

We aim to provide book lovers with a way to order the books they want in a simple and efficient way with ease of pickup and delivery. Our main objective is to build a database to store books, members, and order information. Customers will be able to authenticate themselves and track their current and past orders. Staff will be able to view and manage inventory and see all orders.

# Database Schema

## Entities

- Books: Stores the book catalog, prices, and available stock.
    - (PK: book_id, title, FK: author id, publisher, summary, stock, is_active, price, cover_filename)
- Members: Stores registered customers and staff accounts.
    - (PK: member id, name, UNIQUE: email, password_hash, role)
- Orders: Stores customer purchases and fulfillment information.
    - (PK: order_id, FK: member_id, fulfillment_type, fulfillment_address, total_cost, tax_amount, shipping_cost, status, checkout_token, tax_rate, tax_jurisdiction, taxable_delivery)
- OrderLine: Records the books, quantities, and purchase prices associated with each order.
    - (FK: order_id, FK: book_id, quantity, price)
    - PK: (order_id, book_id)
- Reviews: Stores members’ ratings and written reviews of books.
    - (PK: review_id, FK: book_id, FK: member id, rating/score, review_text)
- Authors: Stores information about book authors.
    - (PK: author_id, name)
- CartItems: Stores each member's saved book quantities.
    - Composite PK: (member_id, book_id); both are foreign keys; quantity

# Technology

## Backend
- Python 3.10 or newer (verified with Python 3.12)
- Flask (web framework and application logic)
- MySQL Connector/Python (database connector API)
- Apache HTTP Server (serves the Flask app in deployment)

## Database
- MySQL (MySQL Workbench is used for design and administration)

## Architecture
The application follows a three-tier architecture: the website interface, the Python/Flask application logic, and the MySQL database. The application communicates with the database through MySQL Connector/Python and executes SELECT, INSERT, UPDATE, and DELETE statements through it.

## Development Environment
- VS Code (editor)
- MySQL Workbench
- Git/GitHub
- Operating systems: Windows, macOS, and Linux

## Setup
```
python3.14 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Running Locally (Development)

```
flask --app wsgi run --debug
```

### Project layout
- `wsgi.py`: entry point used by Flask and by Apache or Gunicorn
- `config.py`: application settings


## Authentication pages (Andy)

The login and registration pages connect to the existing Flask-session backend.
Member pages require login; staff pages require an admin account. Forms that
change data include CSRF protection.

## Cart, checkout, and orders (Andy)

Members can save a cart, update quantities, choose pickup or delivery, place an
order, view receipts/history, and cancel pending orders. Admins can manage order
statuses. Checkout calculates prices on the server and commits the order,
inventory changes, and cart clearing together in a SQL transaction.

The additional `CartItems(member_id, book_id, quantity)` table stores saved carts.
Orders also keep tax/delivery snapshots and a checkout token. Checkout places
class-project orders without collecting card details or processing real payments.

For an existing database, use your current MYSQL_* connection settings, then run:

```sh
python -m flask --app wsgi upgrade-commerce
python -m flask --app wsgi run --debug
```

The upgrade adds the new storage without dropping existing accounts, books,
reviews, or orders. `Schema.sql` drops tables and is for fresh databases only.

See [the setup and feature guide](docs/ANDY_CART_CHECKOUT_ORDERS.md) for Windows
PowerShell commands, pricing configuration, team integration, and manual checks.
See [the verification report](docs/ANDY_CART_CHECKOUT_ORDERS_TEST_REPORT.md) for
automated checks and results.

## Staff book management

Admins can add books with an existing or new author, edit book details, update
stock/prices, and deactivate/reactivate titles from `/staff/`. Deactivation
removes a title from sale while preserving orders, reviews, and saved carts.
The existing customer-order management link remains on the staff dashboard.

Staff forms validate required text, author selection, whole stock quantities,
and exact two-decimal prices on the server. Signed form versions and MySQL row
locks prevent an old staff form from overwriting a checkout or another admin's
inventory changes. This update uses the existing schema and needs no migration.

See [the staff guide](docs/ANDY_STAFF_BOOK_MANAGEMENT.md) for usage and Windows
test commands, and [the staff test report](docs/ANDY_STAFF_TEST_REPORT.md) for
verification results.

## Book covers, local delivery, and San Jose sales tax

Managers can upload, replace, and remove book covers from the book forms, and
preview active or inactive products. The public catalog and book detail pages
display the uploaded covers. Image files persist in `instance/book-covers/`;
MySQL stores their generated filenames. Back up/copy this directory together
with the database when moving the site. Uploads are excluded from Git.

San Jose delivery is free when the book subtotal before tax is **greater than
$30.00**. Exactly $30.00 still has the $10.00 delivery fee. The default San Jose
sales tax is **10%**, including paid bookstore delivery. Delivery addresses are
checked with CDTFA's public API; no API key is needed. Pickup works without an
address-lookup connection. Receipts retain their original tax/fee snapshots.

For an existing database, install requirements and run the non-destructive
upgrade with your working MYSQL_* settings before starting this version:

```sh
python -m pip install -r requirements-dev.txt
python -m flask --app wsgi upgrade-store
```

See [the cover and pricing guide](docs/ANDY_COVERS_DELIVERY_TAX.md) for storage,
tax sources, migration, and Windows instructions; see [its verification report](docs/ANDY_COVERS_PRICING_TEST_REPORT.md)
for test coverage and results.
