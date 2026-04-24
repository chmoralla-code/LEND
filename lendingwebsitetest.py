import os
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "lending.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-in-production-please")

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@lend.ph")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

INTEREST_RATE = 0.05
MIN_LOAN = 1000
MAX_LOAN = 100000
MIN_TERM_MONTHS = 1
MAX_TERM_MONTHS = 24


class DBWrapper:
    """Thin adapter so the same SQL (using `?`) works on SQLite and Postgres."""

    def __init__(self):
        if USE_POSTGRES:
            import psycopg
            from psycopg.rows import dict_row
            self.conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
            self.paramstyle = "%s"
        else:
            self.conn = sqlite3.connect(DB_PATH)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.paramstyle = "?"

    def _sql(self, q):
        return q.replace("?", "%s") if USE_POSTGRES else q

    def execute(self, q, params=()):
        return self.conn.execute(self._sql(q), params)

    def executescript(self, script):
        if USE_POSTGRES:
            with self.conn.cursor() as cur:
                cur.execute(script)
        else:
            self.conn.executescript(script)

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


def get_db():
    if "db" not in g:
        g.db = DBWrapper()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA_SQLITE = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        phone TEXT,
        password_hash TEXT NOT NULL,
        is_admin INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS loans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        principal REAL NOT NULL,
        interest_rate REAL NOT NULL,
        term_months INTEGER NOT NULL,
        monthly_payment REAL NOT NULL,
        total_due REAL NOT NULL,
        amount_paid REAL NOT NULL DEFAULT 0,
        purpose TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        approved_at TEXT,
        due_date TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        loan_id INTEGER NOT NULL,
        amount REAL NOT NULL,
        paid_at TEXT NOT NULL,
        FOREIGN KEY(loan_id) REFERENCES loans(id)
    );
"""

SCHEMA_POSTGRES = """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        phone TEXT,
        password_hash TEXT NOT NULL,
        is_admin INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS loans (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        principal DOUBLE PRECISION NOT NULL,
        interest_rate DOUBLE PRECISION NOT NULL,
        term_months INTEGER NOT NULL,
        monthly_payment DOUBLE PRECISION NOT NULL,
        total_due DOUBLE PRECISION NOT NULL,
        amount_paid DOUBLE PRECISION NOT NULL DEFAULT 0,
        purpose TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        approved_at TEXT,
        due_date TEXT
    );
    CREATE TABLE IF NOT EXISTS payments (
        id SERIAL PRIMARY KEY,
        loan_id INTEGER NOT NULL REFERENCES loans(id),
        amount DOUBLE PRECISION NOT NULL,
        paid_at TEXT NOT NULL
    );
