# Books, Books & Books

CS 157A online bookstore project by Andy Martin-Valencia, Kelvin Phat, and
Nishan Bhattarai.

Customers can register, browse and review books, save a cart, place pickup or
San Jose delivery orders, and view or cancel pending orders. Managers can edit
books, stock, prices, covers, and order statuses. Checkout records orders; it
does not collect online payments.

## Requirements

- Python 3.10 or newer; tested with Python 3.12.
- MySQL Server 8.0 or newer; tested with MySQL 8.4.
- MySQL Workbench or the MySQL command-line client.

The app uses Flask, Jinja templates, HTML/CSS/JavaScript, and MySQL
Connector/Python. Queries use SQL directly. No Node.js build step is needed.
MySQL Server must be running; Workbench is the client used to connect to it.

### Database API and SQL

JDBC is the database API for Java. This Python project uses
`mysql-connector-python` to connect directly to MySQL and execute SQL without
an ORM, as allowed by the project description.

| Operation | Code |
| --- | --- |
| Connect, close, and check database access | `app/db.py` |
| SELECT books, authors, and review ratings | `app/routes/books.py` |
| INSERT members and verify stored password hashes | `app/routes/auth.py` |
| INSERT and DELETE a member's reviews | `app/routes/reviews.py` |
| INSERT orders; SELECT history; UPDATE stock/status; DELETE cart items | `app/commerce.py` |
| INSERT/UPDATE books and authors | `app/staff_books.py` |
| CREATE tables, keys, indexes, and constraints | `create_schema.sql` |
| INSERT the initial sample records | `initialize_data.sql` |

SQL statements stay beside the functions that execute them. User values are
bound with `%s` parameters. Sort expressions use a fixed allowlist. Transactions
commit related changes together and roll back failed purchases or book saves.

## 1. Install dependencies

Open a terminal in the project folder. On Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

`requirements-dev.txt` installs the application packages and pytest. Use
`requirements.txt` if you only need to run the website.

## 2. Set up the database

**For a new database only**, open a connection in MySQL Workbench and run:

```sql
CREATE DATABASE IF NOT EXISTS bookstore CHARACTER SET utf8mb4;
```

Refresh the Schemas list and double-click `bookstore` to make it the default
schema. Open and run `create_schema.sql`, then open and run `initialize_data.sql`.

`create_schema.sql` drops and recreates the project tables. If you already have a
working database, skip this initialization and use it in the next step.
`initialize_data.sql` supplies 15 sample rows in each of the seven tables; it is not a
repair script for a partially populated database.

## 3. Set the connection details

In the same PowerShell terminal, enter the settings for your local server.
Change `MYSQL_DATABASE` if your database has another name, such as
`bookstore_andy_dev`.

```powershell
$env:MYSQL_HOST = "localhost"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_DATABASE = "bookstore"
$bookstorePassword = Read-Host "MySQL password" -AsSecureString
$env:MYSQL_PASSWORD = [System.Net.NetworkCredential]::new("root", $bookstorePassword).Password
$env:SECRET_KEY = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

Use the MySQL account password, not the password for a bookstore login. Repeat
the connection settings when opening a new terminal. Keeping the same
`SECRET_KEY` between server restarts keeps existing login sessions valid.

Check the connection before starting the server or running integration tests:

```powershell
.\.venv\Scripts\python.exe -m flask --app wsgi check-db
```

The check does not add or modify records. Login errors identify the relevant
MYSQL_* setting without printing the password. Use the same host, port, and
username as your working Workbench connection.

## 4. Update the tables and start Flask

The upgrade adds missing cart, cover, and receipt fields without deleting
existing records. It can be run again on an already upgraded database.

```powershell
.\.venv\Scripts\python.exe -m flask --app wsgi upgrade-store
.\.venv\Scripts\python.exe -m flask --app wsgi run --debug
```

Open <http://127.0.0.1:5000>. Stop the server with **Ctrl+C**. If port 5000 is in
use, add `--port 5001` to the run command and open port 5001 instead.

To start the app later, set the connection details in step 3 and run the Flask
command again. The older `upgrade-commerce` command is an alias for
`upgrade-store`.

### macOS and Linux

Use the same database setup. In Bash, create the environment and set the
connection details as follows, replacing the user and database if needed:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
export MYSQL_HOST=localhost MYSQL_PORT=3306 MYSQL_USER=root MYSQL_DATABASE=bookstore
read -r -s -p "MySQL password: " MYSQL_PASSWORD
export MYSQL_PASSWORD
export SECRET_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/python -m flask --app wsgi upgrade-store
.venv/bin/python -m flask --app wsgi run --debug
```

## Manager access

Public registration creates customer accounts. For manager access, register a
separate account, then run this in Workbench using its email address:

```sql
USE bookstore;
UPDATE Members SET role = 'admin' WHERE email = 'manager@example.com';
```

Use your actual database name in `USE`. Sign out and back in after changing the
role. Managers use `/staff/` for inventory and `/orders/manage` for orders.

## Covers, delivery, and tax

Managers can upload, replace, or remove a JPG, PNG, or still WebP cover from a
book's edit form, then use **View product** to preview it. Uploads are limited
to 5 MB and 12 million pixels and are saved as resized JPEG files.

Cover files are stored in `instance/book-covers/`; MySQL stores their filenames.
The directory is ignored by Git. Back up or move it with the database when
sharing local data or moving the server. A Git pull does not include uploaded
pictures. Books without an available image show a placeholder.

- Pickup is free.
- Delivery is available within the City of San Jose.
- Delivery costs $10 at book subtotals of $30 or less before tax.
- Delivery is free when the book subtotal is greater than $30 before tax.
- The configured San Jose sales tax is 10%, including paid bookstore delivery.

