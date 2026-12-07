#application setup and shared error pages
from flask import Flask, render_template
from mysql.connector import Error as DatabaseError

#load settings and register the database helpers and route blueprints
def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object("config")
    if test_config is not None:
        app.config.update(test_config)

    from . import book_covers, commerce_schema, db, security, seed_export
    db.init_app(app)
    security.init_app(app)
    commerce_schema.init_app(app)
    book_covers.init_app(app)
    seed_export.init_app(app)

    from .routes import auth, books, cart, checkout, orders, reviews, staff

    app.register_blueprint(auth.bp)
    app.register_blueprint(books.bp)
    app.register_blueprint(cart.bp)
    app.register_blueprint(checkout.bp)
    app.register_blueprint(orders.bp)
    app.register_blueprint(reviews.bp)
    app.register_blueprint(staff.bp)

    @app.route("/")
    def index():
        return render_template("index.html")

    #return friendly pages for invalid requests and unavailable resources
    @app.errorhandler(400)
    def bad_request(error):
        return render_template("errors/400.html", message=error.description), 400

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(413)
    def upload_too_large(error):
        return render_template("errors/413.html"), 413

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(DatabaseError)
    def database_unavailable(error):
        #catch database failures outside a route's own query/error handling
        app.logger.error("Database operation failed (error %s)", error.errno)
        return render_template("errors/503.html"), 503

    @app.after_request
    def avoid_cached_account_pages(response):
        #refresh account pages after sign-out
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
