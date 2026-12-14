import os
import re
import sqlite3
import hashlib
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urljoin

from flask import Blueprint, current_app, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash

customer_auth = Blueprint("customer_auth", __name__)
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "james_business.db"))
PASSWORD_RE = re.compile(r"^[A-Za-z0-9]{6}$")


def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init_customer_tables():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS customer_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            purpose TEXT NOT NULL CHECK(purpose IN ('verify','reset')),
            token_hash TEXT NOT NULL UNIQUE,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(customer_id) REFERENCES customers(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_customer_tokens_expiry ON customer_tokens(expires_at);
        """)


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def send_security_email(recipient, subject, body):
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", user).strip()
    port = int(os.environ.get("SMTP_PORT", "587"))
    if not host or not user or not password or not sender:
        raise RuntimeError("SMTP pa konfigire")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(body)
    if os.environ.get("SMTP_USE_SSL", "0") == "1":
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(user, password)
            server.send_message(msg)


def make_link(endpoint, token):
    base = os.environ.get("PUBLIC_BASE_URL", request.url_root).rstrip("/") + "/"
    return urljoin(base, url_for(endpoint, token=token).lstrip("/"))


def issue_token(customer_id, purpose):
    raw = secrets.token_urlsafe(32)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    with db() as c:
        c.execute("DELETE FROM customer_tokens WHERE customer_id=? AND purpose=?", (customer_id, purpose))
        c.execute(
            "INSERT INTO customer_tokens(customer_id,purpose,token_hash,expires_at) VALUES(?,?,?,?)",
            (customer_id, purpose, hash_token(raw), expiry),
        )
    return raw


def consume_token(raw, purpose):
    if not raw or len(raw) > 200:
        return None
    now = datetime.now(timezone.utc).isoformat()
    with db() as c:
        row = c.execute("""
            SELECT t.id AS token_id, t.customer_id, t.expires_at, c.email, c.name
            FROM customer_tokens t JOIN customers c ON c.id=t.customer_id
            WHERE t.token_hash=? AND t.purpose=?
        """, (hash_token(raw), purpose)).fetchone()
        if not row or row["expires_at"] <= now:
            if row:
                c.execute("DELETE FROM customer_tokens WHERE id=?", (row["token_id"],))
            return None
        c.execute("DELETE FROM customer_tokens WHERE id=?", (row["token_id"],))
        return row


init_customer_tables()


@customer_auth.get("/konto/kreye")
@customer_auth.post("/konto/kreye")
def customer_register():
    if request.method == "GET":
        return render_template("customer_register.html")
    name = request.form.get("name", "").strip()[:100]
    email = request.form.get("email", "").strip().lower()[:254]
    password = request.form.get("password", "")
    if not name or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        flash("Tanpri antre non ou ak yon adrès imèl ki valab.", "error")
        return render_template("customer_register.html"), 400
    if not PASSWORD_RE.fullmatch(password):
        flash("Modpas la dwe gen egzakteman 6 karaktè: lèt ak chif sèlman, san senbòl.", "error")
        return render_template("customer_register.html"), 400
    with db() as c:
        existing = c.execute("SELECT id, verified FROM customers WHERE email=?", (email,)).fetchone()
        if existing and existing["verified"]:
            flash("Si imèl sa a disponib, w ap resevwa yon mesaj pou kontinye.", "success")
            return redirect(url_for("customer_auth.customer_login"))
        if existing:
            customer_id = existing["id"]
            c.execute("UPDATE customers SET name=?, password_hash=? WHERE id=?",
                      (name, generate_password_hash(password), customer_id))
        else:
            cur = c.execute("INSERT INTO customers(name,email,password_hash,verified) VALUES(?,?,?,0)",
                            (name, email, generate_password_hash(password)))
            customer_id = cur.lastrowid
    token = issue_token(customer_id, "verify")
    link = make_link("customer_auth.verify_email", token)
    try:
        send_security_email(email, "Verifye kont JAMES BUSINESS",
            f"Bonjou {name},\n\nKlike sou lyen sa a pou verifye imèl ou (li ekspire nan 30 minit):\n{link}\n\nSi se pa ou ki mande kont sa a, inyore mesaj la.")
    except Exception:
        with db() as c:
            c.execute("DELETE FROM customer_tokens WHERE customer_id=? AND purpose='verify'", (customer_id,))
            c.execute("DELETE FROM customers WHERE id=? AND verified=0", (customer_id,))
        current_app.logger.exception("Customer verification email failed")
        flash("Nou pa kapab voye imèl verifikasyon an kounye a. Eseye ankò pita.", "error")
        return render_template("customer_register.html"), 503
    flash("Nou voye yon lyen verifikasyon nan imèl ou. Tcheke bwat resepsyon ak spam.", "success")
    return redirect(url_for("customer_auth.customer_login"))


@customer_auth.get("/konto/verify/<token>")
def verify_email(token):
    row = consume_token(token, "verify")
    if not row:
        flash("Lyen verifikasyon an pa valab oswa li ekspire. Eseye kreye kont lan ankò.", "error")
    else:
        with db() as c:
            c.execute("UPDATE customers SET verified=1 WHERE id=?", (row["customer_id"],))
        flash("Imèl ou verifye. Ou kapab konekte kounye a.", "success")
    return redirect(url_for("customer_auth.customer_login"))


@customer_auth.get("/konto/konekte")
@customer_auth.post("/konto/konekte")
def customer_login():
    if request.method == "GET":
        return render_template("customer_login.html")
    email = request.form.get("email", "").strip().lower()[:254]
    password = request.form.get("password", "")
    with db() as c:
        row = c.execute("SELECT * FROM customers WHERE email=?", (email,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], password):
        flash("Imèl oswa modpas la pa kòrèk.", "error")
    elif not row["verified"]:
        flash("Ou dwe verifye imèl ou anvan ou konekte.", "error")
    else:
        session.clear()
        session["customer_id"] = row["id"]
        session["customer_name"] = row["name"]
        session.permanent = True
        return redirect(url_for("customer_auth.customer_account"))
    return render_template("customer_login.html"), 401


@customer_auth.get("/konto")
def customer_account():
    if not session.get("customer_id"):
        return redirect(url_for("customer_auth.customer_login"))
    return render_template("customer_account.html", customer_name=session.get("customer_name", "Kliyan"))


@customer_auth.get("/konto/dekonekte")
def customer_logout():
    session.pop("customer_id", None)
    session.pop("customer_name", None)
    flash("Ou dekonekte nan kont kliyan ou.", "success")
    return redirect(url_for("home"))


@customer_auth.get("/konto/modpas-bliye")
@customer_auth.post("/konto/modpas-bliye")
def forgot_password():
    if request.method == "GET":
        return render_template("customer_forgot.html")
    email = request.form.get("email", "").strip().lower()[:254]
    with db() as c:
        row = c.execute("SELECT id,name FROM customers WHERE email=? AND verified=1", (email,)).fetchone()
    if row:
        token = issue_token(row["id"], "reset")
        link = make_link("customer_auth.reset_password", token)
        try:
            send_security_email(email, "Rekiperasyon modpas JAMES BUSINESS",
                f"Bonjou {row['name']},\n\nPou kreye yon nouvo modpas, itilize lyen sa a (li ekspire nan 30 minit epi li ka sèvi yon sèl fwa):\n{link}\n\nSi se pa ou ki mande chanjman an, inyore mesaj sa a.")
        except Exception:
            current_app.logger.exception("Password reset email failed")
    flash("Si imèl la asosye ak yon kont verifye, n ap voye yon lyen rekiperasyon.", "success")
    return redirect(url_for("customer_auth.customer_login"))


@customer_auth.get("/konto/modpas-nouvo/<token>")
@customer_auth.post("/konto/modpas-nouvo/<token>")
def reset_password(token):
    if request.method == "GET":
        with db() as c:
            row = c.execute("SELECT id FROM customer_tokens WHERE token_hash=? AND purpose='reset' AND expires_at>?",
                            (hash_token(token), datetime.now(timezone.utc).isoformat())).fetchone()
        if not row:
            flash("Lyen an pa valab oswa li ekspire. Mande yon lòt lyen.", "error")
            return redirect(url_for("customer_auth.forgot_password"))
        return render_template("customer_reset.html", token=token)
    password = request.form.get("password", "")
    confirm = request.form.get("confirm", "")
    if not PASSWORD_RE.fullmatch(password):
        flash("Modpas la dwe gen egzakteman 6 karaktè: lèt ak chif sèlman.", "error")
        return render_template("customer_reset.html", token=token), 400
    if password != confirm:
        flash("De modpas yo pa menm.", "error")
        return render_template("customer_reset.html", token=token), 400
    row = consume_token(token, "reset")
    if not row:
        flash("Lyen an pa valab oswa li deja sèvi. Mande yon lòt lyen.", "error")
        return redirect(url_for("customer_auth.forgot_password"))
    with db() as c:
        c.execute("UPDATE customers SET password_hash=? WHERE id=?",
                  (generate_password_hash(password), row["customer_id"]))
        c.execute("DELETE FROM customer_tokens WHERE customer_id=? AND purpose='reset'", (row["customer_id"],))
    flash("Modpas ou chanje avèk siksè. Konekte ak nouvo modpas la.", "success")
    return redirect(url_for("customer_auth.customer_login"))