Delivery checkout checks the address and tax jurisdiction through CDTFA's
public API. It needs internet access; no API key is required. If the address
cannot be verified or the returned rate differs, the cart is kept so the
customer can correct the address, retry, or choose pickup. Pickup does not
call the address API. Existing receipts keep their saved prices, tax, and fees.

Settings are read from environment variables in `config.py`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `MYSQL_HOST`, `MYSQL_PORT` | `localhost`, `3306` | MySQL server |
| `MYSQL_USER`, `MYSQL_PASSWORD` | `root`, empty | MySQL account |
| `MYSQL_DATABASE` | `bookstore` | Project database |
| `SECRET_KEY` | Random per app start | Login sessions and signed forms |
| `CHECKOUT_TAX_RATE` | `0.10` | Tax rate as a decimal |
| `DELIVERY_FEE` | `10.00` | Paid delivery fee |
| `FREE_DELIVERY_OVER` | `30.00` | Free delivery above this subtotal |
| `PICKUP_ADDRESS` | `1 Washington Sq, San Jose, CA 95192` | Pickup location text |
| `BOOK_COVER_FOLDER` | `instance/book-covers/` | Persistent image directory |

Tax references: [CDTFA city rates](https://cdtfa.ca.gov/taxes-and-fees/rates.aspx),
[delivery charges](https://cdtfa.ca.gov/formspubs/pub100/applying-sales-tax.htm),
and [the address API](https://services.maps.cdtfa.ca.gov/).

## Tests

Run the tests from the project root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Most tests use a temporary SQLite database and fixed address-lookup responses.
The application itself uses MySQL. Real MySQL tests are optional and require a
running server and a MySQL account allowed to create and drop test databases.
They create their own temporary databases and do not reset the project database.
Keep the connection settings from step 3, then run:

```powershell
$env:BOOKSTORE_TEST_MYSQL = "1"
try {
    .\.venv\Scripts\python.exe -m pytest -q
}
finally {
    Remove-Item Env:BOOKSTORE_TEST_MYSQL -ErrorAction SilentlyContinue
}
```

On macOS/Linux, use `.venv/bin/python -m pytest -q` and set
`BOOKSTORE_TEST_MYSQL=1` with `export` for the MySQL tests.

## Check the submission data

After loading both SQL files into a fresh database, run:

```powershell
.\.venv\Scripts\python.exe -m flask --app wsgi check-db --require-data
```

This reads all seven tables and reports the row count and number of rows with
NULL values in any column. It succeeds only when every table has at least 15
rows and zero rows with NULL values. It never deletes, repairs, or seeds data.
An empty cover filename means no image has been uploaded; it is not SQL NULL.
Sample receipts include their saved tax, delivery fee, rate, and jurisdiction.

Run this check against the database used for the final demonstration/export.
Normal use can change the counts, especially when checkout clears a saved cart.
Do not reload the fresh-install scripts over an existing database to fix a low
count; that would recreate tables or conflict with existing IDs.

## Permissions and file paths

Run commands from the project root. The code has no machine-specific absolute
paths: templates/static files are located through Flask, and SQL tests locate
the scripts relative to the repository.

- The MySQL account needs SELECT, INSERT, UPDATE, and DELETE for normal use.
- Creating/upgrading the schema also needs CREATE, DROP, ALTER, INDEX, and
  REFERENCES permissions on the selected database.
- Integration tests additionally need permission to create/drop their temporary
  databases and create triggers. Use a local development/test account for them.
- The operating-system user running Flask needs read access to the source and
  read/write access to the cover folder. Python files are run through the Python
  interpreter, so they do not require a separate executable permission bit.

By default, Flask uses the absolute location of `instance/book-covers/` inside
this project for uploaded images. On Windows, the account running Flask should
have **Modify** permission on that folder. To select another persistent folder,
set an absolute path before starting Flask, for example:

```powershell
$env:BOOK_COVER_FOLDER = Join-Path (Get-Location).Path "instance\book-covers"
New-Item -ItemType Directory -Force -Path $env:BOOK_COVER_FOLDER
```

On macOS/Linux, the owner needs directory read/write/search permissions:

```bash
mkdir -p instance/book-covers
chmod u+rwx instance instance/book-covers
```

If Flask runs under another OS account, give that account access to the upload
directory. Keep uploaded image files with the database when moving the app.

## Project files

| Path | Contents |
| --- | --- |
| `app/routes/` | Flask routes for accounts, books, carts, checkout, orders, reviews, and staff |
| `app/templates/` | Jinja HTML pages and shared page sections |
| `app/static/` | CSS and JavaScript |
| `app/*.py` | Database connection, validation, uploads, checkout rules, and schema upgrades |
| `tests/` | Unit and MySQL integration tests |
| `docs/` | ER diagram and relational schema/BCNF notes |
| `create_schema.sql`, `initialize_data.sql` | Fresh database schema and sample records |
| `config.py`, `wsgi.py` | Configuration and Flask entry point |

The presentation layer is `app/templates/` and `app/static/`; the application
layer is the Flask routes and Python modules; the data layer is MySQL. A separate
frontend/backend directory split is not needed for this server-rendered app.

Database design: [ER diagram](docs/er_diagram.jpg) and
[relational schema/BCNF notes](docs/relational_schema_bcnf.txt).

Submit this repository or its GitHub link with both named SQL scripts, this
README, application code, tests, and database design files. Git history records
the team's progress; local credentials, virtual environments, caches, and
uploaded customer files are excluded by `.gitignore`.