"""


def init_db():
    db = DBWrapper()
    db.executescript(SCHEMA_POSTGRES if USE_POSTGRES else SCHEMA_SQLITE)
    existing = db.execute(
        "SELECT id FROM users WHERE email = ?", (ADMIN_EMAIL,)
    ).fetchone()
    if existing is None:
        db.execute(
            "INSERT INTO users (full_name, email, phone, password_hash, is_admin, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?)",
            (
                "Site Administrator",
                ADMIN_EMAIL,
                "",
                generate_password_hash(ADMIN_PASSWORD),
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )
    db.commit()
    db.close()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if not session.get("is_admin"):
            flash("Administrator access required.", "error")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)
    return wrapped


def current_user():
    if "user_id" not in session:
        return None
    return get_db().execute(
        "SELECT * FROM users WHERE id = ?", (session["user_id"],)
    ).fetchone()


def calc_loan_terms(principal, rate, months):
    interest = principal * rate * months
    total = principal + interest
    monthly = total / months if months else total
    return round(total, 2), round(monthly, 2)


@app.context_processor
def inject_globals():
    return {
        "current_user": current_user(),
        "site_name": "QuickLend PH",
        "currency": "₱",
    }


@app.template_filter("money")
def money_filter(value):
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return value


@app.template_filter("datefmt")
def datefmt_filter(value, fmt="%b %d, %Y"):
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime(fmt)
    except (TypeError, ValueError):
        return value


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        errors = []
        if not full_name or len(full_name) < 2:
            errors.append("Please enter your full name.")
        if "@" not in email or "." not in email:
            errors.append("Please enter a valid email address.")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if password != confirm:
            errors.append("Passwords do not match.")

        db = get_db()
        if not errors and db.execute(
            "SELECT 1 FROM users WHERE email = ?", (email,)
        ).fetchone():
            errors.append("An account with that email already exists.")

        if errors:
            for e in errors:
                flash(e, "error")
            return render_template(
                "register.html",
                form={"full_name": full_name, "email": email, "phone": phone},
            )

        db.execute(
            "INSERT INTO users (full_name, email, phone, password_hash, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                full_name,
                email,
                phone,
                generate_password_hash(password),
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )
        db.commit()
        flash("Account created. You can now log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html", form={})


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["is_admin"] = bool(user["is_admin"])
            flash(f"Welcome back, {user['full_name'].split()[0]}!", "success")
            next_url = request.args.get("next")
            if user["is_admin"]:
                return redirect(next_url or url_for("admin"))
            return redirect(next_url or url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    loans = db.execute(
        "SELECT * FROM loans WHERE user_id = ? ORDER BY created_at DESC",
        (session["user_id"],),
    ).fetchall()

    active = [l for l in loans if l["status"] == "approved"]
    total_outstanding = sum(l["total_due"] - l["amount_paid"] for l in active)
    total_borrowed = sum(l["principal"] for l in loans if l["status"] != "rejected")

    return render_template(
        "dashboard.html",
        loans=loans,
        total_outstanding=total_outstanding,
        total_borrowed=total_borrowed,
        active_count=len(active),
    )


@app.route("/loans/apply", methods=["GET", "POST"])
@login_required
def apply_loan():
    if request.method == "POST":
        try:
            principal = float(request.form.get("principal", 0))
            term = int(request.form.get("term_months", 0))
        except ValueError:
            flash("Please enter valid numbers.", "error")
            return redirect(url_for("apply_loan"))

        purpose = request.form.get("purpose", "").strip()
        errors = []
        if principal < MIN_LOAN or principal > MAX_LOAN:
            errors.append(
                f"Loan amount must be between ₱{MIN_LOAN:,} and ₱{MAX_LOAN:,}."
            )
        if term < MIN_TERM_MONTHS or term > MAX_TERM_MONTHS:
            errors.append(
                f"Term must be between {MIN_TERM_MONTHS} and {MAX_TERM_MONTHS} months."
            )
        if not purpose:
            errors.append("Please describe the purpose of your loan.")

        if errors:
            for e in errors:
                flash(e, "error")
            return render_template(
                "apply_loan.html",
                form={"principal": principal, "term_months": term, "purpose": purpose},
                config=_loan_config(),
            )

        total_due, monthly = calc_loan_terms(principal, INTEREST_RATE, term)
        db = get_db()
        db.execute(
            "INSERT INTO loans (user_id, principal, interest_rate, term_months, "
            "monthly_payment, total_due, purpose, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (
                session["user_id"],
                principal,
                INTEREST_RATE,
                term,
                monthly,
                total_due,
                purpose,
                datetime.utcnow().isoformat(timespec="seconds"),
            ),
        )
        db.commit()
        flash("Loan application submitted and pending review.", "success")
        return redirect(url_for("dashboard"))

    return render_template("apply_loan.html", form={}, config=_loan_config())


def _loan_config():
    return {
        "min_loan": MIN_LOAN,
        "max_loan": MAX_LOAN,
        "min_term": MIN_TERM_MONTHS,
        "max_term": MAX_TERM_MONTHS,
        "rate": INTEREST_RATE,
    }


@app.route("/loans/<int:loan_id>")
@login_required
def loan_detail(loan_id):
    db = get_db()
    loan = db.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    if not loan:
        flash("Loan not found.", "error")
        return redirect(url_for("dashboard"))
    if loan["user_id"] != session["user_id"] and not session.get("is_admin"):
        flash("You do not have access to that loan.", "error")
        return redirect(url_for("dashboard"))

    payments = db.execute(
        "SELECT * FROM payments WHERE loan_id = ? ORDER BY paid_at DESC", (loan_id,)
    ).fetchall()
    borrower = db.execute(
        "SELECT * FROM users WHERE id = ?", (loan["user_id"],)
    ).fetchone()
    remaining = loan["total_due"] - loan["amount_paid"]

    return render_template(
        "loan_detail.html",
        loan=loan,
        payments=payments,
        borrower=borrower,
        remaining=remaining,
    )


@app.route("/loans/<int:loan_id>/pay", methods=["POST"])
@login_required
def make_payment(loan_id):
    db = get_db()
    loan = db.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    if not loan or loan["user_id"] != session["user_id"]:
        flash("Loan not found.", "error")
        return redirect(url_for("dashboard"))
    if loan["status"] != "approved":
        flash("Payments can only be made on approved loans.", "error")
        return redirect(url_for("loan_detail", loan_id=loan_id))

    try:
        amount = float(request.form.get("amount", 0))
    except ValueError:
        flash("Invalid amount.", "error")
        return redirect(url_for("loan_detail", loan_id=loan_id))

    remaining = loan["total_due"] - loan["amount_paid"]
    if amount <= 0:
        flash("Payment must be greater than zero.", "error")
        return redirect(url_for("loan_detail", loan_id=loan_id))
    if amount > remaining + 0.01:
        flash(
            f"Payment exceeds remaining balance of ₱{remaining:,.2f}.", "error"
        )
        return redirect(url_for("loan_detail", loan_id=loan_id))

    now = datetime.utcnow().isoformat(timespec="seconds")
    db.execute(
        "INSERT INTO payments (loan_id, amount, paid_at) VALUES (?, ?, ?)",
        (loan_id, amount, now),
    )
    new_paid = loan["amount_paid"] + amount
    new_status = "paid" if new_paid >= loan["total_due"] - 0.01 else loan["status"]
    db.execute(
        "UPDATE loans SET amount_paid = ?, status = ? WHERE id = ?",
        (new_paid, new_status, loan_id),
    )
    db.commit()

    if new_status == "paid":
        flash("Loan fully paid. Congratulations!", "success")
    else:
        flash(f"Payment of ₱{amount:,.2f} recorded.", "success")
    return redirect(url_for("loan_detail", loan_id=loan_id))


@app.route("/admin")
@admin_required
def admin():
    db = get_db()
    stats = {
        "users": db.execute(
            "SELECT COUNT(*) c FROM users WHERE is_admin = 0"
        ).fetchone()["c"],
        "pending": db.execute(
            "SELECT COUNT(*) c FROM loans WHERE status = 'pending'"
        ).fetchone()["c"],
        "active": db.execute(
            "SELECT COUNT(*) c FROM loans WHERE status = 'approved'"
        ).fetchone()["c"],
        "paid": db.execute(
            "SELECT COUNT(*) c FROM loans WHERE status = 'paid'"
        ).fetchone()["c"],
        "total_disbursed": db.execute(
            "SELECT COALESCE(SUM(principal),0) s FROM loans WHERE status IN ('approved','paid')"
        ).fetchone()["s"],
        "total_collected": db.execute(
            "SELECT COALESCE(SUM(amount_paid),0) s FROM loans"
        ).fetchone()["s"],
    }

    loans = db.execute(
        "SELECT l.*, u.full_name, u.email FROM loans l "
        "JOIN users u ON u.id = l.user_id "
        "ORDER BY CASE l.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 "
        "WHEN 'paid' THEN 2 ELSE 3 END, l.created_at DESC"
    ).fetchall()

    users = db.execute(
        "SELECT u.*, "
        "(SELECT COUNT(*) FROM loans WHERE user_id = u.id) AS loan_count "
        "FROM users u WHERE is_admin = 0 ORDER BY u.created_at DESC"
    ).fetchall()

    return render_template(
        "admin.html", stats=stats, loans=loans, users=users
    )


@app.route("/admin/loans/<int:loan_id>/<action>", methods=["POST"])
@admin_required
def admin_loan_action(loan_id, action):
    db = get_db()
    loan = db.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    if not loan:
        flash("Loan not found.", "error")
        return redirect(url_for("admin"))
    if loan["status"] != "pending":
        flash("Only pending loans can be reviewed.", "error")
        return redirect(url_for("admin"))

    if action == "approve":
        now = datetime.utcnow()
        due = now + timedelta(days=30 * loan["term_months"])
        db.execute(
            "UPDATE loans SET status = 'approved', approved_at = ?, due_date = ? "
            "WHERE id = ?",
            (now.isoformat(timespec="seconds"), due.isoformat(timespec="seconds"), loan_id),
        )
        flash("Loan approved.", "success")
    elif action == "reject":
        db.execute("UPDATE loans SET status = 'rejected' WHERE id = ?", (loan_id,))
        flash("Loan rejected.", "success")
    else:
        flash("Unknown action.", "error")
    db.commit()
    return redirect(url_for("admin"))


@app.route("/calculator", methods=["GET", "POST"])
def calculator():
    result = None
    form = {"principal": "", "term_months": ""}
    if request.method == "POST":
        try:
            principal = float(request.form.get("principal", 0))
            term = int(request.form.get("term_months", 0))
            form = {"principal": principal, "term_months": term}
            if principal > 0 and term > 0:
                total, monthly = calc_loan_terms(principal, INTEREST_RATE, term)
                result = {
                    "principal": principal,
                    "term": term,
                    "rate": INTEREST_RATE,
                    "interest": round(total - principal, 2),
                    "total": total,
                    "monthly": monthly,
                }
        except ValueError:
            flash("Please enter valid numbers.", "error")
    return render_template("calculator.html", result=result, form=form, config=_loan_config())


if __name__ == "__main__":
    init_db()
    app.run(host="127.0.0.1", port=5000, debug=True)
