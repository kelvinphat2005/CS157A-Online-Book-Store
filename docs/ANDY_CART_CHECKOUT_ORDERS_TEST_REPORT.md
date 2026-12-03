# Cart, checkout, and orders verification

The revised implementation passed **206 automated tests** against an isolated
Oracle MySQL 8.4.13 server and **22 browser checks** against the real Flask/MySQL
application. All original authentication, catalog, and review tests still pass.

This package is based on `CS157A-Online-Book-Store-main (3).zip`, whose Git tree
matches upstream main commit `11c0d5afcaa1d99e244db4807c45aa081d180026`.
The team's review routes, shared styles, review form, and review tests were
preserved byte for byte. The app factory explicitly retains the reviews
blueprint while adding commerce initialization and the cart/checkout blueprints.

## Tested environment

- Linux x86_64, Python 3.12.16
- Flask 3.1.3, MySQL Connector/Python 26.10.0, pytest 9.2.0
- Oracle MySQL Community Server 8.4.13, InnoDB
- Chromium 156.0.8078.79; desktop width 1440 and mobile viewport width 390

The application uses MySQL directly. SQLite is used only by the isolated default
test adapter. Windows setup commands are included in the feature guide; a native
Windows execution was not performed in this environment.

## Automated result

```text
BOOKSTORE_TEST_MYSQL=1 python -m pytest -q
206 passed in 20.43s
```

| Test module | Cases | Result |
| --- | ---: | --- |
| Existing authentication | 65 | Pass |
| Existing public catalog/detail | 22 | Pass |
| Team's review feature | 9 | Pass |
| Saved cart behavior | 44 | Pass |
| Checkout behavior | 32 | Pass |
| Order history, receipts, cancellation, staff status | 19 | Pass |
| Existing real MySQL authentication | 8 | Pass |
| New real MySQL commerce and migration | 7 | Pass |
| **Total** | **206** | **Pass** |

Without the opt-in MySQL variable, the default suite has 191 passing cases and
15 skipped MySQL integration cases. The full run above enabled all 15.

Behavior coverage includes login requirements, CSRF on mutations, quantity and
address validation, multiline delivery addresses, account/cart isolation,
cart persistence across login/logout, inactive/out-of-stock books, exact decimal
rounding, pickup/delivery totals, ignored client-supplied prices, stale/tampered
quotes, duplicate submissions, purchase-price snapshots, ownership checks,
cancellation restrictions, status transitions, and unavailable-database responses.

The seven real MySQL cases verify:

1. Checkout with actual schema, stored tax/delivery amounts, inventory, and lines.
2. Two customers concurrently trying to buy the last copy: one order succeeds,
   the other receives a stock conflict, and stock never becomes negative.
3. Simultaneous duplicate checkout submissions: both return the same receipt and
   only one order, one set of lines, and one stock reduction are recorded.
4. A deliberate database-trigger failure during the second order line: the
   order, both stock changes, and cart clearing are all rolled back.
5. Concurrent cancellation: stock is restored only once.
6. Repeated non-destructive schema upgrades with existing rows preserved.
7. Upgrade from the original schema while retaining historical orders/lines.

## Fresh schema and sample data

Schema.sql and data.sql were executed together on the real MySQL engine in a
new disposable database. Every table contained 15 rows, and no row had a NULL
field: Authors, Members, Books, Orders, OrderLine, Reviews, and CartItems.
This checks the sample-data requirement after adding the saved-cart relation.

## Real browser result

All **22 checks passed**: 12 workflow checks plus 10 viewport-overflow checks.
The run registered a new customer, signed in through the HTML forms, edited a
two-book cart, signed out/back in, compared server-priced pickup/delivery totals,
validated the delivery address, placed delivery and pickup orders, inspected
receipts/history, checked cart clearing, cancelled a pending order, verified
another account's access restrictions, and fulfilled a pickup order as an admin.
It also posted and deleted a review through the team's existing book-detail
forms while checking that the Add to cart form remained available.

Desktop and mobile cart, checkout, receipt/history, and admin pages had no
horizontal body overflow. Nine screenshots were captured for internal visual
review. No browser JavaScript errors or unexpected HTTP 5xx responses occurred.

## Scope and project settings

Checkout records a class-project order and does not capture real payments.
Default demo settings are 0% tax, $4.99 delivery, and free pickup; all are
configurable. Tests also use nonzero tax rates to exercise cent rounding.
The cart does not reserve stock before checkout. Quotes expire after one hour.

The cart and order implementation uses direct parameterized SQL through the
existing MySQL connector. No ORM or external payment service was added.
The original book/review/staff modules were preserved apart from small links
and the Add to cart form needed to enter this flow.
