#check mysql cover migration export and restore with temporary databases
from io import BytesIO
from pathlib import Path
import os

import mysql.connector
import pytest

from app import create_app, book_covers, seed_export
from app.db import TABLES
from conftest import sign_in
from staff_helpers import edit_book_form
from test_book_covers import picture
from test_staff_mysql import records, staff_mysql_app, logged_in
from test_submission_mysql import load_submission_scripts

pytestmark = pytest.mark.skipif(os.environ.get("BOOKSTORE_TEST_MYSQL") != "1",
                                reason="Set BOOKSTORE_TEST_MYSQL=1 to use a real MySQL server.")


def upload(admin, book_id=1, color="navy", **changes):
    data = edit_book_form(admin, book_id=book_id, **changes)
    data["cover"] = (BytesIO(picture(color=color)), "book.png")
    return admin.post(f"/staff/books/{book_id}/edit", data=data, content_type="multipart/form-data")


def snapshot(app):
    return {table: records(app, f"SELECT * FROM `{table}` ORDER BY " +
                           ("order_id,book_id" if table == "OrderLine" else
                            "member_id,book_id" if table == "CartItems" else seed_export.COLUMNS[table][0]))
            for table in TABLES}


def restore(app, export_path, special_sql_mode=False):
    connection = mysql.connector.connect(**app.staff_mysql_settings)
    cursor = connection.cursor()
    try:
        if special_sql_mode:
            cursor.execute("SET SESSION sql_mode='NO_BACKSLASH_ESCAPES,ANSI_QUOTES,STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION'")
        cursor.execute("SELECT @@SESSION.sql_mode")
        before_mode = cursor.fetchone()[0]
        for source in ((Path(__file__).resolve().parents[1] / "create_schema.sql").read_text(), export_path.read_text()):
            cursor.execute(source)
            if cursor.with_rows:
                cursor.fetchall()
            while cursor.nextset():
                if cursor.with_rows:
                    cursor.fetchall()
        cursor.execute("SELECT @@SESSION.sql_mode")
        assert cursor.fetchone()[0] == before_mode
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def test_mysql_blob_defaults_are_non_null_and_keep_seven_tables(staff_mysql_app):
    app = staff_mysql_app
    assert records(app, "SELECT cover_data FROM Books") == [{"cover_data": b""}]
    tables = records(app, "SHOW TABLES")
    assert len(tables) == 7


def test_mysql_cover_is_saved_in_database_without_creating_image_files(staff_mysql_app):
    app = staff_mysql_app
    assert upload(logged_in(app)).status_code == 302
    book = records(app, "SELECT cover_filename,cover_data FROM Books WHERE book_id=1")[0]
    assert bytes(book["cover_data"]).startswith(b"\xff\xd8")
    assert not Path(app.config["BOOK_COVER_FOLDER"]).exists()
    assert app.test_client().get("/book-covers/" + book["cover_filename"]).data == bytes(book["cover_data"])


def test_mysql_failed_replacement_keeps_original_image_bytes(staff_mysql_app):
    app = staff_mysql_app
    admin = logged_in(app)
    assert upload(admin).status_code == 302
    before = records(app, "SELECT * FROM Books WHERE book_id=1")
    records(app, "CREATE TRIGGER reject_new_cover BEFORE UPDATE ON Books FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced cover update failure'", write=True)
    assert upload(admin, color="red").status_code == 503
    assert records(app, "SELECT * FROM Books WHERE book_id=1") == before


def test_mysql_upgrade_imports_legacy_files_once_and_keeps_original_files(staff_mysql_app):
    app = staff_mysql_app
    records(app, "ALTER TABLE Books DROP COLUMN cover_data", write=True)
    name, data = "a" * 32 + ".jpg", picture("JPEG")
    folder = Path(app.config["BOOK_COVER_FOLDER"])
    folder.mkdir()
    (folder / name).write_bytes(data)
    records(app, "UPDATE Books SET cover_filename=%s WHERE book_id=1", (name,), write=True)
    before = records(app, "SELECT book_id,title,price,stock,cover_filename FROM Books")
    runner = app.test_cli_runner()
    result = runner.invoke(args=["upgrade-store"])
    assert result.exit_code == 0 and "Imported 1" in result.output
    assert bytes(records(app, "SELECT cover_data FROM Books")[0]["cover_data"]) == data
    assert records(app, "SELECT book_id,title,price,stock,cover_filename FROM Books") == before
    assert (folder / name).read_bytes() == data
    (folder / name).unlink()
    again = runner.invoke(args=["upgrade-store"])
    assert again.exit_code == 0 and "Imported 0" in again.output
    assert app.test_client().get("/book-covers/" + name).data == data


def test_mysql_missing_legacy_file_is_reported_without_deleting_the_reference(staff_mysql_app):
    app = staff_mysql_app
    records(app, "ALTER TABLE Books DROP COLUMN cover_data", write=True)
    name = "b" * 32 + ".jpg"
    records(app, "UPDATE Books SET cover_filename=%s WHERE book_id=1", (name,), write=True)
    result = app.test_cli_runner().invoke(args=["upgrade-store"])
    assert result.exit_code == 0 and "unavailable for book IDs: 1" in result.output
    assert records(app, "SELECT cover_filename,cover_data FROM Books") == [{"cover_filename": name, "cover_data": b""}]
    assert "Cover coming soon" in app.test_client().get("/books/1").text


