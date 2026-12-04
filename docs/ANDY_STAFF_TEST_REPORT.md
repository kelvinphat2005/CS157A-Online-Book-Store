# Staff book management: verification report

The update passed **364 automated tests**, including **25 real MySQL tests**,
and **29 desktop/mobile browser checks**. Of the automated cases, **158 are new
staff cases**: 148 behavior cases and 10 real MySQL cases.

Source baseline: `CS157A-Online-Book-Store-main (6).zip`, main commit
`64f144ceca4ad7c076e9d6dc567df2aee10e4df5`.

## Automated results

```text
Default suite:         339 passed, 25 skipped in 30.77s
Real MySQL enabled:    364 passed in 38.64s
```

| Area | Cases | Result |
| --- | ---: | --- |
| Authentication | 65 | Pass |
| Public catalog and book details | 22 | Pass |
| Reviews | 9 | Pass |
| Cart | 44 | Pass |
| Checkout | 32 | Pass |
| Order history, cancellation, and staff order status | 19 | Pass |
| Existing real MySQL authentication | 8 | Pass |
| Existing real MySQL commerce/migrations | 7 | Pass |
| New staff behavior tests | 148 | Pass |
| New real MySQL staff tests | 10 | Pass |
| **Total** | **364** | **Pass** |

The default suite uses the existing isolated SQLite adapter for behavior tests;
the application itself still connects directly to MySQL. The 25 integration
cases are skipped unless `BOOKSTORE_TEST_MYSQL=1`. All were enabled for the
full run. Real transaction/concurrency claims below come from MySQL tests.

## New staff behavior coverage

- Admin-only access to inventory, new/edit forms, quick saves, and availability
  actions; customers and signed-out requests cannot write.
- CSRF checks on every staff mutation, including missing, wrong, and non-ASCII
  tokens. GET requests cannot perform quick updates or status changes.
- New books appear in the public catalog and detail page with populated fields.
- Existing/new author selection, matching-name reuse, missing-author handling,
  and atomic author/book creation.
- Required fields, missing fields, whitespace, maximum lengths, forbidden
  control characters, Unicode author names, and multiline descriptions.
- Exact stock and price boundaries, zero values, negative quantities, fractional
  stock, integer overflow, NaN/infinity, exponent notation, excessive monetary
  precision, non-ASCII numbers, and malformed requests.
- Full metadata edits, author changes, legacy missing metadata, unchanged saves,
  and quick-update requests that try to alter unrelated fields.
- Deactivation/reactivation preserve reviews, saved carts, orders, and lines.
  Public browsing hides inactive books, while receipts remain available.
- Missing/tampered/expired version tokens; tokens bound to the book and admin.
- Stale forms after changes to every tracked field. Conflicts make no writes;
  the full form retains drafted text and refreshes current inventory values.
- Parameterized SQL and HTML escaping; user text is not treated as SQL or HTML.
- Database outage responses, rollback after failed writes, and closed database
  cursors/connections.

## New real MySQL cases

1. Create a book and Unicode author; verify exact stored decimal price and no
   NULL values in the new book.
2. Save the actual MySQL INT and DECIMAL upper boundaries without truncation.
3. Two admins submit forms opened at the same version concurrently: one saves,
   the other gets HTTP 409, and the winning stock/price pair remains intact.
4. A customer buys a copy after a staff form is opened: the old form gets HTTP
   409 and cannot restore the sold stock.
5. Staff price changes invalidate an already-open customer checkout quote.
6. Deactivation blocks a pending checkout, preserves an earlier purchase and
   review, and reactivation restores the public book page.
7. Force book creation to fail using a MySQL trigger: the new author rolls back.
8. Force a full book edit to fail using a MySQL trigger: its new author also
   rolls back and the original book remains intact.
9. Editing the current catalog price preserves the original order-line price.
10. Race staff stock editing against checkout and verify the resulting stock
    reflects whichever operation acquired the book lock first.

Each integration case uses a random disposable database and cleans up only that
database. These tests do not modify the developer's configured project database.

## Real browser checks

All 29 checks passed against the actual Flask/MySQL application in Chromium,
at desktop width 1440 and mobile width 390. The checks exercised:

- Admin sign-in and the seeded inventory; the existing Manage customer orders link.
- Add a book/new author, edit metadata, and save a quick stock/price update.
- Browser rejection of fractional cents and server rejection of a crafted NaN price.
- Conflicting edits in two tabs, refreshed stock, and retained draft text.
- Customer visibility of new details, review submission, and purchasing the book.
- A real customer checkout making an old staff edit conflict.
- Deactivation hiding the book from its detail page/search, retaining the
  receipt, and reactivation preserving the review.
- Customer rejection from staff forms.
- Desktop and mobile width checks. The inventory scrolls inside its own region;
  add/edit forms fit the viewport. A mobile form submission saved successfully.

No browser JavaScript errors or unexpected server HTTP 5xx responses occurred.
Six screenshots were inspected internally. Browser checking caught and fixed
an inventory overflow caused by positioned accessibility labels on narrow screens.

## Schema and environment

The original Schema.sql/data.sql were also loaded into a fresh MySQL database:
all seven tables had 15 rows, with no NULL fields in the seed records. This
feature uses the existing tables and needs no database migration. Publisher
and summary remain nullable in the legacy schema, while new/full staff forms
require both values.

Verification ran on Linux, Python 3.12, Oracle MySQL 8.4.13/InnoDB, and Chromium
156.0.8078.79. Windows commands are provided in ANDY_STAFF_BOOK_MANAGEMENT.md;
this update was not executed on a native Windows machine here. The browser
driver and private database/runtime files are verification infrastructure and
are not dependencies of the submitted application.
