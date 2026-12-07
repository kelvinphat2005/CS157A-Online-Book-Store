#check review creation editing deletion and ownership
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
    assert text.count("<p>Lovely and calm.</p>") == 1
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


def edit_review(client, book_id, **fields):
    data = {"rating": "2", "review_text": "Changed my mind.", "csrf_token": token(client, f"/books/{book_id}")}
    data.update(fields)
    return client.post(f"/books/{book_id}/reviews/edit", data=data)


def test_own_review_shows_a_filled_in_edit_form(client):
    sign_in(client)
    text = client.get("/books/1").text
    assert "Save changes" in text
    assert 'value="5" required checked' in text
    assert ">Lovely and calm.</textarea>" in text


def test_member_can_edit_their_own_review(client, database):
    sign_in(client)
    response = edit_review(client, 1, rating="1", review_text="  Not for me after all.  ")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/books/1#reviews-heading")
    assert review_rows(database, 1) == [(1, 1, "Not for me after all."), (2, 4, "A pleasant read.")]

    text = client.get("/books/1").text
    assert "Your review was updated" in text
    assert "Not for me after all." in text and "2.5" in text


def test_bad_edit_is_refused_and_review_is_unchanged(client, database):
    sign_in(client)
    for fields in ({"rating": "0"}, {"rating": "abc"}, {"review_text": "   "}, {"review_text": "x" * 2001}):
        edit_review(client, 1, **fields)
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 4, "A pleasant read.")]


def test_edit_without_a_review_creates_nothing(client, database):
    sign_in(client)
    edit_review(client, 4)
    assert review_rows(database, 4) == []
    assert "reviewed this book yet" in client.get("/books/4").text


def test_edit_changes_only_the_signed_in_members_review(client, database):
    sign_in(client, email="admin@example.test")
    edit_review(client, 1, rating="3", review_text="Staff edit.")
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 3, "Staff edit.")]


def test_edit_requires_sign_in_csrf_and_an_active_book(client, database):
    response = client.post("/books/1/reviews/edit", data={"rating": "1", "review_text": "Hi"})
    assert "/auth/login?next=/books/1" in response.headers["Location"]

    sign_in(client)
    assert client.post("/books/1/reviews/edit", data={"rating": "1", "review_text": "Hi"}).status_code == 400
    assert edit_review(client, 3).status_code == 404
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 4, "A pleasant read.")]


def remove_review(client, book_id, review_id):
    return client.post(f"/books/{book_id}/reviews/{review_id}/remove",
                       data={"csrf_token": token(client, f"/books/{book_id}")})


def test_manager_sees_remove_buttons_and_customer_does_not(client):
    sign_in(client)
    assert ">Remove</button>" not in client.get("/books/2").text
    client.post("/auth/logout", data={"csrf_token": token(client, "/")})

    sign_in(client, email="admin@example.test")
    assert "/books/2/reviews/3/remove" in client.get("/books/2").text


def test_manager_can_remove_any_review(client, database):
    sign_in(client, email="admin@example.test")
    response = remove_review(client, 1, 1)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/books/1#reviews-heading")
    assert review_rows(database, 1) == [(2, 4, "A pleasant read.")]
    assert "Review removed." in client.get("/books/1").text


def test_customer_cannot_remove_reviews(client, database):
    sign_in(client)
    assert remove_review(client, 1, 2).status_code == 403
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 4, "A pleasant read.")]


def test_remove_needs_sign_in_csrf_and_the_right_book(client, database):
    response = client.post("/books/1/reviews/1/remove")
    assert "/auth/login?next=/books/1" in response.headers["Location"]

    sign_in(client, email="admin@example.test")
    assert client.post("/books/1/reviews/1/remove").status_code == 400
    remove_review(client, 1, 3)  #review 3 belongs to book 2
    assert review_rows(database, 2) == [(1, 2, "Too <b>salty</b> for me.")]
    assert review_rows(database, 1) == [(1, 5, "Lovely and calm."), (2, 4, "A pleasant read.")]
