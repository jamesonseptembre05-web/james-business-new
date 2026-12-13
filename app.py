import os, sqlite3, secrets
from functools import wraps
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

ROOT = Path(__file__).resolve().parent
DB_PATH = os.environ.get("DATABASE_PATH", str(ROOT / "james_business.db"))
UPLOAD_DIR = Path(os.environ.get("UPLOAD_FOLDER", str(ROOT / "static" / "uploads")))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED = {"jpg", "jpeg", "png", "webp"}
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)
CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, default_limits=["200 per day", "50 per hour"])

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
if not ADMIN_PASSWORD:
    app.logger.warning("ADMIN_PASSWORD is not configured. Set it in Render Environment.")

def connect():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS products(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, category TEXT DEFAULT '',
          description TEXT DEFAULT '', price INTEGER NOT NULL DEFAULT 0,
          stock INTEGER NOT NULL DEFAULT 0, image TEXT DEFAULT '', visible INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS orders(
          id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT NOT NULL, phone TEXT NOT NULL,
          address TEXT NOT NULL, method TEXT NOT NULL, reference TEXT NOT NULL,
          items TEXT NOT NULL, total INTEGER NOT NULL, status TEXT DEFAULT 'Resevwa',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        count = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count == 0:
            c.executemany("""INSERT INTO products(name,category,description,price,stock)
              VALUES(?,?,?,?,?)""", [
                ("Moulin Modèl 180", "Moulin", "Moulin pou mayi ak lòt pwodwi sèk. Kontakte nou pou detay motè a.", 65000, 5),
                ("Moulin Modèl 150", "Moulin", "Moulin pou itilizasyon komèsyal ak agrikòl.", 0, 0),
                ("Motè gazolin", "Motè", "Motè gazolin pou ekipman moulin.", 0, 0),
                ("Motè dyezèl", "Motè", "Motè dyezèl pou ekipman moulin.", 0, 0),
                ("Pyès rezèv", "Akseswa", "Pyès ak akseswa pou ekipman moulin.", 0, 0),
            ])
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('business_name','JAMES BUSINESS')")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('slogan','La puissance au service de votre récolte')")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('address','Delmas 33, toupre Hôpital La Paix')")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('moncash','4782 71 34')")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('natcash','3369 99 16')")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('account_name','Septembre Jameson')")
        # Fix the known old seed price, but never overwrite a price changed by the owner.
        c.execute("UPDATE products SET price=65000 WHERE name='Moulin Modèl 180' AND price=14000")

init_db()

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper

def settings():
    with connect() as c:
        return {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM settings")}

def allowed_file(name):
    return "." in name and name.rsplit(".", 1)[1].lower() in ALLOWED

@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: https:; style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline';"
    return resp

@app.context_processor
def inject_settings():
    return {"biz": settings(), "admin_logged": bool(session.get("admin"))}

@app.get("/")
def home():
    with connect() as c:
        products = c.execute("SELECT * FROM products WHERE visible=1 ORDER BY id DESC").fetchall()
    return render_template("home.html", products=products)

@app.get("/product/<int:product_id>")
def product_detail(product_id):
    with connect() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND visible=1", (product_id,)).fetchone()
    if not p: abort(404)
    return render_template("product.html", p=p)

@app.route("/commande/<int:product_id>", methods=["GET","POST"])
@limiter.limit("10 per hour")
def order(product_id):
    with connect() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND visible=1", (product_id,)).fetchone()
    if not p: abort(404)
    if request.method == "POST":
        customer = request.form.get("customer","").strip()[:100]
        phone = request.form.get("phone","").strip()[:40]
        address = request.form.get("address","").strip()[:300]
        method = request.form.get("method","")
        reference = request.form.get("reference","").strip()[:100]
        qty = request.form.get("quantity","1")
        if not customer or not phone or not address or method not in ("MonCash","NatCash") or not reference:
            flash("Tanpri ranpli tout chan yo.", "error")
        else:
            try: qty = max(1, min(100, int(qty)))
            except ValueError: qty = 1
            total = int(p["price"]) * qty
            with connect() as c:
                c.execute("""INSERT INTO orders(customer,phone,address,method,reference,items,total)
                  VALUES(?,?,?,?,?,?,?)""",
                  (customer,phone,address,method,reference,f'{p["name"]} x {qty}',total))
            flash("Kòmann ou resevwa. N ap verifye peman an epi kontakte ou.", "success")
            return redirect(url_for("home"))
    return render_template("order.html", p=p)

@app.route("/login", methods=["GET","POST"])
@limiter.limit("5 per 15 minutes")
def login():
    if request.method == "POST":
        password = request.form.get("password","")
        if ADMIN_PASSWORD and secrets.compare_digest(password, ADMIN_PASSWORD):
            session.clear()
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("admin"))
        flash("Modpas la pa kòrèk.", "error")
    return render_template("login.html")

