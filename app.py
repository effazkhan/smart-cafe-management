"""JAMAL Cafeteria web ordering and income dashboard."""

from datetime import date, datetime
import os
import re
from urllib.parse import quote

from flask import Flask, flash, redirect, render_template, request, session, url_for
import mysql.connector
from uuid import uuid4
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)
app.config["SECRET_KEY"] = "jamal-cafeteria-local"
app.config["SECRET_KEY"] = "jamal-cafeteria-local"
MYSQL_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "localhost"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", "root"),
    "database": os.getenv("MYSQL_DATABASE", "cafeteria"),
}
UPI_ID = "effazkhan23@okicici"
UPI_NAME = "JAMAL Cafeteria"

MENU = {
    "tea": 10,
    "coffee": 15,
    "vada": 10,
    "samosa": 15,
    "bajji": 20,
    "dosa": 40,
}

FOOD_IMAGES = {
    "tea": "/static/Tea.png",
    "coffee": "/static/coffe.png",
    "vada": "/static/vada.png",
    "samosa": "/static/samosa.png",
    "bajji": "/static/bajji.png",
    "dosa": "/static/dosa.png",
}


def get_db():
    return MySQLConnection(mysql.connector.connect(**MYSQL_CONFIG))



class MySQLConnection:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception_value, traceback):
        if exception_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.connection.close()

    def execute(self, query, parameters=()):
        cursor = self.connection.cursor(dictionary=True)
        cursor.execute(query.replace("?", "%s"), parameters)
        return cursor

    def executemany(self, query, parameters):
        cursor = self.connection.cursor()
        cursor.executemany(query.replace("?", "%s"), parameters)
        return cursor