def test_mysql_corrupt_legacy_file_rolls_back_all_image_imports(staff_mysql_app):
    app = staff_mysql_app
    records(app, "INSERT INTO Books(book_id,title,author_id,publisher,summary,price) VALUES (2,'Another Book',1,'Leaf Press','Another description.',9.99)", write=True)
    records(app, "ALTER TABLE Books DROP COLUMN cover_data", write=True)
    folder = Path(app.config["BOOK_COVER_FOLDER"])
    folder.mkdir()
    for book_id, name, content in ((1, "c" * 32 + ".jpg", picture("JPEG")),
                                   (2, "d" * 32 + ".jpg", b"not a JPEG")):
        (folder / name).write_bytes(content)
        records(app, "UPDATE Books SET cover_filename=%s WHERE book_id=%s", (name, book_id), write=True)
    result = app.test_cli_runner().invoke(args=["upgrade-store"])
    assert result.exit_code == 1 and "valid JPEG" in result.output
    assert all(row["cover_data"] == b"" for row in records(app, "SELECT cover_data FROM Books"))
    assert len(list(folder.glob("*.jpg"))) == 2


@pytest.mark.parametrize("special_mode", [False, True])
def test_mysql_export_restores_accounts_unicode_and_images_without_an_image_folder(staff_mysql_app, password_hash, tmp_path, special_mode):
    app = staff_mysql_app
    load_submission_scripts(app)
    records(app, "UPDATE Members SET email='manager@test.bbb',password_hash=%s WHERE member_id=1", (password_hash,), write=True)
    records(app, "UPDATE Members SET email='customer@example.test',password_hash=%s WHERE member_id=4", (password_hash,), write=True)
    admin = app.test_client()
    assert sign_in(admin, email="manager@test.bbb").status_code == 302
    assert upload(admin, title="Café 'quotes' and 📚", summary="Backslash \\ and SQL; DROP TABLE Members;\nA second line.", color="red").status_code == 302
    assert upload(admin, book_id=2, color="blue").status_code == 302
    before = snapshot(app)
    exported = tmp_path / "initialize_data.sql"
    result = app.test_cli_runner().invoke(args=["export-data", "--output", str(exported)])
    assert result.exit_code == 0, result.output
    assert "X'ffd8" in exported.read_text() and "INSERT INTO `Books`" in exported.read_text()
    assert snapshot(app) == before
    restore(app, exported, special_sql_mode=special_mode)
    assert snapshot(app) == before
    settings = app.staff_mysql_settings
    fresh = create_app(dict(TESTING=True, SECRET_KEY="another-persons-secret", MYSQL_HOST=settings["host"],
                            MYSQL_PORT=settings["port"], MYSQL_USER=settings["user"], MYSQL_PASSWORD=settings["password"],
                            MYSQL_DATABASE=settings["database"], BOOK_COVER_FOLDER=str(tmp_path / "does-not-exist")))
    manager, customer = fresh.test_client(), fresh.test_client()
    assert sign_in(manager, email="manager@test.bbb").status_code == 302
    assert manager.get("/staff/").status_code == 200
    assert sign_in(customer, email="customer@example.test").status_code == 302
    for book in before["Books"][:2]:
        image_response = customer.get("/book-covers/" + book["cover_filename"])
        assert image_response.status_code == 200 and image_response.data == bytes(book["cover_data"])
        assert book["cover_filename"] in customer.get(f"/books/{book['book_id']}").text
    assert not Path(fresh.config["BOOK_COVER_FOLDER"]).exists()
    assert fresh.test_cli_runner().invoke(args=["check-db", "--require-data"]).exit_code == 0


def test_mysql_export_refuses_underfilled_data_without_overwriting_the_output(staff_mysql_app, tmp_path):
    output = tmp_path / "initialize_data.sql"
    output.write_text("keep this original seed")
    result = staff_mysql_app.test_cli_runner().invoke(args=["export-data", "--output", str(output)])
    assert result.exit_code == 1 and "at least 15" in result.output
    assert output.read_text() == "keep this original seed"


@pytest.mark.parametrize("problem", ["missing_bytes", "invalid_image", "null_field"])
def test_mysql_export_refuses_invalid_data_without_repairing_it(staff_mysql_app, tmp_path, problem):
    app = staff_mysql_app
    if problem == "null_field":
        records(app, "UPDATE Books SET publisher=NULL WHERE book_id=1", write=True)
    else:
        records(app, "UPDATE Books SET cover_filename=%s,cover_data=%s WHERE book_id=1",
                ("e" * 32 + ".jpg", b"" if problem == "missing_bytes" else b"not an image"), write=True)
    before = snapshot(app)
    output = tmp_path / "initialize_data.sql"
    output.write_text("keep existing file")
    result = app.test_cli_runner().invoke(args=["export-data", "--minimum-rows", "0", "--output", str(output)])
    assert result.exit_code == 1
    assert output.read_text() == "keep existing file" and snapshot(app) == before


def test_mysql_working_data_export_can_allow_less_than_fifteen_rows(staff_mysql_app, tmp_path):
    app = staff_mysql_app
    before = snapshot(app)
    output = tmp_path / "working_data.sql"
    result = app.test_cli_runner().invoke(args=["export-data", "--minimum-rows", "0", "--output", str(output)])
    assert result.exit_code == 0, result.output
    restore(app, output)
    assert snapshot(app) == before


def test_mysql_failed_file_replace_preserves_the_previous_seed(staff_mysql_app, tmp_path, monkeypatch):
    app = staff_mysql_app
    output = tmp_path / "initialize_data.sql"
    output.write_text("keep previous seed")
    def fail_replace(source, destination):
        raise PermissionError("blocked output file")
    monkeypatch.setattr(seed_export.os, "replace", fail_replace)
    result = app.test_cli_runner().invoke(args=["export-data", "--minimum-rows", "0", "--output", str(output)])
    assert result.exit_code == 1 and "could not be written" in result.output
    assert output.read_text() == "keep previous seed" and not list(tmp_path.glob(".bookstore-seed-*.tmp"))
