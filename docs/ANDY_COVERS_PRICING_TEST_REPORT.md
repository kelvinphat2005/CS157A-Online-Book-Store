# Book covers, delivery, and sales-tax verification

Verified December 4, 2026, against the team's latest supplied source:
`CS157A-Online-Book-Store-main (7).zip`, commit
`db154f0b078cd9954b009386db06b9fc7d1fda5f`.

## Results

| Verification | Result |
| --- | --- |
| Complete automated suite, including MySQL | **482 passed**, no failures or skips; 56.01 seconds |
| Original suite retained | 364 cases, with expectations updated for the new pricing/address rules |
| New automated cases | **118**: 53 cover cases, 55 pricing/address cases, 10 MySQL cases |
| Real MySQL coverage within the full suite | **35 passed** |
| Browser workflow and responsive checks | **40 passed**, desktop and mobile |
| Live CDTFA-verified delivery orders | **2 completed**, paid and free delivery |
| Browser JavaScript errors / unexpected server errors | **0 / 0** |
| Fresh Schema.sql and data.sql import | All **7 tables have 15 rows each**, no NULL seed fields |

Tests ran on Linux with Python 3.12, Flask 3.1.3, mysql-connector-python
26.10.0, Pillow 13.0.0, pytest 9.2.0, MySQL 8.4.13, and Chromium
156.0.8078.79. PowerShell setup/application commands are provided in the update
package; this update has not been executed natively on Windows here.

## Cover upload and manager workflows

`tests/test_book_covers.py` covers JPEG/PNG/WebP decoding, corrupt files,
disallowed formats, empty uploads, size and pixel limits, animated images,
request-size limits, EXIF rotation, metadata removal, transparency, resizing,
generated filenames, traversal attempts, cache and MIME headers, and missing-file
placeholders. It checks manager-only previews/uploads, CSRF, create/replace/remove
operations, stale-form conflicts, quick updates preserving covers, disk errors,
filename collisions, and database failure cleanup.

`tests/test_covers_pricing_mysql.py` also tests actual file/row persistence,
concurrent cover updates, trigger-forced rollback of new files and authors,
and repeated upgrades of a database with legacy records.

## Pricing, tax, and order integrity

The final policy uses a **$10 delivery fee at subtotals of $30.00 or below**,
free delivery at subtotals greater than $30.00, and a 10% San Jose tax on books
and paid bookstore delivery. Pickup has no delivery fee. Calculations use
Decimal and round half cents up once on the combined taxable amount.

| Book subtotal | Fulfillment | Fee | Tax | Saved total |
| ---: | --- | ---: | ---: | ---: |
| $12.50 | Pickup | $0.00 | $1.25 | $13.75 |
| $12.50 | Delivery | $10.00 | $2.25 | $24.75 |
| $29.99 | Delivery | $10.00 | $4.00 | $43.99 |
| $30.00 | Delivery | $10.00 | $4.00 | $44.00 |
| $30.01 | Delivery | $0.00 | $3.00 | $33.01 |

`tests/test_san_jose_pricing.py` checks these boundaries, checkout previews,
historical snapshots, required address/city/state/ZIP validation, quote changes,
tax rounding and settings, exact request encoding and endpoint, timeouts,
malformed/oversized API responses, ambiguous/out-of-city addresses, ZIP/rate
mismatches, and lookup outages. Pickup bypasses the address API. Invalid quotes
do not trigger a lookup. A lookup happens outside inventory locks, and a retry
for an already completed order succeeds even during an API outage.

Real MySQL tests exercise $29.99/$30.00/$30.01 orders, concurrent duplicate
delivery submissions producing one order, and migrations that preserve existing
members, books, orders, and amounts. Existing cart, stock, authorization,
authentication, review, and staff tests remain in the complete suite.

Unit and MySQL tests use deterministic CDTFA-shaped responses, including failure
responses. This keeps the automated suite repeatable and offline. The separate
browser run exercised the real CDTFA service with `1 Washington Sq`, San Jose,
CA 95192, and completed both paid and free delivery orders.

## Browser verification

Desktop and mobile checks cover creating a book with a cover, manager preview,
replacement and old-file cleanup, catalog/product images, correct fee and tax
totals, address fields, paid/free checkout, receipt amounts after a catalog price
change, pickup, customer denial at manager previews, and removing a cover.
Ten screenshots document the flows. No horizontal viewport overflow was found
on the checked desktop or mobile pages.

## Running the checks locally

After installing requirements and running `flask --app wsgi upgrade-store`, use
your existing MYSQL_* environment settings and a local MySQL account allowed to
create/drop disposable test databases:

```powershell
$env:BOOKSTORE_TEST_MYSQL = "1"
try {
    .\.venv\Scripts\python.exe -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed. Do not commit yet." }
}
finally {
    Remove-Item Env:BOOKSTORE_TEST_MYSQL -ErrorAction SilentlyContinue
}
```

Without BOOKSTORE_TEST_MYSQL, the 447 non-MySQL tests run and 35 integration
tests are skipped. These results verify the supplied implementation and tested
scenarios; they are not a claim about unknown instructor tests or payment
processing, which this class project does not implement.
