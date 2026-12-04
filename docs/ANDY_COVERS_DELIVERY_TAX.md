# Book covers, free local delivery, and San Jose tax

Source: `CS157A-Online-Book-Store-main (7).zip`, commit
`db154f0b078cd9954b009386db06b9fc7d1fda5f`.

## Manager workflow

Sign in with an admin account and open `/staff/`.

1. Use **Add a book** to create a title with an optional cover file.
2. Use **View product** to preview the cover and all details, including inactive
   books that customers cannot open.
3. Use **Edit details** or **Edit book & cover** to choose a replacement image.
4. To remove a cover, check **Remove the current cover** and save. A placeholder
   appears until another image is uploaded.

The catalog, customer book page, manager inventory thumbnail, manager preview,
and edit form all use the same stored cover. Cover updates participate in the
existing stale-form protection, so an old upload form cannot overwrite newer
inventory changes. Quick stock/price saves preserve the current cover.

Uploads accept JPEG, PNG, and still WebP images, up to 5 MB and 12 million
pixels. The server decodes the image, applies EXIF orientation, resizes within
1200 by 1800 pixels without changing aspect ratio, flattens transparency onto
white, and saves a fresh JPEG without the original metadata. Generated filenames
are independent of the client filename. SVG, HTML, corrupt files, animation,
oversized files, and pixel bombs are refused.

Only admins can upload; every write requires CSRF and a valid book-version
token. A failed database write removes its newly saved cover and retains the
previous cover. Old cover cleanup happens after a successful commit and checks
that another book is not using that file.

## Storage choice and sharing images

MySQL can store image bytes in BLOB columns. This implementation keeps image
files outside the source tree and stores only `Books.cover_filename` in MySQL.
That keeps catalog queries and database backups smaller and lets browsers cache
images using immutable filenames.

The default directory is `instance/book-covers/` within the project. It persists
across server restarts and Git updates. The `BOOK_COVER_FOLDER` environment
variable can select another persistent directory. Uploaded files are ignored by
Git. They are not part of the code commit or automatically shared through GitHub.

Back up/move the **database and cover directory together**. Teammates running
independent local databases need the corresponding database records and files;
alternatively, everyone can use the same deployed server. If an image is missing,
the pages display a placeholder. For a larger deployment, this directory can be
replaced by shared/object storage while keeping image metadata in the database.

## Delivery and tax behavior

The supported business model is ordinary taxable retail sales of printed books,
San Jose store pickup, and the bookstore's own delivery service within the City
of San Jose. This is not a multi-state or tax-exemption checkout.

- Book subtotal **greater than $30.00 before tax**: delivery is free.
- Book subtotal **equal to or below $30.00**: delivery is $10.00.
- Pickup is always free.
- The configured San Jose rate is **10%**, verified with CDTFA on December 4, 2026.
- Books and paid bookstore delivery are taxable under this delivery model.
- Tax is rounded once on the combined taxable amount, to the nearest cent with
  half cents rounded up, using `Decimal` throughout.

| Book subtotal | Fulfillment | Delivery | Tax | Total |
| ---: | --- | ---: | ---: | ---: |
| $12.50 | Pickup | $0.00 | $1.25 | $13.75 |
| $12.50 | Delivery | $10.00 | $2.25 | $24.75 |
| $29.99 | Delivery | $10.00 | $4.00 | $43.99 |
| $30.00 | Delivery | $10.00 | $4.00 | $44.00 |
| $30.01 | Delivery | $0.00 | $3.00 | $33.01 |

Delivery checkout collects a street/apartment address, fixed San Jose/CA city
and state, and a five-digit ZIP code. Before inventory locks are acquired, the
server checks the address with CDTFA's public API. It requires a precise match,
the requested ZIP, and a San Jose tax jurisdiction at the configured rate.
Ambiguous/out-of-area results are refused. A changed rate or lookup outage keeps
the cart and asks the customer to retry or use pickup; it never guesses a rate.
No API key is required. Delivery checkout requires internet access to CDTFA;
pickup does not call the address service.

The signed checkout quote includes the free-delivery threshold and delivery
taxability setting. Completed checkout retries return the original receipt even
if the tax service is later unavailable. Orders store tax rate, jurisdiction,
taxable-delivery flag, tax amount, and fee as historical snapshots. Existing
receipts retain their original amounts; legacy unknown rates are not invented.

Review the rate when deploying or when local rates change. The delivery lookup
refuses a rate mismatch until the server setting is updated. The code does not
file taxes or process payments; checkout remains a class-project order recorder.

## Official sources

- [CDTFA city/county rates, effective October 1, 2026](https://cdtfa.ca.gov/taxes-and-fees/rates.aspx): City of San Jose, 10.000%.
- [CDTFA Publication 100: applying sales tax to delivery](https://cdtfa.ca.gov/formspubs/pub100/applying-sales-tax.htm): own-vehicle delivery is generally taxable; carrier exclusions have separate conditions.
- [CDTFA Regulation 1700](https://cdtfa.ca.gov/lawguides/vol1/sutr/1700.html): sales tax reimbursement and nearest-cent rounding.
- [CDTFA address tax-rate API](https://services.maps.cdtfa.ca.gov/): address, jurisdiction, confidence, and rate response contract.
- [CDTFA Publication 105](https://cdtfa.ca.gov/formspubs/pub105/basic-rules.htm): district rates depend on delivery location.

## Upgrade an existing local database

Apply the source patch, then use the existing VS Code PowerShell terminal and
your working MYSQL_* settings. This command adds columns to Books and Orders;
existing accounts, books, orders, reviews, and carts are preserved.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:CHECKOUT_TAX_RATE = "0.10"
$env:DELIVERY_FEE = "10.00"
$env:FREE_DELIVERY_OVER = "30.00"
.\.venv\Scripts\python.exe -m flask --app wsgi upgrade-store
```

`upgrade-store` is safe to repeat. The older `upgrade-commerce` command remains
an alias. Schema.sql still drops tables and is for fresh databases only; this
upgrade does not run Schema.sql or data.sql on your development database.

## Tests and running

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

For the full suite, keep MySQL Server running and use a test account that can
create/drop disposable databases. Unit and MySQL tests use deterministic tax
responses; they do not need internet access. Live API behavior was checked
separately through the actual browser/Flask checkout.

```powershell
$env:BOOKSTORE_TEST_MYSQL = "1"
try {
    .\.venv\Scripts\python.exe -m pytest -q
}
finally {
    Remove-Item Env:BOOKSTORE_TEST_MYSQL -ErrorAction SilentlyContinue
}
.\.venv\Scripts\python.exe -m flask --app wsgi run --debug
```

Open http://127.0.0.1:5000/staff/ as a manager to upload covers. For a local
delivery demonstration, `1 Washington Sq`, San Jose, CA `95192` is a public
address that was accepted by the live CDTFA lookup during verification.