@app.get("/logout")
def logout():
    session.clear()
    flash("Ou dekonekte.", "success")
    return redirect(url_for("home"))

@app.get("/admin")
@admin_required
def admin():
    with connect() as c:
        products = c.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
        orders = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 50").fetchall()
    return render_template("admin.html", products=products, orders=orders)

@app.route("/admin/product", methods=["POST"])
@admin_required
def save_product():
    name = request.form.get("name","").strip()[:120]
    if not name:
        flash("Non pwodwi a obligatwa.", "error"); return redirect(url_for("admin"))
    try: price = max(0, int(request.form.get("price","0")))
    except ValueError: price = 0
    try: stock = max(0, int(request.form.get("stock","0")))
    except ValueError: stock = 0
    image_name = ""
    f = request.files.get("image")
    if f and f.filename and allowed_file(f.filename):
        safe = secure_filename(f.filename)
        image_name = secrets.token_hex(8) + "_" + safe
        f.save(UPLOAD_DIR / image_name)
    with connect() as c:
        c.execute("""INSERT INTO products(name,category,description,price,stock,image,visible)
          VALUES(?,?,?,?,?,?,1)""",
          (name,request.form.get("category","")[:80],request.form.get("description","")[:1000],
           price,stock,image_name))
    flash("Pwodwi ajoute.", "success")
    return redirect(url_for("admin"))

@app.post("/admin/product/<int:pid>/visibility")
@admin_required
def visibility(pid):
    with connect() as c:
        c.execute("UPDATE products SET visible=CASE visible WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (pid,))
    return redirect(url_for("admin"))

@app.post("/admin/product/<int:pid>/delete")
@admin_required
def delete_product(pid):
    with connect() as c:
        row = c.execute("SELECT image FROM products WHERE id=?", (pid,)).fetchone()
        c.execute("DELETE FROM products WHERE id=?", (pid,))
    if row and row["image"]:
        try: (UPLOAD_DIR / row["image"]).unlink(missing_ok=True)
        except OSError: pass
    flash("Pwodwi efase.", "success")
    return redirect(url_for("admin"))

@app.post("/admin/order/<int:oid>/status")
@admin_required
def order_status(oid):
    status = request.form.get("status","Resevwa")
    if status not in ("Resevwa","Peman verifye","An preparasyon","An livrezon","Livre","Anile"): abort(400)
    with connect() as c:
        c.execute("UPDATE orders SET status=? WHERE id=?", (status,oid))
    return redirect(url_for("admin"))

@app.route("/admin/settings", methods=["POST"])
@admin_required
def save_settings():
    allowed = {"business_name","slogan","address","moncash","natcash","account_name"}
    with connect() as c:
        for key in allowed:
            val = request.form.get(key)
            if val is not None: c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,val[:250]))
    flash("Enfòmasyon biznis la mete ajou.", "success")
    return redirect(url_for("admin"))

@app.get("/health")
def health(): return {"status":"ok"}

@app.get("/manifest.json")
def manifest():
    return {"name":"JAMES BUSINESS","short_name":"JAMES BIZ","start_url":"/","display":"standalone","background_color":"#f4f7fb","theme_color":"#071b36","icons":[]}

if __name__ == "__main__":
    app.run(debug=False)
