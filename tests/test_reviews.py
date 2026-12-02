"""Writing and deleting reviews from the book detail page.

Test data (conftest.py): the customer (member 1) has reviewed books 1 and 2,
the admin (member 2) has reviewed book 1, and book 4 has no reviews.
Book 3 is inactive.
"""
import sqlite3

from conftest import sign_in, token


def review_rows(database, book_id):
    with sqlite3.connect(database) as connection:
        return connection.execute(
            "SELECT member_id, rating, review_text FROM Reviews WHERE book_id = ? ORDER BY member_id",
            (book_id,),
        ).fetchall()


def post_review(client, book_id, **fields):
    data = {"rating": "4", "review_text": "Worth a read.", "csrf_token": token(client, f"/books/{book_id}")}
    data.update(fields)
    return client.post(f"/books/{book_id}/reviews/", data=data)


def test_signed_out_page_links_to_sign_in_and_back(client):
    text = client.get("/books/4").text
    assert "to write a review" in text
    assert "/auth/login?next=/books/4" in text
    assert "Post review" not in text


def test_signed_out_post_redirects_to_login_and_saves_nothing(client, database):
    response = client.post("/books/4/reviews/", data={"rating": "5", "review_text": "Hi"})
    assert response.status_code == 302
    assert "/auth/login?next=/books/4" in response.headers["Location"]
    assert review_rows(database, 4) == []


def test_member_can_post_a_review(client, database):
    sign_in(client)
    assert "Post review" in client.get("/books/4").text

    response = post_review(client, 4, review_text="  Short and sweet.  ")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/books/4#reviews-heading")
    assert review_rows(database, 4) == [(1, 4, "Short and sweet.")]

    text = client.get("/books/4").text
    assert "Your review is posted" in text
    assert "Your review" in text and "Short and sweet." in text
    assert "Post review" not in text


def test_own_review_is_shown_once_at_the_top(client):
    sign_in(client)
    text = client.get("/books/1").text
    assert text.count("Lovely and calm.") == 1
    assert text.index("Your review") < text.index("A pleasant read.")


def test_second_review_of_the_same_book_is_refused(client, database):
    sign_in(client)
    post_review(client, 1)
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 4, "A pleasant read.")]
    assert "already reviewed this book" in client.get("/books/1").text


def test_bad_rating_or_text_is_refused(client, database):
    sign_in(client)
    for fields in ({"rating": "0"}, {"rating": "6"}, {"rating": "abc"}, {"rating": ""},
                   {"review_text": "   "}, {"review_text": "x" * 2001}):
        post_review(client, 4, **fields)
    assert review_rows(database, 4) == []


def test_inactive_or_missing_book_returns_404(client, database):
    sign_in(client)
    assert post_review(client, 3).status_code == 404
    assert review_rows(database, 3) == []
    assert client.post("/books/999/reviews/", data={
        "rating": "4", "review_text": "Hi", "csrf_token": token(client, "/books/1"),
    }).status_code == 404


def test_missing_csrf_token_is_rejected(client, database):
    sign_in(client)
    response = client.post("/books/4/reviews/", data={"rating": "4", "review_text": "Hi"})
    assert response.status_code == 400
    assert review_rows(database, 4) == []


def test_member_deletes_only_their_own_review(client, database):
    sign_in(client)
    response = client.post("/books/1/reviews/delete", data={"csrf_token": token(client, "/books/1")})
    assert response.status_code == 302
    assert review_rows(database, 1) == [(2, 4, "A pleasant read.")]
    text = client.get("/books/1").text
    assert "Your review was deleted" in text and "Post review" in text
