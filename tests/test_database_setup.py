#check setup messages row counts and missing database values
from types import SimpleNamespace

from flask import g
from mysql.connector import Error
import pytest

from app import db
from conftest import PASSWORD, token


@pytest.mark.parametrize("errno,expected", [
    (1045, "MYSQL_PASSWORD"),
    (1049, "MYSQL_DATABASE"),
    (2002, "MYSQL_HOST"),
    (2003, "MYSQL_PORT"),
    (1044, "permission"),
    (1142, "permission"),
    (1146, "create_schema.sql"),
])
def test_database_check_explains_connection_errors(app, monkeypatch, errno, expected):
    def failed_connect(**settings):
        raise Error("private server details must not be displayed", errno=errno)
    monkeypatch.setattr(db.mysql.connector, "connect", failed_connect)
    result = app.test_cli_runner().invoke(args=["check-db"])
    assert result.exit_code == 1
    assert expected in result.output
    assert "private server details" not in result.output


def test_database_connection_is_reused_and_closed(app):
    with app.app_context():
        first = db.get_db()
        assert db.get_db() is first
        assert len(app.test_connections) == 1 and not first.closed
    assert first.closed


def test_connection_close_failure_does_not_replace_the_response(app, caplog):
    def failed_close():
        raise Error("connection already lost", errno=2013)
    with app.app_context():
        g.db = SimpleNamespace(close=failed_close)
    assert "Could not close" in caplog.text


def test_connection_check_does_not_seed_or_write_data(app):
    result = app.test_cli_runner().invoke(args=["check-db"])
    assert result.exit_code == 0 and "MySQL connection successful" in result.output
    assert app.test_connections[0].queries == [("SELECT 1", ())]


@pytest.mark.parametrize("row_count,null_rows,success", [(15, 0, True), (14, 0, False), (15, 1, False)])
def test_submission_check_requires_both_rows_and_non_null_fields(app, monkeypatch, row_count, null_rows, success):
    rows = [(table, 15, 0) for table in db.TABLES]
    rows[0] = ("Authors", row_count, null_rows)
    monkeypatch.setattr(db, "table_status", lambda: rows)
    result = app.test_cli_runner().invoke(args=["check-db", "--require-data"])
    assert result.exit_code == (0 if success else 1)
    assert "Rows with NULL" in result.output
    assert ("Data check passed" if success else "No records were changed") in result.output


@pytest.mark.parametrize("path,method,role,data", [
    ("/auth/login", "post", None, {"email": "customer@example.test", "password": PASSWORD}),
    ("/auth/register", "post", None, {"name": "New Reader", "email": "new@example.test",
                                     "password": PASSWORD, "confirm_password": PASSWORD}),
    ("/books/", "get", None, {}),
    ("/books/1", "get", None, {}),
    ("/cart/", "get", "customer", {}),
    ("/checkout/", "get", "customer", {}),
    ("/orders/", "get", "customer", {}),
    ("/orders/1", "get", "customer", {}),
    ("/orders/manage", "get", "admin", {}),
    ("/staff/", "get", "admin", {}),
    ("/staff/books/new", "get", "admin", {}),
    ("/staff/books/1", "get", "admin", {}),
    ("/books/1/reviews/", "post", "customer", {"rating": "5", "review_text": "A good read."}),
    ("/books/1/reviews/delete", "post", "customer", {}),
])
def test_database_outage_has_a_handled_response(app, client, monkeypatch, path, method, role, data):
    if role:
        with client.session_transaction() as session:
            session.update(member_id=1, role=role, name="Test Reader")
    payload = dict(data)
    if method == "post":
        payload["csrf_token"] = token(client, "/" if role else "/auth/login")
    def failed_connect(**settings):
        raise Error("private connection settings", errno=2003)
    monkeypatch.setattr(db.mysql.connector, "connect", failed_connect)
    response = getattr(client, method)(path, data=payload)
    assert response.status_code == 503
    assert "private connection settings" not in response.text
    assert "Traceback" not in response.text


def test_homepage_stays_available_during_database_outage(app, client, monkeypatch):
    def failed_connect(**settings):
        raise Error("database offline", errno=2003)
    monkeypatch.setattr(db.mysql.connector, "connect", failed_connect)
    assert client.get("/").status_code == 200


def test_review_cursor_failure_uses_database_error_page(app, client, monkeypatch):
    with client.session_transaction() as session:
        session.update(member_id=1, role="customer", name="Test Reader")
    csrf = token(client, "/")
    def failed_cursor(**kwargs):
        raise Error("private cursor details", errno=2013)
    from app.routes import reviews
    monkeypatch.setattr(reviews, "get_db", lambda: SimpleNamespace(cursor=failed_cursor))
    response = client.post("/books/1/reviews/delete", data={"csrf_token": csrf})
    assert response.status_code == 503
    assert "Please try again shortly" in response.text
    assert "private cursor details" not in response.text
