#check image validation storage and cover responses
from io import BytesIO
from pathlib import Path
import sqlite3

import mysql.connector
import re

from mysql.connector import Error
from PIL import Image
import pytest

from app import book_covers
from commerce_helpers import execute, scalar
from conftest import TestConnection, TestCursor, sign_in, token
from staff_helpers import active_form, edit_book_form, new_book_form, quick_form


def picture(format="PNG", size=(60, 90), color="navy", **save_options):
    output = BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(output, format=format, **save_options)
    return output.getvalue()


class StoredCover(BytesIO):
    def __init__(self, name, data):
        super().__init__(bytes(data))
        self.name = name

    def read_bytes(self):
        return self.getvalue()


def stored_covers(app):
    if hasattr(app, "staff_mysql_settings"):
        connection = mysql.connector.connect(**app.staff_mysql_settings)
    else:
        connection = sqlite3.connect(app.test_database)
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT cover_filename, cover_data FROM Books WHERE LENGTH(cover_data) > 0 ORDER BY book_id")
        return [StoredCover(name, data) for name, data in cursor.fetchall()]
    finally:
        cursor.close()
        connection.close()


@pytest.fixture
def admin(client):
    sign_in(client, email="admin@example.test")
    return client


def upload_new(admin, data=None, content=None, filename="cover.png"):
    values = data or new_book_form(admin)
    values["cover"] = (BytesIO(picture() if content is None else content), filename)
    return admin.post("/staff/books/new", data=values, content_type="multipart/form-data")


def upload_edit(admin, content=None, filename="cover.png", **changes):
    values = edit_book_form(admin, **changes)
    values["cover"] = (BytesIO(picture() if content is None else content), filename)
    return admin.post("/staff/books/1/edit", data=values, content_type="multipart/form-data")


@pytest.mark.parametrize("format,extension", [("JPEG", "jpg"), ("JPEG", "JPEG"), ("PNG", "png"), ("WEBP", "webp")])
def test_manager_uploads_supported_cover_formats_and_customers_see_them(admin, app, database, format, extension):
    assert upload_new(admin, content=picture(format), filename="book." + extension).status_code == 302
    name = scalar(database, "SELECT cover_filename FROM Books WHERE title='The Lantern Library'")
    book_id = scalar(database, "SELECT book_id FROM Books WHERE title='The Lantern Library'")
    assert re.fullmatch(r"[a-f0-9]{32}\.jpg", name)
    assert len(stored_covers(app)) == 1
    assert not Path(app.config["BOOK_COVER_FOLDER"]).exists()
    with Image.open(stored_covers(app)[0]) as image:
        assert image.format == "JPEG" and image.mode == "RGB"
    public = app.test_client()
    for path in ("/books/", f"/books/{book_id}"):
        response = public.get(path)
        assert response.status_code == 200 and f'/book-covers/{name}' in response.text
        assert 'alt="Cover of The Lantern Library"' in response.text
    image_response = public.get("/book-covers/" + name)
    assert image_response.status_code == 200 and image_response.mimetype == "image/jpeg"
    assert image_response.headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in image_response.headers["Cache-Control"]


def test_manager_can_preview_an_inactive_product_and_its_cover(admin, database):
    assert upload_edit(admin, is_active="0").status_code == 302
    preview = admin.get("/staff/books/1")
    assert preview.status_code == 200 and "Inactive" in preview.text
    assert "Edit book &amp; cover" in preview.text and "/book-covers/" in preview.text
    assert admin.get("/books/1").status_code == 404


@pytest.mark.parametrize("signed_in", [False, True])
def test_product_preview_requires_a_manager(client, signed_in):
    if signed_in:
        sign_in(client)
    assert client.get("/staff/books/1").status_code == (403 if signed_in else 302)


def test_preview_unknown_book_returns_404(admin):
    assert admin.get("/staff/books/999").status_code == 404


