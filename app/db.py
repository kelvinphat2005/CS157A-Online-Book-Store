#mysql connections and read-only database checks
import click
import mysql.connector
from flask import current_app, g

TABLES = ("Authors", "Members", "Books", "Orders", "OrderLine", "Reviews", "CartItems")


def get_db():
    #open a direct mysql connection and reuse it for the current request
    if "db" not in g:
        try:
            g.db = mysql.connector.connect(
                host=current_app.config["MYSQL_HOST"],
                user=current_app.config["MYSQL_USER"],
                password=current_app.config["MYSQL_PASSWORD"],
                database=current_app.config["MYSQL_DATABASE"],
                port=current_app.config.get("MYSQL_PORT", 3306),
                connection_timeout=5,
            )
        except mysql.connector.Error as error:
            current_app.logger.error("MySQL connection failed (error %s)", error.errno)
            #routes and the cli report the error without exposing credentials
            raise
    return g.db


def close_db(e=None):
    #flask calls this when the request ends
    db = g.pop("db", None)
    if db is not None:
        try:
            db.close()
        except mysql.connector.Error:
            current_app.logger.warning("Could not close a MySQL connection")


def table_status():
    """Read row totals and check every column for SQL NULL values."""
    cursor = get_db().cursor(dictionary=True)
    status = []
    try:
        for table in TABLES:
            #table names are fixed above; column names come from mysql metadata
            cursor.execute(f"SHOW COLUMNS FROM `{table}`")
            columns = [row["Field"].replace("`", "``") for row in cursor.fetchall()]
            null_check = " OR ".join(f"(`{column}` IS NULL)" for column in columns)
            cursor.execute(f"SELECT COUNT(*) AS row_count, "
                           f"COALESCE(SUM({null_check}), 0) AS null_rows FROM `{table}`")
            row = cursor.fetchone()
            status.append((table, int(row["row_count"]), int(row["null_rows"])))
    finally:
        cursor.close()
    return status


#translate mysql error codes into useful setup instructions
def connection_error_message(error):
    if error.errno == 1045:
        return "MySQL rejected the login. Check MYSQL_USER and MYSQL_PASSWORD against your Workbench connection."
    if error.errno == 1049:
        return "The database does not exist. Check MYSQL_DATABASE and follow the README database setup."
    if error.errno in (2002, 2003):
        return "Could not reach MySQL. Start MySQL Server and check MYSQL_HOST and MYSQL_PORT."
    if error.errno in (1044, 1142):
        return "The MySQL account lacks permission. Check the database grants described in the README."
    return "The database check failed. Check MYSQL_* settings and that create_schema.sql has been loaded."


#register connection cleanup and the database check command
def init_app(app):
    app.teardown_appcontext(close_db)

    @app.cli.command("check-db")
    @click.option("--require-data", is_flag=True,
                  help="Require at least 15 rows per table and no SQL NULL values.")
    def check_db(require_data):
        """Check the database connection without changing stored records."""
        try:
            cursor = get_db().cursor(dictionary=True)
            try:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            finally:
                cursor.close()
            click.echo("MySQL connection successful.")
            if require_data:
                rows = table_status()
                click.echo(f"{'Table':<14} {'Rows':>6} {'Rows with NULL':>15}")
                for table, count, nulls in rows:
                    click.echo(f"{table:<14} {count:>6} {nulls:>15}")
                if any(count < 15 or nulls for _, count, nulls in rows):
                    raise click.ClickException(
                        "Data check failed: every table needs at least 15 rows and zero rows with NULL values. "
                        "No records were changed.")
                click.echo("Data check passed: all seven tables meet the row and NULL requirements.")
        except mysql.connector.Error as error:
            raise click.ClickException(connection_error_message(error)) from None
