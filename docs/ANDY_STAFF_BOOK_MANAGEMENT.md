# Staff book management

This update targets `CS157A-Online-Book-Store-main (6).zip`, from main commit
`64f144ceca4ad7c076e9d6dc567df2aee10e4df5`. It builds on the
team's existing stock/price form and preserves authentication, public catalog,
reviews, cart, checkout, order management, and the Books, Books & Books design.

## Available controls

Sign in as an existing admin and open `/staff/`.

Public registration creates customer accounts. If you need a staff login for
your local development database, promote your own already-registered account in
MySQL Workbench (replace the example email), then sign out and sign in again:

```sql
USE bookstore_andy_dev;
UPDATE Members SET role = 'admin' WHERE email = 'your-registered-email@example.com';
SELECT member_id, name, email, role FROM Members
WHERE email = 'your-registered-email@example.com';
```

Use the database name configured for your app if it differs from this example.

- **Add a book:** enter title, author, publisher, description, price, stock,
  and catalog status. Choose an existing author, or select **Add a new author**
  and enter the name. An existing matching author name is reused.
- **Edit details:** change all book fields, including its author and availability.
- **Quick update:** change one row's stock and price without opening the full form.
- **Deactivate:** remove a book from the public catalog and prevent new purchases.
- **Reactivate:** return an inactive book to the public catalog.
- **Manage customer orders:** open the existing staff order-management page.

Deactivation is how staff remove a book from sale. Its database record, order
lines, price snapshots, reviews, and saved-cart references are retained. Existing
receipts remain available. A cart containing an inactive book asks the customer
to remove it before checkout. Authors can share the same name; the author-name
lookup avoids an obvious duplicate but does not impose a new uniqueness rule.

## Validation

Validation runs on the server as well as in the HTML controls:

| Field | Accepted values |
| --- | --- |
| Title | Required; 1–255 characters on one line |
| Author | Existing author ID, or the explicit new-author option |
| New author | When selected, required; 1–100 characters on one line |
| Publisher | Required; 1–100 characters on one line |
| Description | Required; 1–5,000 characters; line breaks allowed |
| Stock | ASCII whole number from 0 through 2,147,483,647 |
| Price | Plain decimal from 0 through 99,999,999.99; at most two decimal places |
| Availability | Available or Inactive |

Prices use Python `Decimal`; fractional cents are rejected rather than rounded.
Negative numbers, NaN, infinity, scientific notation, invalid author IDs,
oversized fields, and control characters are rejected. All new/fully edited
books have populated publisher and description fields. Existing nullable schema
definitions and legacy records are unchanged; this feature needs no migration.

Only admins can use these routes, including direct POST requests. Every write
requires the browser session's CSRF token. SQL uses connector parameters, and
Jinja escapes user-supplied text on the HTML pages.

## Stock consistency and database failures

Every existing-book form includes a signed version of the book's values, bound
to the admin and book, with a two-hour lifetime. Before a write, the application
locks that Books row and compares it with the version the admin opened.

If checkout, cancellation, or another staff save changed the book, the stale
submission receives HTTP 409 and makes no changes. Quick updates reload the
current row. The full form retains the drafted text while refreshing stock,
price, and availability. Review those fields before saving again. Expired or
tampered forms receive HTTP 400; reload the form before retrying.

A new author and its book are saved in the same SQL transaction. If either
write fails, both roll back. A database outage displays a retry message and
HTTP 503 instead of showing an apparently empty inventory.

## Windows tests

In the project folder, use the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

To run only the new staff behavior tests:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_staff.py
```

For real MySQL tests, keep your working `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`,
and `MYSQL_PASSWORD` environment settings. MySQL Server must be running, and
that account must be able to create/drop disposable test databases:

```powershell
$env:BOOKSTORE_TEST_MYSQL = "1"
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:BOOKSTORE_TEST_MYSQL
```

The new MySQL tests create random `bookstore_staff_test_*` databases and remove
only the databases they created. They do not run Schema.sql on the configured
project database. The project's Schema.sql itself remains destructive and is
for fresh databases only.

## Manual checks

1. Sign in as an admin; verify the inventory and customer-order link.
2. Add a book and new author; find that book through the public catalog.
3. Edit its title, publisher, description, price, stock, and author.
4. Try invalid prices/stock and an empty required field; verify no record changes.
5. Open the edit form in two tabs. Save one; confirm the other reports a conflict.
6. Open a staff form, purchase that book as a customer in a separate browser
   session, and confirm the old staff form cannot restore the sold stock.
7. Deactivate a purchased book; verify it disappears from the catalog while its
   receipt remains available. Reactivate it and verify its reviews remain.
8. Sign in as a customer; direct staff URLs should return HTTP 403.
9. Repeat the add/edit workflow in a narrow browser window. The inventory table
   scrolls within its own region, while the forms fit the page width.
