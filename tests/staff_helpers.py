#build manager test forms with current csrf and revision tokens
import re


def hidden(response, name):
    found = re.search(r'name="' + re.escape(name) + r'" value="([^"]*)"', response.text)
    assert found, response.text
    return found.group(1)


def new_book_form(client, **changes):
    response = client.get("/staff/books/new")
    assert response.status_code == 200
    data = dict(title="The Lantern Library", author_id="1", new_author="",
                publisher="Evening Press", summary="A story about finding your way home.",
                stock="8", price="19.95", is_active="1", csrf_token=hidden(response, "csrf_token"))
    data.update(changes)
    return data


#include the current signed revision so stale-form tests remain realistic
def edit_book_form(client, book_id=1, **changes):
    response = client.get(f"/staff/books/{book_id}/edit")
    assert response.status_code == 200
    data = dict(title="Garden Paths", author_id="1", new_author="", publisher="Leaf Press",
                summary="A walk through gardens.", stock="20", price="12.50", is_active="1",
                csrf_token=hidden(response, "csrf_token"), book_token=hidden(response, "book_token"))
    data.update(changes)
    return data


def quick_form(client, book_id=1, **changes):
    data = edit_book_form(client, book_id)
    data = {key: data[key] for key in ("csrf_token", "book_token", "stock", "price")}
    data.update(changes)
    return data


def active_form(client, book_id=1, active="0"):
    data = edit_book_form(client, book_id)
    return dict(csrf_token=data["csrf_token"], book_token=data["book_token"], is_active=active)
