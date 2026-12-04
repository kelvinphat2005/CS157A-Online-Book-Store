import mysql.connector
from flask import current_app, g

def get_db():
    # Reuse one database connection for this request.
    if "db" not in g:
        g.db = mysql.connector.connect(
            host=current_app.config["MYSQL_HOST"],
            user=current_app.config["MYSQL_USER"],
            password=current_app.config["MYSQL_PASSWORD"],
            database=current_app.config["MYSQL_DATABASE"],
            port=current_app.config.get("MYSQL_PORT", 3306),
            connection_timeout=5,
        )
    return g.db

def close_db(e=None):
    # Flask calls this when the request ends.
    db = g.pop("db", None)
    if db is not None:
        db.close()