@pytest.mark.parametrize("role", ["guest", "customer"])
@pytest.mark.parametrize("path", ["/staff/books/new", "/staff/books/1/edit"])
def test_non_managers_cannot_upload_covers(client, app, database, role, path):
    if role == "customer":
        sign_in(client)
    response = client.post(path, data={"cover": (BytesIO(picture()), "cover.png")}, content_type="multipart/form-data")
    assert response.status_code == (403 if role == "customer" else 302)
    assert stored_covers(app) == []
    assert scalar(database, "SELECT COUNT(*) FROM Books") == 4


def test_cover_upload_requires_csrf(admin, app, database):
    data = new_book_form(admin)
    del data["csrf_token"]
    assert upload_new(admin, data).status_code == 400
    assert stored_covers(app) == [] and scalar(database, "SELECT COUNT(*) FROM Books") == 4


@pytest.mark.parametrize("filename,content", [
    ("book.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>bad()</script></svg>'),
    ("book.html", b"<html>not an image</html>"),
    ("book.png", b"<script>not a PNG</script>"),
    ("book.jpg", b"MZ-not-an-image"),
    ("book.jpeg", b""),
    ("book.gif", b"GIF89a"),
    ("book.txt", b"text"),
    ("book", b"text"),
])
def test_invalid_or_disallowed_files_do_not_change_stored_data(admin, app, database, filename, content):
    data = new_book_form(admin, author_id="new", new_author="Must not be inserted")
    response = upload_new(admin, data, content, filename)
    assert response.status_code == 400 and 'id="cover-error"' in response.text
    assert stored_covers(app) == []
    assert scalar(database, "SELECT COUNT(*) FROM Books") == 4
    assert scalar(database, "SELECT COUNT(*) FROM Authors") == 2


def test_valid_image_is_inspected_by_content_instead_of_trusting_its_mime_header(admin, app):
    data = new_book_form(admin)
    data["cover"] = (BytesIO(picture()), "cover.png", "text/plain")
    assert admin.post("/staff/books/new", data=data, content_type="multipart/form-data").status_code == 302
    assert len(stored_covers(app)) == 1


def test_a_truncated_image_is_rejected(admin, app):
    response = upload_new(admin, content=picture("JPEG")[:100], filename="truncated.jpg")
    assert response.status_code == 400 and stored_covers(app) == []


def test_cover_size_limit_does_not_write_a_file(admin, app, database):
    response = upload_new(admin, content=b"x" * (book_covers.MAX_BYTES + 1))
    assert response.status_code == 400 and "5 MB" in response.text
    assert stored_covers(app) == [] and scalar(database, "SELECT COUNT(*) FROM Books") == 4


def test_total_request_limit_shows_a_useful_error(admin, app):
    response = upload_new(admin, content=b"x" * (app.config["MAX_CONTENT_LENGTH"] + 1))
    assert response.status_code == 413 and "upload is too large" in response.text
    assert stored_covers(app) == []


def test_high_pixel_count_image_is_rejected_before_saving(admin, app):
    response = upload_new(admin, content=picture(size=(4001, 3000)))
    assert response.status_code == 400 and "12 million pixels" in response.text
    assert stored_covers(app) == []


def test_pillow_decompression_bomb_exception_is_handled(admin, app, monkeypatch):
    data = picture()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    response = upload_new(admin, content=data)
    assert response.status_code == 400 and stored_covers(app) == []


def test_animated_webp_is_rejected(admin, app):
    output = BytesIO()
    with Image.new("RGB", (30, 40), "red") as first, Image.new("RGB", (30, 40), "blue") as second:
        first.save(output, format="WEBP", save_all=True, append_images=[second], duration=100, loop=0)
    response = upload_new(admin, content=output.getvalue(), filename="animated.webp")
    assert response.status_code == 400 and "still image" in response.text and stored_covers(app) == []


def test_large_cover_is_resized_with_its_aspect_ratio_preserved(admin, app):
    assert upload_new(admin, content=picture(size=(1600, 2400))).status_code == 302
    with Image.open(stored_covers(app)[0]) as image:
        assert image.size == (1200, 1800)


def test_exif_orientation_is_applied_and_metadata_is_removed(admin, app):
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "Private test metadata"
    assert upload_new(admin, content=picture("JPEG", size=(30, 60), exif=exif), filename="phone.jpg").status_code == 302
    with Image.open(stored_covers(app)[0]) as image:
        assert image.size == (60, 30) and not image.getexif()
    assert b"Private test metadata" not in stored_covers(app)[0].read_bytes()


def test_transparent_png_is_flattened_on_white(admin, app):
    output = BytesIO()
    with Image.new("RGBA", (20, 30), (0, 0, 0, 0)) as image:
        image.save(output, format="PNG")
    assert upload_new(admin, content=output.getvalue()).status_code == 302
    with Image.open(stored_covers(app)[0]) as image:
        assert image.mode == "RGB" and min(image.getpixel((10, 15))) >= 250


def test_client_filename_cannot_choose_a_storage_path(admin, app, database):
    assert upload_new(admin, filename="../../outside-cover.png").status_code == 302
    name = scalar(database, "SELECT cover_filename FROM Books WHERE title='The Lantern Library'")
    assert re.fullmatch(r"[0-9a-f]{32}\.jpg", name) and name != "outside-cover.png"
    assert len(stored_covers(app)) == 1


@pytest.mark.parametrize("name", ["config.py", "cover.svg", "a" * 32 + ".png", "../config.py", "a" * 32 + ".jpg"])
def test_cover_endpoint_cannot_serve_other_files_or_missing_covers(client, name):
    assert client.get("/book-covers/" + name).status_code == 404


def test_manager_replaces_the_cover_and_the_old_identifier_stops_working(admin, app, database):
    assert upload_edit(admin).status_code == 302
    first = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    assert upload_edit(admin, content=picture(color="green")).status_code == 302
    second = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    assert first != second and [p.name for p in stored_covers(app)] == [second]
    assert admin.get("/book-covers/" + first).status_code == 404
    assert f"/book-covers/{second}" in admin.get("/staff/books/1").text


def test_bad_replacement_leaves_the_current_cover_unchanged(admin, app, database):
    upload_edit(admin)
    original = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    assert upload_edit(admin, content=b"not a picture").status_code == 400
    assert scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1") == original
    assert [p.name for p in stored_covers(app)] == [original]


def test_normal_edit_and_quick_update_preserve_the_cover(admin, app, database):
    upload_edit(admin)
    original = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    assert admin.post("/staff/books/1/edit", data=edit_book_form(admin, publisher="New Press")).status_code == 302
    assert admin.post("/staff/books/1/update", data=quick_form(admin, stock="8")).status_code == 302
    assert scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1") == original
    assert len(stored_covers(app)) == 1


def test_manager_can_remove_a_cover_and_restore_the_placeholder(admin, app, database):
    upload_edit(admin)
    data = edit_book_form(admin, remove_cover="1")
    assert admin.post("/staff/books/1/edit", data=data).status_code == 302
    assert scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1") == ""
    assert stored_covers(app) == [] and "Cover coming soon" in admin.get("/books/1").text


@pytest.mark.parametrize("remove", ["1", "true"])
def test_conflicting_or_invalid_remove_cover_request_does_not_write(admin, app, remove):
    data = edit_book_form(admin, remove_cover=remove)
    data["cover"] = (BytesIO(picture()), "cover.png")
    assert admin.post("/staff/books/1/edit", data=data, content_type="multipart/form-data").status_code == 400
    assert stored_covers(app) == []


def test_posted_cover_filename_is_ignored(admin, database):
    data = new_book_form(admin, cover_filename="../../config.py")
    assert admin.post("/staff/books/new", data=data).status_code == 302
    assert scalar(database, "SELECT cover_filename FROM Books WHERE title='The Lantern Library'") == ""


def test_stale_cover_upload_cannot_overwrite_an_inventory_change(admin, app, database):
    data = edit_book_form(admin)
    execute(database, "UPDATE Books SET stock=19 WHERE book_id=1")
    data["cover"] = (BytesIO(picture()), "cover.png")
    assert admin.post("/staff/books/1/edit", data=data, content_type="multipart/form-data").status_code == 409
    assert stored_covers(app) == [] and scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 19


def test_changing_a_cover_invalidates_an_old_stock_form(admin, database):
    old_form = quick_form(admin, stock="99")
    assert upload_edit(admin).status_code == 302
    assert admin.post("/staff/books/1/update", data=old_form).status_code == 409
    assert scalar(database, "SELECT stock FROM Books WHERE book_id=1") == 20


@pytest.mark.parametrize("mode", ["insert", "update"])
def test_database_failure_rolls_back_the_new_image_bytes(admin, app, database, monkeypatch, mode):
    if mode == "update":
        upload_edit(admin)
    before = [p.name for p in stored_covers(app)]
    values = new_book_form(admin, author_id="new", new_author="Roll back") if mode == "insert" else edit_book_form(admin, author_id="new", new_author="Roll back")
    original = TestCursor.execute
    def fail(cursor, sql, params=()):
        if sql.lstrip().startswith("INSERT INTO Books" if mode == "insert" else "UPDATE Books"):
            raise Error("simulated book failure")
        return original(cursor, sql, params)
    monkeypatch.setattr(TestCursor, "execute", fail)
    values["cover"] = (BytesIO(picture()), "cover.png")
    path = "/staff/books/new" if mode == "insert" else "/staff/books/1/edit"
    assert admin.post(path, data=values, content_type="multipart/form-data").status_code == 503
    assert [p.name for p in stored_covers(app)] == before
    assert scalar(database, "SELECT COUNT(*) FROM Authors WHERE name='Roll back'") == 0


def test_a_commit_failure_rolls_back_the_cover_and_book(admin, app, database, monkeypatch):
    data = new_book_form(admin)
    def fail_commit(connection):
        raise Error("simulated commit failure")
    monkeypatch.setattr(TestConnection, "commit", fail_commit)
    assert upload_new(admin, data).status_code == 503
    assert stored_covers(app) == [] and scalar(database, "SELECT COUNT(*) FROM Books") == 4


def test_upload_does_not_need_a_writable_cover_directory(admin, app, database, tmp_path):
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("keep this file")
    app.config["BOOK_COVER_FOLDER"] = str(blocked)
    response = upload_new(admin, new_book_form(admin, author_id="new", new_author="New Cover Author"))
    assert response.status_code == 302
    assert blocked.read_text() == "keep this file"
    assert scalar(database, "SELECT COUNT(*) FROM Books") == 5
    assert scalar(database, "SELECT COUNT(*) FROM Authors") == 3
    assert len(stored_covers(app)) == 1


def test_cover_response_supports_conditional_cache_requests(admin, app, database):
    assert upload_edit(admin).status_code == 302
    filename = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    response = admin.get("/book-covers/" + filename)
    etag = response.headers["ETag"]
    cached = admin.get("/book-covers/" + filename, headers={"If-None-Match": etag})
    assert cached.status_code == 304 and cached.data == b""


def test_missing_cover_bytes_use_placeholder_instead_of_a_broken_image(admin, database):
    name = "b" * 32 + ".jpg"
    execute(database, "UPDATE Books SET cover_filename=? WHERE book_id=1", (name,))
    response = admin.get("/books/1")
    assert response.status_code == 200 and "Cover coming soon" in response.text
    assert "/book-covers/" + name not in response.text


def test_deactivation_and_reactivation_preserve_the_cover_bytes(admin, app, database):
    upload_edit(admin)
    name = scalar(database, "SELECT cover_filename FROM Books WHERE book_id=1")
    assert admin.post("/staff/books/1/status", data=active_form(admin)).status_code == 302
    assert len(stored_covers(app)) == 1 and name in admin.get("/staff/books/1").text
    assert admin.post("/staff/books/1/status", data=active_form(admin, active="1")).status_code == 302
    assert name in admin.get("/books/1").text