def init_db():
    with get_db() as connection:
        for query in (
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTO_INCREMENT,
                total REAL NOT NULL,
                payment_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                customer_id VARCHAR(64),
                gateway_order_id VARCHAR(255),
                 ordered_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS menu_items (
                id INTEGER PRIMARY KEY AUTO_INCREMENT,
                item_key VARCHAR(100) UNIQUE NOT NULL,
                name VARCHAR(255) NOT NULL,
                price DECIMAL(10, 2) NOT NULL,
                image VARCHAR(500) NOT NULL DEFAULT '',
                active BOOLEAN NOT NULL DEFAULT TRUE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS staff (
                id INTEGER PRIMARY KEY AUTO_INCREMENT,
                phone VARCHAR(10) UNIQUE NOT NULL,
                password_hash VARCHAR(255) NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS settings (
                name VARCHAR(100) PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTO_INCREMENT,
                order_id INTEGER NOT NULL,
                item VARCHAR(255) NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price DECIMAL(10, 2) NOT NULL,
                amount DECIMAL(10, 2) NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders (id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS income_records (
                bill_no INTEGER PRIMARY KEY,
                amount DECIMAL(10, 2) NOT NULL,
                paid_at DATETIME NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS income_summaries (
                period_type VARCHAR(10) NOT NULL,
                period_start DATE NOT NULL,
                total_income DECIMAL(12, 2) NOT NULL DEFAULT 0,
                PRIMARY KEY (period_type, period_start)
            )
            """,
        ):
            connection.execute(query)
        columns = [row["Field"] for row in connection.execute("SHOW COLUMNS FROM orders")]
        if "payment_status" not in columns:
            connection.execute(
                "ALTER TABLE orders ADD COLUMN payment_status VARCHAR(20) NOT NULL DEFAULT 'pending'"
            )
        if "customer_id" not in columns:
            connection.execute("ALTER TABLE orders ADD COLUMN customer_id VARCHAR(64)")
        if "gateway_order_id" not in columns:
            connection.execute("ALTER TABLE orders ADD COLUMN gateway_order_id VARCHAR(255)")
        for item_key, price in MENU.items():
            connection.execute(
                "INSERT IGNORE INTO menu_items (item_key, name, price, image) VALUES (?, ?, ?, ?)",
                (item_key, item_key.title(), price, FOOD_IMAGES[item_key]),
            )
        connection.execute(
            "INSERT IGNORE INTO settings (name, value) VALUES ('upi_id', ?)",
            (UPI_ID,),
        )
        connection.execute(
            "INSERT IGNORE INTO income_records (bill_no, amount, paid_at) "
            "SELECT id, total, ordered_at FROM orders WHERE payment_status = 'paid'"
        )
        connection.execute(
            "INSERT IGNORE INTO income_summaries (period_type, period_start, total_income) "
            "SELECT 'day', DATE(ordered_at), SUM(total) FROM orders "
            "WHERE payment_status = 'paid' GROUP BY DATE(ordered_at)"
        )
        connection.execute(
            "INSERT IGNORE INTO income_summaries (period_type, period_start, total_income) "
            "SELECT 'week', DATE_SUB(DATE(ordered_at), INTERVAL WEEKDAY(ordered_at) DAY), SUM(total) "
            "FROM orders WHERE payment_status = 'paid' "
            "GROUP BY DATE_SUB(DATE(ordered_at), INTERVAL WEEKDAY(ordered_at) DAY)"
        )
        connection.execute(
            "INSERT IGNORE INTO income_summaries (period_type, period_start, total_income) "
            "SELECT 'month', DATE_FORMAT(ordered_at, '%Y-%m-01'), SUM(total) FROM orders "
            "WHERE payment_status = 'paid' GROUP BY DATE_FORMAT(ordered_at, '%Y-%m-01')"
        )


def get_menu(include_inactive=False):
    query = "SELECT item_key, name, price, image, active FROM menu_items"
    if not include_inactive:
        query += " WHERE active = 1"
    query += " ORDER BY name"
    with get_db() as connection:
        return connection.execute(query).fetchall()


def staff_required():
    return "staff_logged_in" in session


def valid_staff_credentials(phone, password):
    return re.fullmatch(r"\d{10}", phone) is not None and bool(password)

def get_upi_id():
    with get_db() as connection:
        setting = connection.execute(
            "SELECT value FROM settings WHERE name = 'upi_id'"
        ).fetchone()
    return setting["value"] if setting else UPI_ID


def get_customer_id():
    if "customer_id" not in session:
        session["customer_id"] = uuid4().hex
    return session["customer_id"]


def record_income(connection, bill_no, amount, paid_at):
    paid_date = paid_at.date() if isinstance(paid_at, datetime) else paid_at
    week_start = paid_date - date.resolution * paid_date.weekday()
    month_start = paid_date.replace(day=1)
    record = connection.execute(
        "INSERT IGNORE INTO income_records (bill_no, amount, paid_at) VALUES (?, ?, ?)",
        (bill_no, amount, paid_at),
    )
    if record.rowcount == 0:
        return
    for period_type, period_start in (
        ("day", paid_date),
        ("week", week_start),
        ("month", month_start),
    ):
        connection.execute(
            "INSERT INTO income_summaries (period_type, period_start, total_income) "
            "VALUES (?, ?, ?) ON DUPLICATE KEY UPDATE total_income = total_income + VALUES(total_income)",
            (period_type, period_start, amount),
        )


def get_income(report_date=None):
    report_date = report_date or date.today().isoformat()
    selected_date = datetime.strptime(report_date, "%Y-%m-%d").date()
    with get_db() as connection:
        daily = connection.execute(
            "SELECT COALESCE(SUM(total), 0) AS income FROM orders "
            "WHERE payment_status = 'paid' AND DATE(ordered_at) = ?",
            (report_date,),
        ).fetchone()["income"]
        monthly = connection.execute(
            "SELECT COALESCE(SUM(total), 0) AS income FROM orders "
            "WHERE payment_status = 'paid' AND YEAR(ordered_at) = ? AND MONTH(ordered_at) = ?",
            (selected_date.year, selected_date.month),
        ).fetchone()["income"]
        recent_orders = connection.execute(
            "SELECT id, total, payment_status, ordered_at "
            "FROM orders WHERE payment_status = 'paid' "
            "AND DATE(ordered_at) = ? ORDER BY id DESC",
            (report_date,),
        ).fetchall()
    return daily, monthly, recent_orders


@app.route("/", methods=["GET", "POST"])
def index():
    menu_rows = get_menu()
    menu = {row["item_key"]: row["price"] for row in menu_rows}
    food_images = {row["item_key"]: row["image"] for row in menu_rows}
    if request.method == "POST":
        order_items = []
        total = 0
        for item, unit_price in menu.items():
            raw_quantity = request.form.get(item, "0").strip()
            try:
                quantity = int(raw_quantity)
            except ValueError:
                quantity = 0
            if quantity < 0:
                quantity = 0
            if quantity:
                amount = quantity * unit_price
                order_items.append((item, quantity, unit_price, amount))
                total += amount

        if not order_items:
            flash("Add at least one item before placing the order.", "error")
            return redirect(url_for("index"))

        with get_db() as connection:
            order = connection.execute(
                "INSERT INTO orders (total, payment_status, customer_id) VALUES (?, 'pending', ?)",
                (total, get_customer_id()),
            )
            connection.executemany(
                "INSERT INTO order_items (order_id, item, quantity, unit_price, amount) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (order.lastrowid, item, quantity, unit_price, amount)
                    for item, quantity, unit_price, amount in order_items
                ],
            )
        return redirect(url_for("payment", order_id=order.lastrowid))

    return render_template("cafeteria.html", menu=menu, food_images=food_images)


def get_customer_orders():
    with get_db() as connection:
        return connection.execute(
            "SELECT id, total, payment_status, ordered_at "
            "FROM orders WHERE customer_id = ? ORDER BY id DESC",
            (get_customer_id(),),
        ).fetchall()


@app.route("/orders")
def customer_orders():
    orders = get_customer_orders()
    return render_template("customer_orders.html", orders=orders)


@app.route("/staff-login", methods=["GET", "POST"])
def staff_login():
    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        if valid_staff_credentials(phone, password):
            with get_db() as connection:
                staff = connection.execute(
                    "SELECT id, password_hash FROM staff WHERE phone = ?", (phone,)
                ).fetchone()
            if staff and check_password_hash(staff["password_hash"], password):
                session["staff_logged_in"] = staff["id"]
                return redirect(url_for("maintain"))
        flash("Incorrect phone number or password.", "error")
    return render_template("staff_login.html")


@app.route("/staff-register", methods=["GET", "POST"])
def staff_register():
    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        if not re.fullmatch(r"\d{10}", phone):
            flash("Phone number must contain exactly 10 digits.", "error")
        elif not password:
            flash("Enter a password.", "error")
        elif password != confirmation:
            flash("Passwords do not match.", "error")
        else:
            try:
                with get_db() as connection:
                    connection.execute(
                        "INSERT INTO staff (phone, password_hash) VALUES (?, ?)",
                        (phone, generate_password_hash(password)),
                    )
                flash("Staff account created. Please log in.", "success")
                return redirect(url_for("staff_login"))
            except mysql.connector.IntegrityError:
                flash("This phone number is already registered.", "error")
    return render_template("staff_register.html")


@app.route("/maintain", methods=["GET", "POST"])
def maintain():
    if not staff_required():
        return redirect(url_for("staff_login"))
    if request.method == "POST":
        action = request.form.get("action")
        try:
            with get_db() as connection:
                if action == "add":
                    name = request.form["name"].strip()
                    price = float(request.form["price"])
                    item_key = name.lower().replace(" ", "-")
                    if not name or price < 0:
                        raise ValueError
                    connection.execute(
                        "INSERT INTO menu_items (item_key, name, price, image) VALUES (?, ?, ?, ?)",
                        (item_key, name, price, request.form.get("image", "").strip()),
                    )
                    flash(f"{name} added to the menu.", "success")
                elif action == "update_upi":
                    upi_id = request.form["upi_id"].strip()
                    if "@" not in upi_id or " " in upi_id:
                        raise ValueError
                    connection.execute(
                        "INSERT INTO settings (name, value) VALUES ('upi_id', ?) "
                        "ON DUPLICATE KEY UPDATE value = VALUES(value)",
                        (upi_id,),
                    )
                    flash("UPI ID updated.", "success")
                elif action == "update":
                    price = float(request.form["price"])
                    if price < 0 or not request.form["name"].strip():
                        raise ValueError
                    connection.execute(
                        "UPDATE menu_items SET name = ?, price = ?, image = ? WHERE id = ?",
                        (request.form["name"].strip(), price, request.form.get("image", "").strip(), request.form["id"]),
                    )
                elif action == "toggle":
                    connection.execute(
                        "UPDATE menu_items SET active = CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
                        (request.form["id"],),
                    )
        except (KeyError, ValueError, mysql.connector.IntegrityError):
            flash("Please enter valid menu details.", "error")
        return redirect(url_for("maintain"))
    return render_template(
        "maintain.html",
        menu_rows=get_menu(include_inactive=True),
        upi_id=get_upi_id(),
    )


@app.route("/staff-logout")
def staff_logout():
    session.pop("staff_logged_in", None)
    return redirect(url_for("index"))


@app.route("/payment/<int:order_id>", methods=["GET", "POST"])
def payment(order_id):
    with get_db() as connection:
        order = connection.execute(
            "SELECT id, total, payment_status, gateway_order_id, ordered_at "
            "FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        items = connection.execute(
            "SELECT item, quantity, unit_price, amount FROM order_items WHERE order_id = ?",
            (order_id,),
        ).fetchall()
        if order is None:
            return "Order not found", 404
        if order["payment_status"] == "paid":
            return redirect(url_for("bill", order_id=order_id))
        if request.method == "POST":
            connection.execute(
                "UPDATE orders SET payment_status = 'paid' WHERE id = ?",
                (order_id,),
            )
            record_income(connection, order["id"], order["total"], order["ordered_at"])
            return redirect(url_for("bill", order_id=order_id))
    upi_id = get_upi_id()
    upi_link = (
        f"upi://pay?pa={quote(upi_id)}&pn={quote(UPI_NAME)}"
        f"&am={order['total']:.2f}&cu=INR"
    )
    return render_template(
        "payment.html",
        order=order,
        items=items,
        upi_id=upi_id,
        upi_link=upi_link,
    )


@app.route("/bill/<int:order_id>")
def bill(order_id):
    with get_db() as connection:
        order = connection.execute(
            "SELECT id, total, payment_status, ordered_at "
            "FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        items = connection.execute(
            "SELECT item, quantity, unit_price, amount FROM order_items WHERE order_id = ?",
            (order_id,),
        ).fetchall()
    if order is None:
        return "Order not found", 404
    if order["payment_status"] != "paid":
        flash("Complete payment before viewing the bill.", "error")
        return redirect(url_for("payment", order_id=order_id))
    return render_template("bill.html", order=order, items=items)


@app.route("/dashboard")
def dashboard():
    if not staff_required():
        return redirect(url_for("staff_login"))
    report_date = request.args.get("date", date.today().isoformat())
    try:
        report_date = datetime.strptime(report_date, "%Y-%m-%d").date().isoformat()
    except ValueError:
        report_date = date.today().isoformat()
    daily, monthly, recent_orders = get_income(report_date)
    return render_template(
        "dashboard.html",
        menu=MENU,
        daily_income=daily,
        monthly_income=monthly,
        recent_orders=recent_orders,
        report_date=report_date,
    )


init_db()


if __name__ == "__main__":
    app.run(debug=True)
