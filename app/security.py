#session tokens used to protect submitted forms
from secrets import compare_digest, token_urlsafe

from flask import abort, request, session


def csrf_token():
    """Return this session's form token."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = token_urlsafe(32)
    return session["_csrf_token"]


#compare the posted token with this session's token before accepting a form
def validate_csrf():
    expected = session.get("_csrf_token", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not supplied.isascii() or not compare_digest(expected, supplied):
        abort(400, description="This form has expired. Reload the page and try again.")


#make the session token helper available in jinja forms
def init_app(app):
    app.jinja_env.globals["csrf_token"] = csrf_token
