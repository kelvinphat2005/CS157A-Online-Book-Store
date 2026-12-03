# Cart, checkout, and orders

This update builds on the supplied main branch's Flask authentication, catalog,
MySQL Connector/Python, and existing schema. It keeps the site's current design
and name, Books, Books & Books.

This revised package targets `CS157A-Online-Book-Store-main (3).zip`, matching
upstream main commit `11c0d5afcaa1d99e244db4807c45aa081d180026`. It preserves
the team's reviews routes, templates, styles, and nine review tests. The app
factory registers reviews together with the new cart and checkout blueprints.

## Features

- Each member has a cart saved in MySQL, retained across logout/login.
- Cart quantities can be added, updated, removed, and cleared.
- Checkout supports pickup/delivery, server-priced totals, and address validation.
- Order creation, line prices, stock changes, and cart clearing commit together.
- Signed quotes detect changed carts/prices. Successful checkout replays return
  the original receipt instead of placing another order.
- Members see their own history/receipts and can cancel pending orders.
- Admins can view orders and make allowed fulfillment-status changes.
- Cancellation restores stock once. SQL row locks protect competing purchases.
- Forms use CSRF tokens and SQL uses parameters rather than string-built input.

Checkout places a class-project order. It does not collect card details or charge
money. Adding a real payment provider would be a separate feature.

## Apply to your local team repository

The delivery ZIP includes a patch against the exact uploaded main branch and a
complete updated source folder. To preserve your team's Git history, open its
repository in VS Code and use Terminal > New Terminal:

```powershell
git switch -c andy-cart-checkout-orders
git apply --check "C:\path\to\cart-checkout-orders.patch"
git apply "C:\path\to\cart-checkout-orders.patch"
git status --short
```

Create that branch only if it does not already exist. If the earlier patch
stopped at `git apply --check`, no files were applied and you can remain on the
already-created `andy-cart-checkout-orders` branch. Use the patch from this
revised package; it replaces the earlier patch for the older main-branch ZIP.

Replace the patch path with its extracted location. If the check finds a
conflict, resolve it against your team's newer edits before applying. The source
folder is supplied for comparison. This package does not push to GitHub.

## Upgrade your existing database on Windows

From the folder containing `wsgi.py`, use your existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

If there is no virtual environment yet, first run `py -m venv .venv`.
Use the same MYSQL_* values as your working login feature. For example, if your
database is still named `bookstore_andy_dev`:

```powershell
$env:MYSQL_DATABASE = "bookstore_andy_dev"
$env:MYSQL_HOST = "localhost"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
```

If you need to supply the password, this prompt keeps its literal value out of
the command history:

```powershell
$bookstoreCredential = Get-Credential -UserName "root" -Message "Local MySQL connection"
$env:MYSQL_PASSWORD = $bookstoreCredential.GetNetworkCredential().Password
```

Run the upgrade and start the server in that same terminal:

```powershell
.\.venv\Scripts\python.exe -m flask --app wsgi upgrade-commerce
.\.venv\Scripts\python.exe -m flask --app wsgi run --debug
```

Open http://127.0.0.1:5000. If necessary, add `--port 5001` to the server command
and open port 5001. MySQL Server must be running; Workbench is its client.

The upgrade is safe to rerun. It adds CartItems and the new order columns/index/
constraints without dropping existing records or inserting sample carts into
real accounts. It does not run Schema.sql or data.sql.

Schema.sql begins with DROP TABLE statements. Use it only in a fresh/disposable
database. For a new demo database, select that database in Workbench and execute
the updated Schema.sql followed by data.sql. The demo seed has at least 15 rows
in each of the seven tables. You can register a new account through the website
without needing the seeded members' passwords.

## Configure demo pricing

Set these before starting Flask:

```powershell
$env:CHECKOUT_TAX_RATE = "0.00"
$env:DELIVERY_FEE = "4.99"
$env:PICKUP_ADDRESS = "Store pickup at 1 Washington Sq, San Jose, CA 95192"
```

These are configurable project defaults. A tax rate of `0.08` means 8%. Tax is
calculated on the book subtotal and rounded to cents; delivery is added after
tax. Pickup has no delivery fee. Stored purchase prices and tax/delivery amounts
keep receipts stable after catalog/configuration changes. Quantities are limited
to 99 per book and the available stock. The cart does not reserve inventory;
checkout locks and rechecks it before saving the order.

## Browser checks

1. Register/sign in, open a book, and add it to the cart. Add another book,
   update a quantity, remove an item, and clear the cart.
2. Sign out and back in. The same account retains its saved cart; another
   account has its own cart.
3. Compare pickup/delivery totals. Delivery requires an address, while pickup
   uses the configured location.
4. Place an order. Check the receipt/history, cleared cart, and reduced stock.
   Refreshing the receipt displays the same order.
5. Cancel a pending order. Check that its status changes and stock returns once.
6. As an admin, open order management and test the allowed pickup/delivery
   status transitions. A customer cannot manage orders or access another
   customer's receipt by changing its URL.

## Automated checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The default tests execute SQL through an isolated SQLite test adapter. The
application always uses MySQL Connector/Python. To run the real MySQL transaction,
locking, concurrency, and migration tests as well:

```powershell
$env:BOOKSTORE_TEST_MYSQL = "1"
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:BOOKSTORE_TEST_MYSQL
```

Those tests create randomly named test databases on the configured server and
drop only those test databases. The test user needs create/drop-database rights.
See the verification report for the actual results and tested environment.

## Integration and requirements

The catalog, detail content, reviews, and staff workspace remain your teammates'
areas. Shared-page changes add cart navigation, an Add to cart form, and an order
management link. The order-management implementation lives in the Orders routes.

CartItems is a seventh relation with a composite member/book key. Orders and
OrderLine remain the purchase records; subtotal is derived from immutable line
prices rather than stored redundantly. Update the final ER diagram/report with
this new relation and order fields. The relational-schema document is updated.

The recovered professor instructions require direct SQL through a database
driver, CRUD, three layers, BCNF, at least six tables for three members, 15 seed
rows per table, no NULL seed fields, and individual Git/progress records. Keep
your own commits for this contribution. Your team's original proposal also
requires pickup/delivery and calculations for books, shipping, and tax.
