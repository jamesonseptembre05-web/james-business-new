
import os
import sqlite3
import secrets
from functools import wraps
from flask import (
    Flask, render_template_string, request, redirect,
    url_for, session, flash
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)

app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "ChangeMe123!")

DB = "james_business.db"
UPLOAD_FOLDER = "static/uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def db():
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    con = db()
    con.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            price REAL NOT NULL,
            image TEXT
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer TEXT,
            phone TEXT,
            address TEXT,
            items TEXT,
            total REAL,
            payment TEXT,
            reference TEXT,
            status TEXT DEFAULT 'En attente'
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS team (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            role TEXT,
            image TEXT
        )
    """)
    con.commit()

    count = con.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        samples = [
            ("Moulin modèle 180", "Moulin pour maïs et autres produits secs.", 14000, ""),
            ("Moulin modèle 150", "Moulin pratique pour les produits secs.", 0, ""),
            ("Moteur à essence", "Moteur pour équipement de moulin.", 0, ""),
            ("Pièces et accessoires", "Pièces de rechange et accessoires.", 0, "")
        ]
        con.executemany(
            "INSERT INTO products(name, description, price, image) VALUES(?,?,?,?)",
            samples
        )
        con.commit()
    con.close()


init_db()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(24)
    return session["csrf"]


def check_csrf():
    if request.method == "POST":
        token = request.form.get("csrf", "")
        if not secrets.compare_digest(token, session.get("csrf", "")):
            return False
    return True


@app.before_request
def protect_forms():
    if not check_csrf():
        return "Formulaire invalide. Retournez en arrière et réessayez.", 400


def page(content, **context):
    inner = render_template_string(content, **context)
    return render_template_string(BASE, content=inner)


def admin_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return function(*args, **kwargs)
    return wrapper


def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def save_image(file):
    if file and file.filename and allowed_file(file.filename):
        filename = secure_filename(file.filename)
        filename = secrets.token_hex(8) + "_" + filename
        file.save(os.path.join(UPLOAD_FOLDER, filename))
        return filename
    return ""


BASE = """
<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JAMES BUSINESS</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:Arial,sans-serif;background:#f4f7fb;color:#17233c}
header{background:#071d49;color:white;padding:18px 5%;display:flex;
justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px}
header h2{margin:0}
nav{display:flex;gap:15px;flex-wrap:wrap}
nav a{color:white;text-decoration:none;font-weight:bold}
.hero{background:linear-gradient(120deg,#071d49,#087c64);color:white;
padding:65px 7%;text-align:center}
.hero h1{font-size:36px;margin:0 0 15px}
.hero p{font-size:19px}
.container{max-width:1100px;margin:30px auto;padding:0 16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:20px}
.card{background:white;border-radius:12px;padding:18px;
box-shadow:0 3px 12px #00000012}
.card img{width:100%;height:190px;object-fit:cover;border-radius:8px}
button,.btn{background:#087c64;color:white;border:0;padding:12px 17px;
border-radius:7px;cursor:pointer;text-decoration:none;display:inline-block}
button:hover,.btn:hover{background:#065c4b}
input,textarea,select{width:100%;padding:12px;margin:7px 0 15px;
border:1px solid #ccd3df;border-radius:6px}
label{font-weight:bold}
form{margin:10px 0}
table{width:100%;border-collapse:collapse;background:white}
td,th{padding:12px;border-bottom:1px solid #ddd;text-align:left}
footer{background:#071d49;color:white;text-align:center;padding:25px;margin-top:50px}
.notice{background:#e5f5ec;padding:12px;border-radius:7px;margin:10px 0}
.price{font-size:20px;font-weight:bold;color:#087c64}
.small{color:#667085;font-size:14px}
.menu{font-size:22px}
@media(max-width:600px){.hero h1{font-size:27px}header{display:block}nav{margin-top:15px}}
</style>
</head>
<body>
<header>
<h2>JAMES BUSINESS</h2>
<nav>
<a href="/">Accueil</a>
<a href="/products">Produits</a>
<a href="/team">Notre équipe</a>
<a href="/cart">Panier 🛒</a>
<a href="/contact">Contact</a>
<a href="/admin">Admin</a>
</nav>
</header>
{{ content|safe }}
<footer>
<h3>JAMES BUSINESS</h3>
<p>La puissance au service de votre récolte.</p>
<p>Delmas 33, près de l'Hôpital La Paix, Haïti</p>
<p>MonCash : 4782 71 34 | NatCash : 3369 99 16</p>
</footer>
</body>
</html>
"""


@app.route("/")
def home():
    con = db()
    products = con.execute("SELECT * FROM products ORDER BY id DESC LIMIT 6").fetchall()
    con.close()
    return page("""
    <section class="hero">
      <h1>JAMES BUSINESS</h1>
      <p>La puissance au service de votre récolte.</p>
      <p>Moulins, moteurs, pièces et accessoires.</p>
      <a class="btn" href="/products">Découvrir nos produits</a>
    </section>
    <div class="container">
      <h2>Nos produits</h2>
      <div class="grid">
      {% for p in products %}
        <div class="card">
          {% if p.image %}<img src="/static/uploads/{{ p.image }}">{% endif %}
          <h3>{{ p.name }}</h3>
          <p>{{ p.description }}</p>
          <p class="price">{% if p.price > 0 %}{{ "%.2f"|format(p.price) }} GDS{% else %}Prix sur demande{% endif %}</p>
          <a class="btn" href="/add-to-cart/{{ p.id }}">Ajouter au panier</a>
        </div>
      {% endfor %}
      </div>
    </div>
    """, products=products)


@app.route("/products")
def products():
    con = db()
    items = con.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    con.close()
    return page("""
    <div class="container">
      <h1>Nos produits</h1>
      <div class="grid">
      {% for p in items %}
        <div class="card">
          {% if p.image %}<img src="/static/uploads/{{ p.image }}">{% endif %}
          <h3>{{ p.name }}</h3>
          <p>{{ p.description }}</p>
          <p class="price">{% if p.price > 0 %}{{ "%.2f"|format(p.price) }} GDS{% else %}Prix sur demande{% endif %}</p>
          <a class="btn" href="/add-to-cart/{{ p.id }}">Ajouter au panier</a>
        </div>
      {% endfor %}
      </div>
    </div>
    """, items=items)


@app.route("/add-to-cart/<int:product_id>")
def add_to_cart(product_id):
    con = db()
    product = con.execute(
        "SELECT id FROM products WHERE id=?", (product_id,)
    ).fetchone()
    con.close()
    if product:
        cart = session.get("cart", {})
        key = str(product_id)
        cart[key] = cart.get(key, 0) + 1
        session["cart"] = cart
        flash("Produit ajouté au panier.")
    return redirect(url_for("cart"))


@app.route("/remove-from-cart/<int:product_id>")
def remove_from_cart(product_id):
    cart = session.get("cart", {})
    cart.pop(str(product_id), None)
    session["cart"] = cart
    return redirect(url_for("cart"))


@app.route("/cart")
def cart():
    cart_items = []
    total = 0
    con = db()
    for key, quantity in session.get("cart", {}).items():
        p = con.execute("SELECT * FROM products WHERE id=?", (int(key),)).fetchone()
        if p:
            subtotal = p["price"] * quantity
            total += subtotal
            cart_items.append({
                "product": p,
                "quantity": quantity,
                "subtotal": subtotal
            })
    con.close()
    return page("""
    <div class="container">
      <h1>Mon panier</h1>
      {% if items %}
        {% for item in items %}
          <div class="card">
            <h3>{{ item.product.name }}</h3>
            <p>Quantité : {{ item.quantity }}</p>
            <p>Sous-total : {{ "%.2f"|format(item.subtotal) }} GDS</p>
            <a class="btn" href="/remove-from-cart/{{ item.product.id }}">Retirer</a>
          </div>
        {% endfor %}
        <h2>Total : {{ "%.2f"|format(total) }} GDS</h2>
        <a class="btn" href="/checkout">Passer la commande</a>
      {% else %}
        <p>Votre panier est vide.</p>
        <a class="btn" href="/products">Voir les produits</a>
      {% endif %}
    </div>
    """, items=cart_items, total=total)


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if request.method == "POST":
        name = request.form.get("customer", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        payment = request.form.get("payment", "")
        reference = request.form.get("reference", "").strip()

        if not name or not phone or not address or payment not in ("MonCash", "NatCash"):
            flash("Remplissez correctement tous les champs.")
            return redirect(url_for("checkout"))

        cart = session.get("cart", {})
        if not cart:
            return redirect(url_for("cart"))

        con = db()
        details = []
        total = 0
        for key, quantity in cart.items():
            p = con.execute("SELECT * FROM products WHERE id=?", (int(key),)).fetchone()
            if p:
                details.append(f"{p['name']} x {quantity}")
                total += p["price"] * quantity

        con.execute("""
            INSERT INTO orders(customer, phone, address, items, total, payment, reference)
            VALUES(?,?,?,?,?,?,?)
        """, (name, phone, address, ", ".join(details), total, payment, reference))
        con.commit()
        con.close()
        session["cart"] = {}
        return page("""
        <div class="container">
          <h1>Commande reçue !</h1>
          <p>Merci pour votre commande. Notre équipe vous contactera pour confirmer les détails.</p>
          <p>Le paiement sera vérifié manuellement par notre équipe.</p>
          <a class="btn" href="/">Retour à l'accueil</a>
        </div>
        """)

    return page("""
    <div class="container">
      <h1>Finaliser ma commande</h1>
      <form method="POST">
        <input type="hidden" name="csrf" value="{{ token }}">
        <label>Nom complet</label>
        <input name="customer" required>
        <label>Téléphone</label>
        <input name="phone" required>
        <label>Adresse de livraison</label>
        <textarea name="address" required></textarea>
        <label>Moyen de paiement</label>
        <select name="payment" required>
          <option value="MonCash">MonCash</option>
          <option value="NatCash">NatCash</option>
        </select>
        <p>MonCash : 4782 71 34</p>
        <p>NatCash : 3369 99 16</p>
        <p>Nom du titulaire : Septembre Jameson</p>
        <label>Référence de paiement (si déjà payé)</label>
        <input name="reference">
        <button type="submit">Envoyer ma commande</button>
      </form>
    </div>
    """, token=csrf_token())


@app.route("/team")
def team():
    con = db()
    members = con.execute("SELECT * FROM team ORDER BY id DESC").fetchall()
    con.close()
    return page("""
    <div class="container">
      <h1>Notre équipe</h1>
      <div class="grid">
      {% for person in members %}
        <div class="card">
          {% if person.image %}<img src="/static/uploads/{{ person.image }}">{% endif %}
          <h3>{{ person.name }}</h3>
          <p>{{ person.role }}</p>
          {% if admin %}
            <form method="POST" action="/team/delete/{{ person.id }}">
              <input type="hidden" name="csrf" value="{{ token }}">
              <button type="submit">Supprimer la photo</button>
            </form>
          {% endif %}
        </div>
      {% endfor %}
      </div>
    </div>
    """, members=members, admin=session.get("admin"), token=csrf_token())


@app.route("/contact")
def contact():
    return page("""
    <div class="container">
      <h1>Contactez-nous</h1>
      <p><b>Adresse :</b> Delmas 33, près de l'Hôpital La Paix, Haïti.</p>
      <p><b>MonCash :</b> 4782 71 34</p>
      <p><b>NatCash :</b> 3369 99 16</p>
      <p><b>Titulaire :</b> Septembre Jameson</p>
      <a class="btn" href="https://wa.me/50947827134">Nous contacter sur WhatsApp</a>
    </div>
    """)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if secrets.compare_digest(password, ADMIN_PASSWORD):
            session.clear()
            session["admin"] = True
            csrf_token()
            return redirect(url_for("admin"))
        flash("Mot de passe incorrect.")
    return page("""
    <div class="container">
      <h1>Connexion administrateur</h1>
      <form method="POST">
        <input type="hidden" name="csrf" value="{{ token }}">
        <label>Mot de passe</label>
        <input type="password" name="password" required>
        <button type="submit">Se connecter</button>
      </form>
    </div>
    """, token=csrf_token())


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin():
    con = db()
    products = con.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    orders = con.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    con.close()
    return page("""
    <div class="container">
      <h1>Tableau de bord</h1>
      <p><a class="btn" href="/admin/product/new">Ajouter un produit</a>
      <a class="btn" href="/admin/team/new">Ajouter une photo équipe</a>
      <a class="btn" href="/logout">Déconnexion</a></p>

      <h2>Produits</h2>
      {% for p in products %}
        <div class="card">
          <h3>{{ p.name }}</h3>
          <p>{{ p.description }}</p>
          <p>{{ p.price }} GDS</p>
          <a class="btn" href="/admin/product/edit/{{ p.id }}">Modifier</a>
          <form method="POST" action="/admin/product/delete/{{ p.id }}">
            <input type="hidden" name="csrf" value="{{ token }}">
            <button type="submit">Supprimer</button>
          </form>
        </div>
      {% endfor %}

      <h2>Commandes</h2>
      {% for o in orders %}
        <div class="card">
          <h3>Commande #{{ o.id }} — {{ o.customer }}</h3>
          <p>Téléphone : {{ o.phone }}</p>
          <p>Adresse : {{ o.address }}</p>
          <p>Produits : {{ o.items }}</p>
          <p>Total : {{ o.total }} GDS</p>
          <p>Paiement : {{ o.payment }} | Référence : {{ o.reference }}</p>
          <p>Statut : {{ o.status }}</p>
          <form method="POST" action="/admin/order/{{ o.id }}">
            <input type="hidden" name="csrf" value="{{ token }}">
            <select name="status">
              <option>En attente</option>
              <option>Paiement vérifié</option>
              <option>En préparation</option>
              <option>Expédiée</option>
              <option>Livrée</option>
              <option>Annulée</option>
            </select>
            <button type="submit">Mettre à jour</button>
          </form>
        </div>
      {% endfor %}
    </div>
    """, products=products, orders=orders, token=csrf_token())


@app.route("/admin/product/new", methods=["GET", "POST"])
@admin_required
def new_product():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        try:
            price = float(request.form.get("price", "0"))
            if price < 0:
                raise ValueError()
        except ValueError:
            flash("Prix invalide.")
            return redirect(url_for("new_product"))

        image = save_image(request.files.get("image"))
        if name:
            con = db()
            con.execute(
                "INSERT INTO products(name, description, price, image) VALUES(?,?,?,?)",
                (name, description, price, image)
            )
            con.commit()
            con.close()
        return redirect(url_for("admin"))

    return page("""
    <div class="container">
      <h1>Ajouter un produit</h1>
      <form method="POST" enctype="multipart/form-data">
        <input type="hidden" name="csrf" value="{{ token }}">
        <label>Nom du produit</label><input name="name" required>
        <label>Description</label><textarea name="description"></textarea>
        <label>Prix en GDS (mettre 0 si prix sur demande)</label>
        <input type="number" step="0.01" min="0" name="price" required>
        <label>Photo</label><input type="file" name="image" accept="image/*">
        <button type="submit">Enregistrer</button>
      </form>
    </div>
    """, token=csrf_token())


@app.route("/admin/product/edit/<int:product_id>", methods=["GET", "POST"])
@admin_required
def edit_product(product_id):
    con = db()
    p = con.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if not p:
        con.close()
        return "Produit introuvable", 404

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        try:
            price = float(request.form.get("price", "0"))
            if price < 0:
                raise ValueError()
        except ValueError:
            con.close()
            return "Prix invalide", 400

        image = save_image(request.files.get("image")) or p["image"]
        con.execute("""
            UPDATE products SET name=?, description=?, price=?, image=? WHERE id=?
        """, (name, description, price, image, product_id))
        con.commit()
        con.close()
        return redirect(url_for("admin"))

    con.close()
    return page("""
    <div class="container">
      <h1>Modifier le produit</h1>
      <form method="POST" enctype="multipart/form-data">
        <input type="hidden" name="csrf" value="{{ token }}">
        <label>Nom</label><input name="name" value="{{ p.name }}" required>
        <label>Description</label><textarea name="description">{{ p.description }}</textarea>
        <label>Prix</label><input type="number" step="0.01" min="0" name="price" value="{{ p.price }}" required>
        <label>Nouvelle photo (facultatif)</label><input type="file" name="image" accept="image/*">
        <button type="submit">Enregistrer les modifications</button>
      </form>
    </div>
    """, p=p, token=csrf_token())


@app.route("/admin/product/delete/<int:product_id>", methods=["POST"])
@admin_required
def delete_product(product_id):
    con = db()
    con.execute("DELETE FROM products WHERE id=?", (product_id,))
    con.commit()
    con.close()
    return redirect(url_for("admin"))


@app.route("/admin/order/<int:order_id>", methods=["POST"])
@admin_required
def update_order(order_id):
    allowed = [
        "En attente", "Paiement vérifié", "En préparation",
        "Expédiée", "Livrée", "Annulée"
    ]
    status = request.form.get("status")
    if status in allowed:
        con = db()
        con.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
        con.commit()
        con.close()
    return redirect(url_for("admin"))


@app.route("/admin/team/new", methods=["GET", "POST"])
@admin_required
def new_team():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        role = request.form.get("role", "").strip()
        image = save_image(request.files.get("image"))
        if name:
            con = db()
            con.execute(
                "INSERT INTO team(name, role, image) VALUES(?,?,?)",
                (name, role, image)
            )
            con.commit()
            con.close()
        return redirect(url_for("team"))

    return page("""
    <div class="container">
      <h1>Ajouter une personne à l'équipe</h1>
      <form method="POST" enctype="multipart/form-data">
        <input type="hidden" name="csrf" value="{{ token }}">
        <label>Nom</label><input name="name" required>
        <label>Fonction</label><input name="role">
        <label>Photo</label><input type="file" name="image" accept="image/*" required>
        <button type="submit">Ajouter</button>
      </form>
    </div>
    """, token=csrf_token())


@app.route("/team/delete/<int:person_id>", methods=["POST"])
@admin_required
def delete_team(person_id):
    con = db()
    person = con.execute("SELECT image FROM team WHERE id=?", (person_id,)).fetchone()
    if person:
        con.execute("DELETE FROM team WHERE id=?", (person_id,))
        con.commit()
        if person["image"]:
            path = os.path.join(UPLOAD_FOLDER, person["image"])
            if os.path.exists(path):
                os.remove(path)
    con.close()
    return redirect(url_for("team"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
