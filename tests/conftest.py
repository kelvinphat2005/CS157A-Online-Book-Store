#isolated sqlite fixtures for route tests without a live mysql server
import re
import sqlite3
from decimal import Decimal

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app import db as db_module
from tax_helpers import install_tax_lookup

PASSWORD = "Reading123!"
sqlite3.register_adapter(Decimal, str)


class TestCursor:
    __test__ = False

    def __init__(self, connection):
        self.connection = connection
        self.raw = connection.raw.cursor()
        self.closed = False

    #adapt mysql placeholders for sqlite while recording the original query
    def execute(self, statement, params=()):
        self.connection.queries.append((statement, params))
        adapted = re.sub(r"\s+FOR UPDATE\b", "", statement, flags=re.I)
        self.raw.execute(adapted.replace("%s", "?"), params)

    @property
    def rowcount(self):
        return self.raw.rowcount

    @property
    def lastrowid(self):
        return self.raw.lastrowid

    def executemany(self, statement, params):
        self.connection.queries.append((statement, params))
        self.raw.executemany(statement.replace("%s", "?"), params)

    def fetchone(self):
        row = self.raw.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self.raw.fetchall()]

    def close(self):
        self.closed = True
        self.raw.close()


class TestConnection:
    __test__ = False

    def __init__(self, path):
        self.raw = sqlite3.connect(path)
        self.raw.row_factory = sqlite3.Row
        self.cursors = []
        self.queries = []
        self.closed = False

    def cursor(self, dictionary=False, **kwargs):
        assert dictionary, "Application queries should return named columns."
        cursor = TestCursor(self)
        self.cursors.append(cursor)
        return cursor

    @property
    def in_transaction(self):
        return self.raw.in_transaction

    def start_transaction(self, **kwargs):
        self.raw.execute("BEGIN")

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.closed = True
        self.raw.close()


@pytest.fixture(scope="session")
def password_hash():
    return generate_password_hash(PASSWORD)


#create separate test records so route tests never modify the demo database
@pytest.fixture
def database(tmp_path, password_hash):
    path = tmp_path / "members.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE Members(
                member_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer' CHECK(role IN ('customer','admin'))
            )"""
        )
        connection.executemany(
            "INSERT INTO Members(name,email,password_hash,role) VALUES (?,?,?,?)",
            [("Customer Reader", "customer@example.test", password_hash, "customer"),
             ("Staff Reader", "admin@example.test", password_hash, "admin")],
        )
        connection.executescript(
            """
            CREATE TABLE Authors(author_id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE Books(
                book_id INTEGER PRIMARY KEY, title TEXT NOT NULL, author_id INTEGER NOT NULL,
                publisher TEXT, summary TEXT, stock INTEGER NOT NULL DEFAULT 0,
                is_active BOOLEAN NOT NULL DEFAULT TRUE, price NUMERIC NOT NULL,
                cover_filename TEXT NOT NULL DEFAULT '',
                cover_data BLOB NOT NULL DEFAULT X''
            );
            CREATE TABLE Reviews(
                review_id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL, rating INTEGER NOT NULL, review_text TEXT NOT NULL
            );
            CREATE TABLE Orders(
                order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                member_id INTEGER NOT NULL REFERENCES Members(member_id),
                fulfillment_type TEXT NOT NULL CHECK(fulfillment_type IN ('pickup','delivery')),
                fulfillment_address TEXT NOT NULL,
                total_cost NUMERIC NOT NULL CHECK(total_cost >= 0),
                status TEXT NOT NULL DEFAULT 'pending',
                tax_amount NUMERIC NOT NULL DEFAULT 0,
                shipping_cost NUMERIC NOT NULL DEFAULT 0,
                checkout_token TEXT NOT NULL DEFAULT '',
                tax_rate NUMERIC NOT NULL DEFAULT 0,
                tax_jurisdiction TEXT NOT NULL DEFAULT '',
                taxable_delivery BOOLEAN NOT NULL DEFAULT FALSE
            );
            CREATE TABLE OrderLine(
                order_id INTEGER NOT NULL REFERENCES Orders(order_id) ON DELETE CASCADE,
                book_id INTEGER NOT NULL REFERENCES Books(book_id),
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                price NUMERIC NOT NULL CHECK(price >= 0),
                PRIMARY KEY(order_id,book_id)
            );
            CREATE TABLE CartItems(
                member_id INTEGER NOT NULL REFERENCES Members(member_id),
                book_id INTEGER NOT NULL REFERENCES Books(book_id),
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                PRIMARY KEY(member_id,book_id)
            );
            INSERT INTO Authors VALUES (1, 'Ada Writer'), (2, 'Ben Author');
            INSERT INTO Books(book_id,title,author_id,publisher,summary,stock,is_active,price) VALUES
                (1, 'Garden Paths', 1, 'Leaf Press', 'A walk through gardens.', 20, TRUE, 12.50),
                (2, 'Ocean Notes', 2, 'Tide House', 'Stories from the sea.', 3, TRUE, 30.00),
                (3, 'Hidden Draft', 1, 'Leaf Press', 'Not for sale yet.', 9, FALSE, 5.00),
                (4, '100% Fiction_Club', 2, NULL, NULL, 0, TRUE, 8.99);
            INSERT INTO Reviews VALUES
                (1, 1, 1, 5, 'Lovely and calm.'),
                (2, 1, 2, 4, 'A pleasant read.'),
                (3, 2, 1, 2, 'Too <b>salty</b> for me.');
            """
        )
    return path


#replace the mysql connector and tax service with isolated test fixtures
@pytest.fixture
def app(database, monkeypatch, tmp_path):
    connections = []

    def connect(**settings):
        assert settings["database"] == "bookstore_test"
        assert settings["port"] == 3306
        connection = TestConnection(database)
        connections.append(connection)
        return connection

    monkeypatch.setattr(db_module.mysql.connector, "connect", connect)
    application = create_app({
        "TESTING": True, "SECRET_KEY": "only-used-by-tests",
        "MYSQL_DATABASE": "bookstore_test", "MYSQL_PORT": 3306,
        "BOOK_COVER_FOLDER": str(tmp_path / "covers"),
    })
    application.test_connections = connections
    application.test_database = database
    install_tax_lookup(application)
    return application


@pytest.fixture
def client(app):
    return app.test_client()


#read a real form token rather than bypassing csrf protection in tests
def token(client, path="/auth/login"):
    response = client.get(path)
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, response.text
    return match.group(1)


def sign_in(client, email="customer@example.test", **extra):
    data = {"email": email, "password": PASSWORD, "csrf_token": token(client)}
    data.update(extra)
    return client.post("/auth/login", data=data)


def register(client, **extra):
    data = {
        "name": "New Reader", "email": "new@example.test",
        "password": PASSWORD, "confirm_password": PASSWORD,
        "csrf_token": token(client, "/auth/register"),
    }
    data.update(extra)
    return client.post("/auth/register", data=data)
