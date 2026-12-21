import os
import json
import sqlite3
import secrets
import io
import zipfile
import tempfile
import shutil
import hmac
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from functools import wraps
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlparse

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, abort, send_file
)
from flask.sessions import SecureCookieSessionInterface
from markupsafe import Markup
from flask_wtf.csrf import CSRFProtect, CSRFError
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from migrations.postgres_compat import integrity_error_types, validate_database_backend
from migrations.postgres_backup import export_postgres_backup, restore_postgres_backup
from migrations.supabase_storage_restore import restore_supabase_storage_from_zip
from migrations.private_payment_storage import (
    PRIVATE_MARKER, download_private_payment_proof, upload_private_payment_proof,
)
from migrations.backup_encryption import (
    MAGIC as ENCRYPTED_BACKUP_MAGIC, BackupEncryptionError,
    decrypt_backup_payload, encrypt_backup_payload,
)

ROOT = Path(__file__).resolve().parent
DB_PATH = os.environ.get("DATABASE_PATH", str(ROOT / "james_business.db"))
DB_BACKEND = validate_database_backend(os.environ.get("DB_BACKEND", "sqlite"))
UPLOAD_DIR = Path(os.environ.get("UPLOAD_FOLDER", str(ROOT / "static" / "uploads")))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED = {"jpg", "jpeg", "png", "webp"}
ALLOWED_VIDEO = {"mp4", "webm", "mov", "m4v"}

app = Flask(__name__)


class RoleScopedSessionInterface(SecureCookieSessionInterface):
    """Keep co-director authentication separate from owner/admin authentication."""

    def get_cookie_name(self, app):
        if request.path.startswith("/ko-direktris"):
            return "james_business_codirector_session"
        if request.path.startswith("/anplwaye") or request.path.startswith("/responsab"):
            return "james_business_staff_session"
        return super().get_cookie_name(app)

    def get_cookie_path(self, app):
        if request.path.startswith("/ko-direktris"):
            # Keep the co-director session available on public pages so she can
            # return to her private workspace without signing in again.
            return "/"
        if request.path.startswith("/anplwaye") or request.path.startswith("/responsab"):
            return "/"
        return super().get_cookie_path(app)


app.session_interface = RoleScopedSessionInterface()
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    MAX_CONTENT_LENGTH=150 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
CSRFProtect(app)


@app.after_request
def prevent_private_page_caching(response):
    # Admin and authentication pages must never be restored from browser cache
    # after logout; every return to /admin must pass through admin_required.
    if request.path == "/admin" or request.path.startswith("/admin/") or request.path in ("/login", "/logout"):
        response.headers["Cache-Control"] = "private, no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        response.headers["Vary"] = "Cookie"
    return response


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    # Admin form tokens can expire while the admin page stays open on a phone.
    # Give the administrator a clear recovery path instead of a silent HTTP 400.
    if request.path.startswith("/admin"):
        flash("Sesyon administrasyon an ekspire oswa fòm nan pa ajou. Rafrechi paj Admin lan, konekte ankò si sa nesesè, epi rekòmanse aksyon an.", "error")
        return redirect(url_for("admin"))
    return "Demann lan pa valab. Rafrechi paj la epi eseye ankò.", 400
_rate_limit_storage_uri = os.environ.get("RATELIMIT_STORAGE_URI", "memory://").strip() or "memory://"
limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri=_rate_limit_storage_uri,
    strategy="fixed-window",
    default_limits=["200 per day", "50 per hour"],
)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
AUTH_SESSION_VERSION = "2026-12-21-require-code1"


LANGUAGES = ("ht", "fr", "en", "es")
TRANSLATIONS = {
 "ht": {
   "processing_order": "KÒMAND LAN AP VOYE…",
   "please_wait_order": "Tanpri tann pandan n ap anrejistre kòmand ou a.",
  "gallery_title":"Galri Foto","gallery_intro":"Foto pwodwi ak ekipman ki disponib nan boutik nou an.","view_product":"Gade detay pwodwi a →","no_gallery":"Poko gen foto pwodwi. Foto yo ap parèt isit la lè administratè a ajoute yo.","team_title":"Ekip nou","team_intro":"Yon ekip ki la pou akonpaye w, reponn kesyon w epi ede w jwenn pwodwi ki koresponn ak bezwen w.","team_empty":"N ap prezante manm ekip nou yo isit la.","commitment":"Angajman nou","commitment_p1":"JAMES BUSINESS konsantre sou ekipman pou moulen ak solisyon ki ede kliyan travay pwodwi agrikòl ak lòt pwodwi sèk.","commitment_p2":"Nou la pou ede w jwenn enfòmasyon sou pwodwi yo, chwazi ekipman ki koresponn ak bezwen w, epi jwenn sipò pou kòmann ou.","talk_to_us":"Pale ak nou →",
  "home":"Akèy","shop":"Boutik","gallery":"Galri Foto","team":"Ekip Nou","contact":"Kontak","admin":"Admin","logout":"Soti",
  "payments":"Plizyè metòd peman","contact_us":"Kontakte nou","rights":"Tout dwa rezève.",
  "hero_title":"Tout sa w bezwen, yon sèl kote.","discover":"Dekouvri pwodwi yo →",
  "quality":"Kalite","solid":"Ekipman solid","performance":"Pèfòmans","efficient":"Travay efikas",
  "trust":"Konfyans","tracking":"Swivi kòmann","agri":"Ekipman agrikòl","delivery":"Sèvis livrezon",
  "support":"Sipò kliyan","mills":"Moulen nou yo","choose":"Chwazi ekipman ki koresponn ak bezwen ou.",
  "our_products":"PWODWI NOU YO","order_now":"Kòmande kounye a","ask":"Sou demann","no_products":"Pa gen pwodwi pou montre kounye a.",
  "need_help":"BEZWEN ÈD?","find_equipment":"Ann jwenn bon ekipman pou aktivite w.",
  "contact_team":"Kontakte ekip JAMES BUSINESS pou plis enfòmasyon sou pwodwi yo.",
  "whatsapp":"Pale sou WhatsApp ↗","back_home":"Retounen nan akèy","place_order":"Fè kòmann ou",
  "fullname":"Non konplè","your_name":"Non ou","phone":"Nimewo telefòn","your_phone":"Telefòn ou",
  "address":"Adrès livrezon","delivery_where":"Ki kote pou livre pwodwi a?","quantity":"Kantite",
  "payment_method":"Mwayen peman","choose_payment":"Chwazi peman","account":"Non kont",
  "reference":"Referans tranzaksyon","reference_hint":"Antre nimewo referans lan","send_order":"Voye kòmann mwen",
  "admin_space":"Espas Administratè","admin_intro":"Antre modpas ou pou jere JAMES BUSINESS.",
  "admin_password":"Modpas administratè","enter_password":"Antre modpas ou","login":"Konekte",
  "menu":"Meni","open_menu":"Louvri meni"
 },
 "fr": {
   "processing_order": "ENVOI DE LA COMMANDE…",
   "please_wait_order": "Veuillez patienter pendant l’enregistrement de votre commande.",
  "gallery_title":"Galerie photos","gallery_intro":"Photos des produits et équipements disponibles dans notre boutique.","view_product":"Voir les détails du produit →","no_gallery":"Aucune photo pour le moment. Les photos apparaîtront ici lorsque l’administrateur en ajoutera.","team_title":"Notre équipe","team_intro":"Une équipe à votre écoute pour vous accompagner, répondre à vos questions et vous aider à trouver les produits adaptés à vos besoins.","team_empty":"Les membres de notre équipe seront présentés ici.","commitment":"Notre engagement","commitment_p1":"JAMES BUSINESS se concentre sur les équipements de broyage et les solutions qui aident ses clients à transformer des produits agricoles et d’autres produits secs.","commitment_p2":"Nous vous aidons à obtenir des informations sur nos produits, à choisir l’équipement adapté à vos besoins et à suivre votre commande.","talk_to_us":"Parlez avec nous →",
  "home":"Accueil","shop":"Boutique","gallery":"Galerie photos","team":"Notre équipe","contact":"Contact","admin":"Administration","logout":"Déconnexion",
  "payments":"Plusieurs moyens de paiement","contact_us":"Contactez-nous","rights":"Tous droits réservés.",
  "hero_title":"Tout ce qu’il vous faut, au même endroit.","discover":"Découvrir les produits →",
  "quality":"Qualité","solid":"Équipement solide","performance":"Performance","efficient":"Travail efficace",
  "trust":"Confiance","tracking":"Suivi des commandes","agri":"Équipement agricole","delivery":"Service de livraison",
  "support":"Assistance client","mills":"Nos moulins","choose":"Choisissez l’équipement adapté à vos besoins.",
  "our_products":"NOS PRODUITS","order_now":"Commander maintenant","ask":"Sur demande","no_products":"Aucun produit à afficher pour le moment.",
  "need_help":"BESOIN D’AIDE ?","find_equipment":"Trouvons le bon équipement pour votre activité.",
  "contact_team":"Contactez l’équipe JAMES BUSINESS pour plus d’informations sur nos produits.",
  "whatsapp":"Discuter sur WhatsApp ↗","back_home":"Retour à l’accueil","place_order":"Passer votre commande",
  "fullname":"Nom complet","your_name":"Votre nom","phone":"Numéro de téléphone","your_phone":"Votre téléphone",
  "address":"Adresse de livraison","delivery_where":"Où faut-il livrer le produit ?","quantity":"Quantité",
  "payment_method":"Mode de paiement","choose_payment":"Choisir un mode de paiement","account":"Titulaire du compte",
  "reference":"Référence de transaction","reference_hint":"Saisissez le numéro de référence","send_order":"Envoyer ma commande",
  "admin_space":"Espace administrateur","admin_intro":"Saisissez votre mot de passe pour gérer JAMES BUSINESS.",
  "admin_password":"Mot de passe administrateur","enter_password":"Saisissez votre mot de passe","login":"Se connecter",
  "menu":"Menu","open_menu":"Ouvrir le menu"
 },
 "en": {
   "processing_order": "SUBMITTING ORDER…",
   "please_wait_order": "Please wait while we save your order.",
  "gallery_title":"Photo Gallery","gallery_intro":"Photos of products and equipment available in our store.","view_product":"View product details →","no_gallery":"There are no product photos yet. Photos will appear here when the administrator adds them.","team_title":"Our Team","team_intro":"A team ready to support you, answer your questions, and help you find products that meet your needs.","team_empty":"Our team members will be introduced here.","commitment":"Our Commitment","commitment_p1":"JAMES BUSINESS focuses on milling equipment and solutions that help customers process agricultural and other dry products.","commitment_p2":"We are here to provide product information, help you choose suitable equipment, and support your order.","talk_to_us":"Talk to us →",
  "home":"Home","shop":"Shop","gallery":"Photo gallery","team":"Our team","contact":"Contact","admin":"Administration","logout":"Log out",
  "payments":"Multiple payment methods","contact_us":"Contact us","rights":"All rights reserved.",
  "hero_title":"Everything you need, all in one place.","discover":"Discover our products →",
  "quality":"Quality","solid":"Durable equipment","performance":"Performance","efficient":"Efficient work",
  "trust":"Trust","tracking":"Order tracking","agri":"Agricultural equipment","delivery":"Delivery service",
  "support":"Customer support","mills":"Our mills","choose":"Choose the equipment that fits your needs.",
  "our_products":"OUR PRODUCTS","order_now":"Order now","ask":"On request","no_products":"No products to display right now.",
  "need_help":"NEED HELP?","find_equipment":"Let's find the right equipment for your work.",
  "contact_team":"Contact the JAMES BUSINESS team for more information about our products.",
  "whatsapp":"Chat on WhatsApp ↗","back_home":"Back to home","place_order":"Place your order",
  "fullname":"Full name","your_name":"Your name","phone":"Phone number","your_phone":"Your phone",
  "address":"Delivery address","delivery_where":"Where should we deliver the product?","quantity":"Quantity",
  "payment_method":"Payment method","choose_payment":"Choose payment","account":"Account holder",
  "reference":"Transaction reference","reference_hint":"Enter the reference number","send_order":"Send my order",
  "admin_space":"Administrator area","admin_intro":"Enter your password to manage JAMES BUSINESS.",
  "admin_password":"Administrator password","enter_password":"Enter your password","login":"Log in",
  "menu":"Menu","open_menu":"Open menu"
 },
 "es": {
   "processing_order": "ENVIANDO PEDIDO…",
   "please_wait_order": "Espere mientras registramos su pedido.",
  "gallery_title":"Galería de fotos","gallery_intro":"Fotos de los productos y equipos disponibles en nuestra tienda.","view_product":"Ver detalles del producto →","no_gallery":"Todavía no hay fotos de productos. Aparecerán aquí cuando el administrador las añada.","team_title":"Nuestro equipo","team_intro":"Un equipo dispuesto a acompañarle, responder sus preguntas y ayudarle a encontrar los productos adecuados para sus necesidades.","team_empty":"Aquí presentaremos a los miembros de nuestro equipo.","commitment":"Nuestro compromiso","commitment_p1":"JAMES BUSINESS se especializa en equipos de molienda y soluciones para procesar productos agrícolas y otros productos secos.","commitment_p2":"Estamos aquí para ofrecer información sobre los productos, ayudarle a elegir el equipo adecuado y apoyar su pedido.","talk_to_us":"Hable con nosotros →",
  "home":"Inicio","shop":"Tienda","gallery":"Galería de fotos","team":"Nuestro equipo","contact":"Contacto","admin":"Administración","logout":"Cerrar sesión",
  "payments":"Varios métodos de pago","contact_us":"Contáctenos","rights":"Todos los derechos reservados.",
  "hero_title":"Todo lo que necesita, en un solo lugar.","discover":"Descubrir productos →",
  "quality":"Calidad","solid":"Equipo resistente","performance":"Rendimiento","efficient":"Trabajo eficiente",
  "trust":"Confianza","tracking":"Seguimiento de pedidos","agri":"Equipo agrícola","delivery":"Servicio de entrega",
  "support":"Atención al cliente","mills":"Nuestros molinos","choose":"Elija el equipo que se adapte a sus necesidades.",
  "our_products":"NUESTROS PRODUCTOS","order_now":"Pedir ahora","ask":"A consultar","no_products":"No hay productos para mostrar por ahora.",
  "need_help":"¿NECESITA AYUDA?","find_equipment":"Busquemos el equipo adecuado para su actividad.",
  "contact_team":"Contacte al equipo de JAMES BUSINESS para más información sobre nuestros productos.",
  "whatsapp":"Hablar por WhatsApp ↗","back_home":"Volver al inicio","place_order":"Realizar su pedido",
  "fullname":"Nombre completo","your_name":"Su nombre","phone":"Número de teléfono","your_phone":"Su teléfono",
  "address":"Dirección de entrega","delivery_where":"¿Dónde debemos entregar el producto?","quantity":"Cantidad",
  "payment_method":"Método de pago","choose_payment":"Elegir pago","account":"Titular de la cuenta",
  "reference":"Referencia de transacción","reference_hint":"Introduzca el número de referencia","send_order":"Enviar mi pedido",
  "admin_space":"Área de administración","admin_intro":"Introduzca su contraseña para gestionar JAMES BUSINESS.",
  "admin_password":"Contraseña de administrador","enter_password":"Introduzca su contraseña","login":"Iniciar sesión",
  "menu":"Menú","open_menu":"Abrir menú"
 }
}


EXTRA_TRANSLATIONS = {
 "ht": {
  "tracking":"Swivi kòmann","cart":"Panye","special_gallery":"Galri espesyal","account_label":"Kont",
  "hero_intro":"Dekouvri yon varyete pwodwi pou lakay ou, biznis ou ak aktivite pwofesyonèl ou. Nou la pou ede w jwenn sa w bezwen.",
  "discover_products":"Dekouvri pwodwi yo","talk_team":"Pale ak ekip nou an","durable":"Solid","durable_equipment":"Ekipman dirab",
  "performance_work":"Travay efikas","customer_service":"Sèvis kliyan","easy_choice":"Sa w bezwen, pi fasil","quality_choice_service":"Kalite · Chwa · Sèvis",
  "large_selection":"Gwo chwa pwodwi","delivery_service":"Sèvis livrezon","customer_support":"Sipò kliyan",
  "selection":"SELEKSYON JAMES BUSINESS","our_products_title":"Pwodwi nou yo","products_intro":"Gade pwodwi ki disponib yo, konpare detay yo epi chwazi sa ki bon pou bezwen w.",
  "all_products":"Tout pwodwi yo","photo_gallery":"Galri foto","see_products":"Gade pwodwi ak ekipman nou yo.","see_gallery":"Gade galri a",
  "our_team":"Ekip nou","meet_team":"Rankontre moun k ap sèvi kliyan nou yo.","learn_more":"Aprann plis",
  "special_gallery_desc":"Foto, omaj, anivèsè ak bèl souvni.","see_memories":"Gade souvni yo","contact_title":"Kontakte nou",
  "ask_details":"Poze kesyon oswa mande plis detay.","talk_with_us":"Pale avèk nou","people_behind":"MOUN KI DÈYÈ SÈVIS LA",
  "managers_team":"Jesyonè ak ekip nou","team_people_desc":"Men kèk moun k ap travay pou sèvi kliyan nou yo.",
  "see_all_team":"Wè tout ekip la","contact_us_button":"Kontakte nou","shop_title":"Boutik nou","shop_intro":"Dekouvri tout pwodwi ki disponib yo. Chwazi yon atik pou wè detay li oswa pase kòmann.",
  "search_product":"Chèche pwodwi","search_placeholder":"Ekri non oswa detay pwodwi a...","filter_category":"Filtre pa kategori",
  "all_categories":"Tout kategori yo","search":"Chèche","clear_filter":"Efase filtè","search_results":"Rezilta rechèch la:","products_count":"pwodwi",
  "available_products":"PWODWI DISPONIB","quantity":"Kantite","add_cart":"Ajoute nan panye",
  "back_shop":"Retounen nan boutik la","product_label":"PWODWI","ask_price":"Pri sou demann",
  "more_info":"Ou bezwen plis enfòmasyon? Kontakte ekip nou an anvan ou pase kòmann.","contact_team_link":"Kontakte nou",
  "contact_page_title":"Kontakte JAMES BUSINESS","contact_intro":"Ekri nou oswa kontakte nou dirèkteman pou kesyon sou pwodwi, kòmann ak peman.",
  "here_to_help":"Nou la pou ede w.","contact_support":"Ekri nou sou WhatsApp oswa itilize enfòmasyon ki anba yo pou jwenn sipò sou pwodwi ak kòmann.",
  "phone_whatsapp":"Telefòn / WhatsApp","write_whatsapp":"Ekri nou sou WhatsApp","address_label":"Adrès","account_label":"Kont",
  "order_title":"Fè kòmann","displayed_price":"Pri ki afiche:","price_confirm":"Pri a ap konfime avèk ou.",
  "order_warning":"Voye demann ou an. Pa fè okenn peman anvan nou konfime pri final la avèk ou.",
  "whatsapp_different":"Nimewo WhatsApp (si diferan)","same_phone":"Menm nimewo ak telefòn mwen","color_question":"Ki koulè ou vle?",
  "proposed_price":"Ki pri total ou pwopoze pou kòmann lan? (GDS)","proposed_price_hint":"Ekri pri ou ta renmen peye",
  "payment_method_planned":"Metòd peman ou prevwa itilize","pay_after_confirmation":"M ap peye apre konfimasyon pri a",
  "cash_hand":"Lajan kach (m ap remèt lajan an dirèkteman)","payer_info":"Enfòmasyon moun ki voye peman an",
  "payer_info_note":"Chan sa yo obligatwa sèlman si ou chwazi MonCash oswa NatCash. Si w ap peye an likid nan men, ou pa bezwen ranpli yo ni bay prèv peman.",
  "payer_account_name":"Non moun ki sou kont MonCash/NatCash la","payer_phone":"Nimewo telefòn ki voye peman an",
  "payment_account":"Kont peman JAMES BUSINESS","account_names":"Non sou kont yo","payment_warning":"Pa voye lajan anvan ekip JAMES BUSINESS konfime pri final la ak enstriksyon peman yo.",
  "reference_optional":"Referans tranzaksyon (obligatwa pou MonCash/NatCash sèlman)","reference_number":"Nimewo referans tranzaksyon an",
  "customer_message":"Mesaj ou pou JAMES BUSINESS","optional_experience":"Kesyon opsyonèl sou eksperyans ou",
  "how_found":"Kijan ou te fè konnen JAMES BUSINESS?","choose_optional":"Chwazi (opsyonèl)","other":"Lòt",
  "rate_site":"Ki nòt ou bay sit JAMES BUSINESS la?","no_rating":"Pa bay nòt","testimonial":"Temwayaj ou (opsyonèl)",
  "testimonial_hint":"Ki sa ou panse de sèvis ak sit JAMES BUSINESS?","publish_testimonial":"Mwen dakò pou JAMES BUSINESS pibliye temwayaj mwen an.",
  "recommend":"Èske ou ta konseye yon lòt moun achte lakay nou?","no_answer":"Pa reponn (opsyonèl)",
  "payment_proof":"Foto prèv peman (obligatwa pou MonCash/NatCash; pa nesesè pou lajan kach oswa peman apre validasyon)",
  "proof_note":"JPG, PNG oswa WEBP; maksimòm 5 MB. Si ou chwazi MonCash/NatCash, mete resi tranzaksyon an. Pou lajan kach nan men oswa peman apre validasyon, kite chan sa a vid.",
  "send_order_request":"Voye demann kòmann","cart_title":"Panye mwen","cart_intro":"Verifye pwodwi ak kantite yo anvan ou voye demann kòmann ou.",
  "remove_product":"Retire pwodwi sa a","update_quantities":"Mete kantite yo ajou","continue_checkout":"Kontinye pou kòmande",
  "empty_cart":"Panye ou vid pou kounye a.","go_shop":"Ale nan boutik la","cart_checkout_title":"Voye kòmann panye ou",
  "selected_products":"Pwodwi ou chwazi yo","final_price_note":"Pri final la ap konfime avèk ou. Pa fè peman anvan ekip nou an konfime pri a.",
  "full_name":"Non konplè","delivery_address":"Adrès livrezon","cash_hand_short":"Lajan kach (nan men)",
  "payer_account":"Non moun ki sou kont peman an","payer_sender_phone":"Nimewo moun ki voye peman an",
  "order_message":"Mesaj oswa detay sou kòmann ou","tracking_title":"Swiv kòmann ou",
  "tracking_intro":"Antre nimewo kòmann ou ak telefòn ou te itilize lè ou te fè kòmann nan.",
  "order_number":"Nimewo kòmann","phone_used":"Telefòn ou te mete nan kòmann nan","verify_order":"Verifye kòmann mwen",
  "customer_service":"SÈVIS KLIYAN","order":"Kòmann","thanks":"Mèsi","latest_order_info":"Men dènye enfòmasyon sou kòmann ou.",
  "product":"Pwodwi","order_date":"Dat kòmann","order_status":"Eta kòmann","payment_status":"Eta peman",
  "contact_question":"Pou nenpòt kesyon, kontakte ekip JAMES BUSINESS sou WhatsApp.",
  "special_gallery_title":"Galri espesyal","special_gallery_intro":"Foto, moman enpòtan, omaj ak bèl reyalizasyon nou vle konsève.",
  "special_memories":"SOUVENI JAMES BUSINESS","no_special_photos":"Pa gen foto piblik nan galri sa a pou kounye a.",
  "no_photo_yet":"Poko gen foto pwodwi. Foto yo ap parèt isit la lè administratè a ajoute yo.",
  "brand_slogan":"L’INNOVATION, LE COMMERCE ET LE SERVICE AU CŒUR DE DEMAIN","footer_account":"Kont",
  "admin_area":"Espas Administratè"
 },
 "fr": {
  "tracking":"Suivi de commande","cart":"Panier","special_gallery":"Galerie spéciale","account_label":"Titulaire du compte",
  "hero_intro":"Découvrez une variété de produits pour votre maison, votre entreprise et vos activités professionnelles. Nous sommes là pour vous aider à trouver ce qu’il vous faut.",
  "discover_products":"Découvrir les produits","talk_team":"Parler à notre équipe","durable":"Robustesse","durable_equipment":"Équipement durable",
  "performance_work":"Travail efficace","customer_service":"Service client","easy_choice":"Tout ce qu’il vous faut, plus facilement","quality_choice_service":"Qualité · Choix · Service",
  "large_selection":"Un large choix de produits","delivery_service":"Service de livraison","customer_support":"Assistance client",
  "selection":"SÉLECTION JAMES BUSINESS","our_products_title":"Nos produits","products_intro":"Consultez les produits disponibles, comparez leurs caractéristiques et choisissez celui qui répond à vos besoins.",
  "all_products":"Tous les produits","photo_gallery":"Galerie photos","see_products":"Découvrez nos produits et équipements.","see_gallery":"Voir la galerie",
  "our_team":"Notre équipe","meet_team":"Rencontrez les personnes qui accompagnent nos clients.","learn_more":"En savoir plus",
  "special_gallery_desc":"Photos, hommages, anniversaires et beaux souvenirs.","see_memories":"Voir les souvenirs","contact_title":"Nous contacter",
  "ask_details":"Posez vos questions ou demandez plus de détails.","talk_with_us":"Parlons ensemble","people_behind":"LES PERSONNES À VOTRE SERVICE",
  "managers_team":"Notre direction et notre équipe","team_people_desc":"Voici quelques personnes qui travaillent pour vous servir.",
  "see_all_team":"Voir toute l’équipe","contact_us_button":"Nous contacter","shop_title":"Notre boutique","shop_intro":"Découvrez tous les produits disponibles. Choisissez un article pour consulter ses détails ou passer commande.",
  "search_product":"Rechercher un produit","search_placeholder":"Saisissez le nom ou les détails du produit…","filter_category":"Filtrer par catégorie",
  "all_categories":"Toutes les catégories","search":"Rechercher","clear_filter":"Effacer les filtres","search_results":"Résultats de recherche :","products_count":"produit(s)",
  "available_products":"PRODUIT DISPONIBLE","quantity":"Quantité","add_cart":"Ajouter au panier",
  "back_shop":"Retour à la boutique","product_label":"PRODUIT","ask_price":"Prix sur demande",
  "more_info":"Besoin de plus d’informations ? Contactez notre équipe avant de passer commande.","contact_team_link":"Nous contacter",
  "contact_page_title":"Contacter JAMES BUSINESS","contact_intro":"Écrivez-nous ou contactez-nous directement pour toute question concernant les produits, les commandes et les paiements.",
  "here_to_help":"Nous sommes là pour vous aider.","contact_support":"Écrivez-nous sur WhatsApp ou utilisez les coordonnées ci-dessous pour obtenir de l’aide concernant les produits et les commandes.",
  "phone_whatsapp":"Téléphone / WhatsApp","write_whatsapp":"Nous écrire sur WhatsApp","address_label":"Adresse","account_label":"Titulaire du compte",
  "order_title":"Passer commande","displayed_price":"Prix affiché :","price_confirm":"Le prix sera confirmé avec vous.",
  "order_warning":"Envoyez votre demande. N’effectuez aucun paiement avant que nous ayons confirmé le prix final avec vous.",
  "whatsapp_different":"Numéro WhatsApp (si différent)","same_phone":"Même numéro que mon téléphone","color_question":"Quelle couleur souhaitez-vous ?",
  "proposed_price":"Quel prix total proposez-vous pour cette commande ? (GDS)","proposed_price_hint":"Saisissez le prix que vous souhaitez payer",
  "payment_method_planned":"Mode de paiement envisagé","pay_after_confirmation":"Je paierai après confirmation du prix",
  "cash_hand":"Espèces (remise en main propre)","payer_info":"Informations sur la personne qui effectue le paiement",
  "payer_info_note":"Ces champs sont obligatoires uniquement si vous choisissez MonCash ou NatCash. Si vous payez en espèces, vous n’avez pas besoin de les remplir ni de fournir une preuve de paiement.",
  "payer_account_name":"Nom du titulaire du compte MonCash/NatCash","payer_phone":"Numéro de téléphone utilisé pour le paiement",
  "payment_account":"Compte de paiement JAMES BUSINESS","account_names":"Nom du titulaire","payment_warning":"N’envoyez pas d’argent avant que l’équipe JAMES BUSINESS ait confirmé le prix final et les instructions de paiement.",
  "reference_optional":"Référence de transaction (obligatoire uniquement pour MonCash/NatCash)","reference_number":"Numéro de référence de la transaction",
  "customer_message":"Votre message à JAMES BUSINESS","optional_experience":"Questions facultatives sur votre expérience",
  "how_found":"Comment avez-vous connu JAMES BUSINESS ?","choose_optional":"Choisir (facultatif)","other":"Autre",
  "rate_site":"Quelle note donnez-vous au site JAMES BUSINESS ?","no_rating":"Ne pas noter","testimonial":"Votre témoignage (facultatif)",
  "testimonial_hint":"Que pensez-vous du service et du site JAMES BUSINESS ?","publish_testimonial":"J’autorise JAMES BUSINESS à publier mon témoignage.",
  "recommend":"Recommanderiez-vous notre entreprise à quelqu’un ?","no_answer":"Sans réponse (facultatif)",
  "payment_proof":"Preuve de paiement (obligatoire pour MonCash/NatCash ; inutile pour les espèces ou le paiement après validation)",
  "proof_note":"JPG, PNG ou WEBP ; 5 Mo maximum. Si vous choisissez MonCash/NatCash, joignez le reçu de transaction. Pour les espèces ou le paiement après validation, laissez ce champ vide.",
  "send_order_request":"Envoyer la demande de commande","cart_title":"Mon panier","cart_intro":"Vérifiez les produits et les quantités avant d’envoyer votre demande de commande.",
  "remove_product":"Retirer ce produit","update_quantities":"Mettre à jour les quantités","continue_checkout":"Continuer vers la commande",
  "empty_cart":"Votre panier est vide pour le moment.","go_shop":"Aller à la boutique","cart_checkout_title":"Envoyer votre commande",
  "selected_products":"Produits sélectionnés","final_price_note":"Le prix final sera confirmé avec vous. N’effectuez aucun paiement avant la confirmation de notre équipe.",
  "full_name":"Nom complet","delivery_address":"Adresse de livraison","cash_hand_short":"Espèces (remise en main propre)",
  "payer_account":"Nom du titulaire du compte de paiement","payer_sender_phone":"Numéro de téléphone de l’expéditeur du paiement",
  "order_message":"Message ou précisions concernant votre commande","tracking_title":"Suivre ma commande",
  "tracking_intro":"Saisissez le numéro de commande et le téléphone utilisés lors de votre commande.",
  "order_number":"Numéro de commande","phone_used":"Téléphone utilisé pour la commande","verify_order":"Vérifier ma commande",
  "customer_service":"SERVICE CLIENT","order":"Commande","thanks":"Merci","latest_order_info":"Voici les dernières informations concernant votre commande.",
  "product":"Produit","order_date":"Date de commande","order_status":"Statut de la commande","payment_status":"Statut du paiement",
  "contact_question":"Pour toute question, contactez l’équipe JAMES BUSINESS sur WhatsApp.",
  "special_gallery_title":"Galerie spéciale","special_gallery_intro":"Photos, moments importants, hommages et belles réalisations que nous souhaitons conserver.",
  "special_memories":"SOUVENIRS JAMES BUSINESS","no_special_photos":"Aucune photo publique dans cette galerie pour le moment.",
  "no_photo_yet":"Aucune photo de produit pour le moment. Elles apparaîtront ici lorsque l’administrateur en ajoutera.",
  "brand_slogan":"L’INNOVATION, LE COMMERCE ET LE SERVICE AU CŒUR DE DEMAIN","footer_account":"Titulaire du compte",
  "admin_area":"Espace administrateur"
 }
}



MORE_TRANSLATIONS = {
 "ht": {
  "employee_space":"Espas anplwaye","employee_login":"Koneksyon anplwaye","employee_login_intro":"Antre non itilizatè ak modpas pèsonèl ou pou ouvri espas travay ou.",
  "username":"Non itilizatè","employee_username":"Non itilizatè anplwaye ou","admin_username":"Non itilizatè administratè",
  "receipt_title":"RESI LIVREZON","customer_name":"Non kliyan","delivery_date":"Dat livrezon","payment_method_label":"Metòd peman",
  "payment_verified":"Pwodwi a livre — peman verifye.","thank_you_trust":"Mèsi paske ou fè JAMES BUSINESS konfyans!",
  "print_save":"Enprime / Sove PDF","send_receipt":"Voye resi sou WhatsApp",
  "receipt_unavailable":"Resi a poko disponib","receipt_pending_note":"Kòmann sa a dwe make Livre, epi peman an dwe make Verifye avèk pri final la anrejistre.",
  "contact_help":"Tanpri kontakte JAMES BUSINESS si ou bezwen èd.","back_to_site":"Retounen sou sit la",
  "order_id_phone_error":"Antre nimewo kòmann lan ak telefòn ou kòrèkteman.",
  "order_not_found":"Nou pa jwenn kòmann sa a ak enfòmasyon ou bay yo."
 },
 "fr": {
  "employee_space":"Espace employé","employee_login":"Connexion des employés","employee_login_intro":"Saisissez votre nom d’utilisateur et votre mot de passe personnel pour accéder à votre espace de travail.",
  "username":"Nom d’utilisateur","employee_username":"Nom d’utilisateur de l’employé","admin_username":"Nom d’utilisateur administrateur",
  "receipt_title":"REÇU DE LIVRAISON","customer_name":"Nom du client","delivery_date":"Date de livraison","payment_method_label":"Mode de paiement",
  "payment_verified":"Produit livré — paiement vérifié.","thank_you_trust":"Merci de faire confiance à JAMES BUSINESS !",
  "print_save":"Imprimer / Enregistrer en PDF","send_receipt":"Envoyer le reçu sur WhatsApp",
  "receipt_unavailable":"Reçu non disponible pour le moment","receipt_pending_note":"Cette commande doit être marquée comme Livrée, le paiement comme Vérifié et le prix final doit être enregistré.",
  "contact_help":"Veuillez contacter JAMES BUSINESS si vous avez besoin d’aide.","back_to_site":"Retour au site",
  "order_id_phone_error":"Veuillez saisir correctement le numéro de commande et votre téléphone.",
  "order_not_found":"Aucune commande ne correspond aux informations fournies."
 }
}



FINAL_TRANSLATIONS = {
 "ht": {
  "delivery_locality": "Lokalite",
  "locality_hint": "Egzanp: Delmas 33",
  "precise_address": "Adrès presi pou livrezon",
  "precise_address_hint": "Ri, nimewo kay oswa pwen referans",
  "confirm_order": "KONFIME KÒMAND MWEN",
  "pickup_or_delivery": "Kijan ou vle resevwa kòmand lan?",
  "pickup_local": "M ap pran li nan lokal JAMES BUSINESS la",
  "home_delivery": "Mwen bezwen livrezon lakay",
  "pickup_note": "Ou chwazi pran kòmand lan nan lokal la. Ou pa bezwen antre adrès livrezon.",
  "metadata_description":"JAMES BUSINESS — Tout kalite pwodwi ak sèvis pou lakay ou ak biznis ou.",
  "brand_slogan":"Inovasyon, komès ak sèvis nan kè demen.",
  "products_services":"PWODWI AK SÈVIS","performance_label":"Pèfòmans","trust_label":"Konfyans","store_label":"BOUTIK JAMES BUSINESS",
  "order_id_phone_error":"Antre nimewo kòmann lan ak telefòn ou kòrèkteman.","order_not_found":"Nou pa jwenn kòmann sa a ak enfòmasyon ou bay yo.",
  "quantity_label":"Kantite","whatsapp_placeholder":"Nimewo WhatsApp ou","color_placeholder":"Egzanp: wouj, nwa oswa ble…",
  "payer_name_placeholder":"Non konplè moun ki voye lajan an","payer_phone_placeholder":"Nimewo MonCash oswa NatCash la",
  "message_placeholder":"Kesyon, detay oswa sa ou ta renmen negosye…","rating_five":"5 etwal","rating_four":"4 etwal","rating_three":"3 etwal","rating_two":"2 etwal","rating_one":"1 etwal",
  "cart_clear":"Vide panye a","cart_quantity_prefix":"Kantite","order_example":"Egzanp: 25","phone_label":"Nimewo telefòn ou",
  "order_prefix":"KÒMANN","not_specified":"Pa presize","delivery_confirmed_by_team":"Ekip JAMES BUSINESS ap konfime dat livrezon an.",
  "paid_total":"Total peye","whatsapp_label":"WhatsApp","eye_show":"Montre modpas la","eye_hide":"Kache modpas la",
  "default_business_address":"Delmas 33, toupre Lopital La Paix","friend_family":"Zanmi oswa fanmi","previous_customer":"Mwen te deja achte",
  "yes":"Wi","no":"Non",
  "receipt_whatsapp_message":"Bonjou {{ customer }}, men resi elektwonik JAMES BUSINESS pou kòmann JB-{{ order_id }}: {{ url }}",
  "photo_label":"Foto","video_label":"Videyo"
 },
 "en": {
  "delivery_locality": "Locality",
  "locality_hint": "Example: Delmas 33",
  "precise_address": "Precise delivery address",
  "precise_address_hint": "Street, house number, or landmark",
  "confirm_order": "CONFIRM MY ORDER",
  "pickup_or_delivery": "How would you like to receive your order?",
  "pickup_local": "I will pick it up at the JAMES BUSINESS location",
  "home_delivery": "I need home delivery",
  "pickup_note": "You chose local pickup. No delivery address is needed.",
  "metadata_description": "JAMES BUSINESS — Products and services for your home and business.",
  "brand_slogan": "Innovation, commerce and service at the heart of tomorrow.",
  "cart": "Cart",
  "special_gallery": "Special gallery",
  "default_business_address": "Delmas 33, near Hôpital La Paix",
  "footer_account": "Account holder",
  "whatsapp_label": "WhatsApp",
  "eye_show": "Show password",
  "eye_hide": "Hide password",
  "cart_title": "My cart",
  "cart_intro": "Review your products and quantities before sending your order request.",
  "ask_price": "Price on request",
  "remove_product": "Remove this product",
  "update_quantities": "Update quantities",
  "continue_checkout": "Continue to checkout",
  "cart_clear": "Empty cart",
  "final_price_note": "The final price will be confirmed with you. Do not make a payment before our team confirms the price.",
  "empty_cart": "Your cart is currently empty.",
  "go_shop": "Go to the shop",
  "cart_checkout_title": "Submit your cart order",
  "selected_products": "Selected products",
  "cart_quantity_prefix": "Quantity",
  "full_name": "Full name",
  "whatsapp_different": "WhatsApp number (if different)",
  "same_phone": "Same as my phone number",
  "delivery_address": "Delivery address",
  "payment_method_planned": "Intended payment method",
  "pay_after_confirmation": "I will pay after the price is confirmed",
  "cash_hand_short": "Cash (in person)",
  "payment_account": "JAMES BUSINESS payment account",
  "account_names": "Account holder names",
  "payment_warning": "Do not send money before the JAMES BUSINESS team confirms the final price and payment instructions.",
  "payer_account": "Name on the payment account",
  "payer_sender_phone": "Phone number used to send payment",
  "payment_proof": "Payment proof photo (required for MonCash/NatCash; not needed for cash or payment after validation)",
  "order_message": "Message or details about your order",
  "send_order_request": "Send order request",
  "contact_title": "Contact us",
  "here_to_help": "We are here to help.",
  "contact_page_title": "Contact JAMES BUSINESS",
  "contact_intro": "Write to us or contact us directly with questions about products, orders, and payments.",
  "contact_support": "Message us on WhatsApp or use the details below for help with products and orders.",
  "phone_whatsapp": "Phone / WhatsApp",
  "write_whatsapp": "Message us on WhatsApp",
  "address_label": "Address",
  "store_label": "JAMES BUSINESS STORE",
  "hero_intro": "Discover a variety of products for your home, business, and professional activities. We are here to help you find what you need.",
  "discover_products": "Discover products",
  "talk_team": "Talk to our team",
  "durable": "Durability",
  "durable_equipment": "Durable equipment",
  "performance_label": "Performance",
  "performance_work": "Efficient work",
  "trust_label": "Trust",
  "customer_service": "CUSTOMER SERVICE",
  "products_services": "PRODUCTS AND SERVICES",
  "easy_choice": "What you need, made easier",
  "quality_choice_service": "Quality · Choice · Service",
  "large_selection": "Wide product selection",
  "delivery_service": "Delivery service",
  "customer_support": "Customer support",
  "selection": "JAMES BUSINESS SELECTION",
  "our_products_title": "Our products",
  "products_intro": "Browse available products, compare their details, and choose what suits your needs.",
  "all_products": "All products",
  "photo_gallery": "Photo gallery",
  "see_products": "Explore our products and equipment.",
  "see_gallery": "View gallery",
  "our_team": "Our team",
  "meet_team": "Meet the people who serve our customers.",
  "learn_more": "Learn more",
  "special_gallery_desc": "Photos, tributes, birthdays, and special memories.",
  "see_memories": "View memories",
  "ask_details": "Ask a question or request more details.",
  "talk_with_us": "Talk with us",
  "people_behind": "THE PEOPLE BEHIND OUR SERVICE",
  "managers_team": "Our management and team",
  "team_people_desc": "Meet some of the people working to serve our customers.",
  "see_all_team": "View the whole team",
  "contact_us_button": "Contact us",
  "employee_space": "Employee area",
  "employee_login": "Employee login",
  "employee_login_intro": "Enter your personal username and password to access your workspace.",
  "username": "Username",
  "order_title": "Place an order",
  "displayed_price": "Displayed price:",
  "price_confirm": "The price will be confirmed with you.",
  "order_warning": "Send your request. Do not make any payment before we confirm the final price with you.",
  "whatsapp_placeholder": "Your WhatsApp number",
  "color_question": "Which color would you like?",
  "color_placeholder": "Example: red, black, or blue…",
  "quantity_label": "Quantity",
  "proposed_price": "What total price are you offering for this order? (GDS)",
  "proposed_price_hint": "Enter the price you would like to pay",
  "cash_hand": "Cash (I will pay in person)",
  "payer_info": "Information about the person making the payment",
  "payer_info_note": "These fields are required only if you choose MonCash or NatCash. If you pay cash in person, you do not need to complete them or provide payment proof.",
  "payer_account_name": "Name on the MonCash/NatCash account",
  "payer_name_placeholder": "Full name of the person sending the money",
  "payer_phone": "Phone number used to send the payment",
  "payer_phone_placeholder": "MonCash or NatCash number",
  "reference_optional": "Transaction reference (required only for MonCash/NatCash)",
  "reference_number": "Transaction reference number",
  "customer_message": "Your message to JAMES BUSINESS",
  "message_placeholder": "Questions, details, or terms you would like to discuss…",
  "optional_experience": "Optional questions about your experience",
  "how_found": "How did you hear about JAMES BUSINESS?",
  "choose_optional": "Choose (optional)",
  "friend_family": "Friend or family member",
  "previous_customer": "I have purchased from you before",
  "other": "Other",
  "rate_site": "How would you rate the JAMES BUSINESS website?",
  "no_rating": "No rating",
  "rating_five": "5 stars",
  "rating_four": "4 stars",
  "rating_three": "3 stars",
  "rating_two": "2 stars",
  "rating_one": "1 star",
  "testimonial": "Your testimonial (optional)",
  "testimonial_hint": "What do you think of JAMES BUSINESS and our service?",
  "publish_testimonial": "I agree that JAMES BUSINESS may publish my testimonial.",
  "recommend": "Would you recommend us to someone else?",
  "no_answer": "No answer (optional)",
  "yes": "Yes",
  "no": "No",
  "proof_note": "JPG, PNG, or WEBP; maximum 5 MB. If you choose MonCash/NatCash, attach the transaction receipt. For cash or payment after validation, leave this field empty.",
  "back_shop": "Back to the shop",
  "photo_label": "Photo",
  "video_label": "Video",
  "product_label": "PRODUCT",
  "add_cart": "Add to cart",
  "more_info": "Need more information? Contact our team before placing an order.",
  "contact_team_link": "Contact us",
  "receipt_title": "DELIVERY RECEIPT",
  "customer_name": "Customer name",
  "product": "Product",
  "not_specified": "Not specified",
  "order_date": "Order date",
  "delivery_date": "Delivery date",
  "delivery_confirmed_by_team": "The JAMES BUSINESS team will confirm the delivery date.",
  "payment_method_label": "Payment method",
  "payment_status": "Payment status",
  "paid_total": "Total paid",
  "payment_verified": "Product delivered — payment verified.",
  "thank_you_trust": "Thank you for trusting JAMES BUSINESS!",
  "print_save": "Print / Save PDF",
  "receipt_whatsapp_message": "Hello {{ customer }}, here is the JAMES BUSINESS electronic receipt for order JB-{{ order_id }}: {{ url }}",
  "send_receipt": "Send receipt on WhatsApp",
  "receipt_unavailable": "Receipt is not available yet",
  "receipt_pending_note": "This order must be marked Delivered, payment must be marked Verified, and the final price must be saved.",
  "contact_help": "Please contact JAMES BUSINESS if you need help.",
  "back_to_site": "Back to the website",
  "shop_title": "Our shop",
  "shop_intro": "Discover all available products. Choose an item to view its details or place an order.",
  "search_product": "Search products",
  "search_placeholder": "Enter a product name or details…",
  "filter_category": "Filter by category",
  "all_categories": "All categories",
  "search": "Search",
  "clear_filter": "Clear filters",
  "search_results": "Search results:",
  "products_count": "products",
  "available_products": "AVAILABLE PRODUCTS",
  "special_gallery_title": "Special gallery",
  "special_gallery_intro": "Photos, important moments, tributes, and achievements we want to preserve.",
  "special_memories": "JAMES BUSINESS MEMORIES",
  "no_special_photos": "There are no public photos in this gallery yet.",
  "tracking_title": "Track your order",
  "tracking_intro": "Enter your order number and the phone number you used when placing the order.",
  "order_number": "Order number",
  "order_example": "Example: 25",
  "phone_label": "Your phone number",
  "phone_used": "Phone number used for the order",
  "verify_order": "Verify my order",
  "order_prefix": "ORDER",
  "thanks": "Thank you",
  "latest_order_info": "Here is the latest information about your order.",
  "order_status": "Order status",
  "contact_question": "For questions, contact the JAMES BUSINESS team on WhatsApp."
},
 "es": {
  "delivery_locality": "Localidad",
  "locality_hint": "Ejemplo: Delmas 33",
  "precise_address": "Dirección exacta de entrega",
  "precise_address_hint": "Calle, número de casa o punto de referencia",
  "confirm_order": "CONFIRMAR MI PEDIDO",
  "pickup_or_delivery": "¿Cómo desea recibir su pedido?",
  "pickup_local": "Lo recogeré en el local de JAMES BUSINESS",
  "home_delivery": "Necesito entrega a domicilio",
  "pickup_note": "Ha elegido recogerlo en el local. No se necesita dirección de entrega.",
  "metadata_description": "JAMES BUSINESS — Productos y servicios para su hogar y negocio.",
  "brand_slogan": "La innovación, el comercio y el servicio en el corazón del mañana.",
  "cart": "Carrito",
  "special_gallery": "Galería especial",
  "default_business_address": "Delmas 33, cerca del Hospital La Paix",
  "footer_account": "Titular de la cuenta",
  "whatsapp_label": "WhatsApp",
  "eye_show": "Mostrar contraseña",
  "eye_hide": "Ocultar contraseña",
  "cart_title": "Mi carrito",
  "cart_intro": "Revise los productos y las cantidades antes de enviar su solicitud de pedido.",
  "ask_price": "Precio a consultar",
  "remove_product": "Eliminar este producto",
  "update_quantities": "Actualizar cantidades",
  "continue_checkout": "Continuar con el pedido",
  "cart_clear": "Vaciar el carrito",
  "final_price_note": "El precio final se confirmará con usted. No realice ningún pago antes de que nuestro equipo confirme el precio.",
  "empty_cart": "Su carrito está vacío por ahora.",
  "go_shop": "Ir a la tienda",
  "cart_checkout_title": "Enviar pedido del carrito",
  "selected_products": "Productos seleccionados",
  "cart_quantity_prefix": "Cantidad",
  "full_name": "Nombre completo",
  "whatsapp_different": "Número de WhatsApp (si es diferente)",
  "same_phone": "El mismo número que mi teléfono",
  "delivery_address": "Dirección de entrega",
  "payment_method_planned": "Método de pago previsto",
  "pay_after_confirmation": "Pagaré después de confirmar el precio",
  "cash_hand_short": "Efectivo (entrega en mano)",
  "payment_account": "Cuenta de pago de JAMES BUSINESS",
  "account_names": "Titular de la cuenta",
  "payment_warning": "No envíe dinero antes de que el equipo de JAMES BUSINESS confirme el precio final y las instrucciones de pago.",
  "payer_account": "Nombre del titular de la cuenta de pago",
  "payer_sender_phone": "Número desde el que se envió el pago",
  "payment_proof": "Foto del comprobante de pago (obligatoria para MonCash/NatCash; no es necesaria para efectivo o pago tras la validación)",
  "order_message": "Mensaje o detalles de su pedido",
  "send_order_request": "Enviar solicitud de pedido",
  "contact_title": "Contáctenos",
  "here_to_help": "Estamos aquí para ayudarle.",
  "contact_page_title": "Contactar con JAMES BUSINESS",
  "contact_intro": "Escríbanos o contáctenos directamente si tiene preguntas sobre productos, pedidos y pagos.",
  "contact_support": "Escríbanos por WhatsApp o utilice los datos siguientes para recibir ayuda sobre productos y pedidos.",
  "phone_whatsapp": "Teléfono / WhatsApp",
  "write_whatsapp": "Escríbanos por WhatsApp",
  "address_label": "Dirección",
  "store_label": "TIENDA JAMES BUSINESS",
  "hero_intro": "Descubra una variedad de productos para su hogar, negocio y actividades profesionales. Estamos aquí para ayudarle a encontrar lo que necesita.",
  "discover_products": "Descubrir productos",
  "talk_team": "Hablar con nuestro equipo",
  "durable": "Durabilidad",
  "durable_equipment": "Equipos duraderos",
  "performance_label": "Rendimiento",
  "performance_work": "Trabajo eficiente",
  "trust_label": "Confianza",
  "customer_service": "ATENCIÓN AL CLIENTE",
  "products_services": "PRODUCTOS Y SERVICIOS",
  "easy_choice": "Lo que necesita, más fácil",
  "quality_choice_service": "Calidad · Variedad · Servicio",
  "large_selection": "Amplia variedad de productos",
  "delivery_service": "Servicio de entrega",
  "customer_support": "Atención al cliente",
  "selection": "SELECCIÓN JAMES BUSINESS",
  "our_products_title": "Nuestros productos",
  "products_intro": "Consulte los productos disponibles, compare sus detalles y elija el que mejor se adapte a sus necesidades.",
  "all_products": "Todos los productos",
  "photo_gallery": "Galería de fotos",
  "see_products": "Descubra nuestros productos y equipos.",
  "see_gallery": "Ver la galería",
  "our_team": "Nuestro equipo",
  "meet_team": "Conozca a las personas que atienden a nuestros clientes.",
  "learn_more": "Más información",
  "special_gallery_desc": "Fotos, homenajes, cumpleaños y recuerdos especiales.",
  "see_memories": "Ver recuerdos",
  "ask_details": "Haga una pregunta o solicite más información.",
  "talk_with_us": "Hable con nosotros",
  "people_behind": "LAS PERSONAS DETRÁS DE NUESTRO SERVICIO",
  "managers_team": "Nuestra dirección y equipo",
  "team_people_desc": "Conozca a algunas de las personas que trabajan para atenderle.",
  "see_all_team": "Ver todo el equipo",
  "contact_us_button": "Contáctenos",
  "employee_space": "Área de empleados",
  "employee_login": "Acceso de empleados",
  "employee_login_intro": "Introduzca su nombre de usuario y contraseña personal para acceder a su espacio de trabajo.",
  "username": "Nombre de usuario",
  "order_title": "Realizar un pedido",
  "displayed_price": "Precio mostrado:",
  "price_confirm": "El precio se confirmará con usted.",
  "order_warning": "Envíe su solicitud. No realice ningún pago antes de que confirmemos el precio final.",
  "whatsapp_placeholder": "Su número de WhatsApp",
  "color_question": "¿Qué color desea?",
  "color_placeholder": "Ejemplo: rojo, negro o azul…",
  "quantity_label": "Cantidad",
  "proposed_price": "¿Qué precio total propone para este pedido? (GDS)",
  "proposed_price_hint": "Escriba el precio que desea pagar",
  "cash_hand": "Efectivo (pagaré directamente en persona)",
  "payer_info": "Información de la persona que realiza el pago",
  "payer_info_note": "Estos campos solo son obligatorios si elige MonCash o NatCash. Si paga en efectivo en persona, no necesita completarlos ni presentar un comprobante de pago.",
  "payer_account_name": "Nombre del titular de la cuenta MonCash/NatCash",
  "payer_name_placeholder": "Nombre completo de la persona que envía el dinero",
  "payer_phone": "Número de teléfono utilizado para enviar el pago",
  "payer_phone_placeholder": "Número de MonCash o NatCash",
  "reference_optional": "Referencia de la transacción (solo obligatoria para MonCash/NatCash)",
  "reference_number": "Número de referencia de la transacción",
  "customer_message": "Su mensaje para JAMES BUSINESS",
  "message_placeholder": "Preguntas, detalles o condiciones que desea negociar…",
  "optional_experience": "Preguntas opcionales sobre su experiencia",
  "how_found": "¿Cómo conoció JAMES BUSINESS?",
  "choose_optional": "Elegir (opcional)",
  "friend_family": "Amigo o familiar",
  "previous_customer": "Ya he comprado anteriormente",
  "other": "Otro",
  "rate_site": "¿Qué puntuación le da al sitio web de JAMES BUSINESS?",
  "no_rating": "Sin puntuación",
  "rating_five": "5 estrellas",
  "rating_four": "4 estrellas",
  "rating_three": "3 estrellas",
  "rating_two": "2 estrellas",
  "rating_one": "1 estrella",
  "testimonial": "Su testimonio (opcional)",
  "testimonial_hint": "¿Qué opina del servicio y del sitio web de JAMES BUSINESS?",
  "publish_testimonial": "Autorizo a JAMES BUSINESS a publicar mi testimonio.",
  "recommend": "¿Recomendaría nuestra empresa a otra persona?",
  "no_answer": "Sin respuesta (opcional)",
  "yes": "Sí",
  "no": "No",
  "proof_note": "JPG, PNG o WEBP; máximo 5 MB. Si elige MonCash/NatCash, adjunte el recibo de la transacción. Para efectivo o pago tras la validación, deje este campo vacío.",
  "back_shop": "Volver a la tienda",
  "photo_label": "Foto",
  "video_label": "Vídeo",
  "product_label": "PRODUCTO",
  "add_cart": "Añadir al carrito",
  "more_info": "¿Necesita más información? Contacte con nuestro equipo antes de realizar el pedido.",
  "contact_team_link": "Contáctenos",
  "receipt_title": "RECIBO DE ENTREGA",
  "customer_name": "Nombre del cliente",
  "product": "Producto",
  "not_specified": "No especificado",
  "order_date": "Fecha del pedido",
  "delivery_date": "Fecha de entrega",
  "delivery_confirmed_by_team": "El equipo de JAMES BUSINESS confirmará la fecha de entrega.",
  "payment_method_label": "Método de pago",
  "payment_status": "Estado del pago",
  "paid_total": "Total pagado",
  "payment_verified": "Producto entregado — pago verificado.",
  "thank_you_trust": "¡Gracias por confiar en JAMES BUSINESS!",
  "print_save": "Imprimir / Guardar PDF",
  "receipt_whatsapp_message": "Hola {{ customer }}, aquí tiene el recibo electrónico de JAMES BUSINESS para el pedido JB-{{ order_id }}: {{ url }}",
  "send_receipt": "Enviar recibo por WhatsApp",
  "receipt_unavailable": "El recibo aún no está disponible",
  "receipt_pending_note": "Este pedido debe marcarse como Entregado, el pago como Verificado y el precio final debe estar registrado.",
  "contact_help": "Póngase en contacto con JAMES BUSINESS si necesita ayuda.",
  "back_to_site": "Volver al sitio web",
  "shop_title": "Nuestra tienda",
  "shop_intro": "Descubra todos los productos disponibles. Elija un artículo para ver sus detalles o realizar un pedido.",
  "search_product": "Buscar productos",
  "search_placeholder": "Escriba el nombre o los detalles del producto…",
  "filter_category": "Filtrar por categoría",
  "all_categories": "Todas las categorías",
  "search": "Buscar",
  "clear_filter": "Borrar filtros",
  "search_results": "Resultados de búsqueda:",
  "products_count": "productos",
  "available_products": "PRODUCTOS DISPONIBLES",
  "special_gallery_title": "Galería especial",
  "special_gallery_intro": "Fotos, momentos importantes, homenajes y logros que queremos conservar.",
  "special_memories": "RECUERDOS DE JAMES BUSINESS",
  "no_special_photos": "Todavía no hay fotos públicas en esta galería.",
  "tracking_title": "Seguir su pedido",
  "tracking_intro": "Introduzca el número de pedido y el teléfono que utilizó al realizarlo.",
  "order_number": "Número de pedido",
  "order_example": "Ejemplo: 25",
  "phone_label": "Su número de teléfono",
  "phone_used": "Teléfono utilizado para el pedido",
  "verify_order": "Verificar mi pedido",
  "order_prefix": "PEDIDO",
  "thanks": "Gracias",
  "latest_order_info": "Aquí tiene la información más reciente sobre su pedido.",
  "order_status": "Estado del pedido",
  "contact_question": "Si tiene alguna pregunta, contacte con el equipo de JAMES BUSINESS por WhatsApp."
},
 "fr": {
  "delivery_locality": "Localité",
  "locality_hint": "Ex. : Delmas 33",
  "precise_address": "Adresse précise de livraison",
  "precise_address_hint": "Rue, numéro de maison ou point de repère",
  "confirm_order": "CONFIRMER MA COMMANDE",
  "pickup_or_delivery": "Comment souhaitez-vous recevoir votre commande ?",
  "pickup_local": "Je viendrai la récupérer au local JAMES BUSINESS",
  "home_delivery": "Je souhaite une livraison à domicile",
  "pickup_note": "Vous avez choisi le retrait au local. Aucune adresse de livraison n’est nécessaire.",
  "metadata_description":"JAMES BUSINESS — Des produits et des services pour votre maison et votre entreprise.",
  "brand_slogan":"L’innovation, le commerce et le service au cœur de demain.",
  "products_services":"PRODUITS ET SERVICES","performance_label":"Performance","trust_label":"Confiance","store_label":"BOUTIQUE JAMES BUSINESS",
  "order_id_phone_error":"Veuillez saisir correctement le numéro de commande et votre téléphone.","order_not_found":"Aucune commande ne correspond aux informations fournies.",
  "quantity_label":"Quantité","whatsapp_placeholder":"Votre numéro WhatsApp","color_placeholder":"Exemple : rouge, noir ou bleu…",
  "payer_name_placeholder":"Nom complet de la personne qui effectue le paiement","payer_phone_placeholder":"Numéro MonCash ou NatCash",
  "message_placeholder":"Questions, précisions ou conditions que vous souhaitez négocier…","rating_five":"5 étoiles","rating_four":"4 étoiles","rating_three":"3 étoiles","rating_two":"2 étoiles","rating_one":"1 étoile",
  "cart_clear":"Vider le panier","cart_quantity_prefix":"Quantité","order_example":"Exemple : 25","phone_label":"Votre numéro de téléphone",
  "order_prefix":"COMMANDE","not_specified":"Non précisé","delivery_confirmed_by_team":"La date de livraison sera confirmée par l’équipe JAMES BUSINESS.",
  "paid_total":"Total payé","whatsapp_label":"WhatsApp","eye_show":"Afficher le mot de passe","eye_hide":"Masquer le mot de passe",
  "default_business_address":"Delmas 33, près de l’Hôpital La Paix","friend_family":"Un ami ou un membre de la famille","previous_customer":"J’ai déjà acheté chez vous",
  "yes":"Oui","no":"Non",
  "receipt_whatsapp_message":"Bonjour {{ customer }}, voici le reçu électronique JAMES BUSINESS pour la commande JB-{{ order_id }} : {{ url }}",
  "photo_label":"Photo","video_label":"Vidéo"
 }
}


def connect():
    """Open the configured application database with consistent row semantics."""
    if DB_BACKEND == "postgres":
        database_url = os.environ.get("DATABASE_URL", "").strip()
        if not database_url:
            raise RuntimeError("DATABASE_URL is required when DB_BACKEND=postgres.")
        from migrations.postgres_compat import connect_postgres
        return connect_postgres(database_url)

    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def utc_timestamp_text():
    """Return a millisecond UTC timestamp using the format stored by SQLite."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def add_column(c, table, name, definition):
    columns = [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]
    if name not in columns:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def init_db():
    with connect() as c:
        if DB_BACKEND == "sqlite":
            c.executescript("""
            CREATE TABLE IF NOT EXISTS products(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                category TEXT DEFAULT '',
                description TEXT DEFAULT '',
                price INTEGER NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0,
                image TEXT DEFAULT '',
                visible INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS special_gallery(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                event_date TEXT DEFAULT '',
                image TEXT NOT NULL,
                visible INTEGER NOT NULL DEFAULT 1,
                is_featured INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS product_media(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                media_type TEXT NOT NULL CHECK(media_type IN ('image','video','video_link')),
                media_url TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id)
            );
            CREATE TABLE IF NOT EXISTS orders(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer TEXT NOT NULL,
                phone TEXT NOT NULL,
                address TEXT NOT NULL,
                method TEXT NOT NULL,
                reference TEXT NOT NULL,
                items TEXT NOT NULL,
                total INTEGER NOT NULL,
                status TEXT DEFAULT 'Resevwa',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS settings(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS team_members(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '',
                bio TEXT DEFAULT '',
                image TEXT DEFAULT '',
                visible INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS staff_accounts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('codirector','manager','employee')),
                department TEXT NOT NULL DEFAULT 'Jeneral',
                password_hash TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS staff_tasks(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                assigned_to INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'An atant',
                due_date TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(assigned_to) REFERENCES staff_accounts(id)
            );
            CREATE TABLE IF NOT EXISTS staff_notifications(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                task_id INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(staff_id) REFERENCES staff_accounts(id)
            );
            CREATE TABLE IF NOT EXISTS staff_task_reports(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                staff_id INTEGER NOT NULL,
                report TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(task_id) REFERENCES staff_tasks(id),
                FOREIGN KEY(staff_id) REFERENCES staff_accounts(id)
            );
            CREATE TABLE IF NOT EXISTS staff_task_events(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(task_id) REFERENCES staff_tasks(id)
            );
            """)
            add_column(c, "staff_task_reports", "review_status", "TEXT NOT NULL DEFAULT 'An atant'")
            add_column(c, "staff_task_reports", "review_note", "TEXT DEFAULT ''")
            add_column(c, "staff_task_reports", "reviewed_at", "TEXT DEFAULT ''")
            add_column(c, "products", "price_visible", "INTEGER NOT NULL DEFAULT 1")
            add_column(c, "products", "price_currency", "TEXT NOT NULL DEFAULT 'GDS'")
            add_column(c, "products", "approval_status", "TEXT NOT NULL DEFAULT 'approved'")
            add_column(c, "orders", "payment_status", "TEXT NOT NULL DEFAULT 'An atant'")
            add_column(c, "orders", "proof_image", "TEXT DEFAULT ''")
            add_column(c, "orders", "color", "TEXT DEFAULT ''")
            add_column(c, "orders", "proposed_price", "INTEGER NOT NULL DEFAULT 0")
            add_column(c, "orders", "final_price", "INTEGER NOT NULL DEFAULT 0")
            add_column(c, "orders", "customer_message", "TEXT DEFAULT ''")
            add_column(c, "orders", "payer_name", "TEXT DEFAULT ''")
            add_column(c, "orders", "payer_phone", "TEXT DEFAULT ''")
            add_column(c, "orders", "receipt_token", "TEXT DEFAULT ''")
            add_column(c, "orders", "whatsapp", "TEXT DEFAULT ''")
            add_column(c, "orders", "discovery_source", "TEXT DEFAULT ''")
            add_column(c, "orders", "customer_rating", "INTEGER NOT NULL DEFAULT 0")
            add_column(c, "orders", "testimonial", "TEXT DEFAULT ''")
            add_column(c, "orders", "testimonial_consent", "INTEGER NOT NULL DEFAULT 0")
            add_column(c, "orders", "would_recommend", "TEXT DEFAULT ''")
            add_column(c, "orders", "delivered_by", "TEXT DEFAULT ''")
            add_column(c, "orders", "delivered_at", "TEXT DEFAULT ''")
            add_column(c, "staff_accounts", "password_changed_at", "TEXT DEFAULT ''")
            add_column(c, "staff_accounts", "whatsapp", "TEXT NOT NULL DEFAULT ''")
            add_column(c, "staff_accounts", "contact_available", "INTEGER NOT NULL DEFAULT 0")
            # Migrate older databases whose role constraint did not include managers.
            table_sql = c.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='staff_accounts'"
            ).fetchone()[0]
            if "'manager'" not in table_sql:
                c.execute("""
                    CREATE TABLE staff_accounts_new(
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE,
                        full_name TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('codirector','manager','employee')),
                        department TEXT NOT NULL DEFAULT 'Jeneral',
                        password_hash TEXT NOT NULL,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                        password_changed_at TEXT DEFAULT '',
                        whatsapp TEXT NOT NULL DEFAULT '',
                        contact_available INTEGER NOT NULL DEFAULT 0
                    )
                """)
                c.execute("""
                    INSERT INTO staff_accounts_new
                    (id, username, full_name, role, department, password_hash, active, created_at, password_changed_at, whatsapp, contact_available)
                    SELECT id, username, full_name, role, department, password_hash, active, created_at, password_changed_at, whatsapp, contact_available
                    FROM staff_accounts
                """)
                c.execute("DROP TABLE staff_accounts")
                c.execute("ALTER TABLE staff_accounts_new RENAME TO staff_accounts")

        else:
            c.execute("ALTER TABLE staff_accounts ADD COLUMN IF NOT EXISTS whatsapp TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE staff_accounts ADD COLUMN IF NOT EXISTS contact_available INTEGER NOT NULL DEFAULT 0")
            c.execute("ALTER TABLE staff_task_reports ADD COLUMN IF NOT EXISTS review_status TEXT NOT NULL DEFAULT 'An atant'")
            c.execute("ALTER TABLE staff_task_reports ADD COLUMN IF NOT EXISTS review_note TEXT DEFAULT ''")
            c.execute("ALTER TABLE staff_task_reports ADD COLUMN IF NOT EXISTS reviewed_at TEXT DEFAULT ''")
            c.execute("""CREATE TABLE IF NOT EXISTS staff_task_events(
                id BIGSERIAL PRIMARY KEY,
                task_id BIGINT NOT NULL REFERENCES staff_tasks(id),
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""")
            from migrations.validate_postgres_schema import validate_postgres_schema
            validate_postgres_schema(c)

        if DB_BACKEND == "sqlite":
            count = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            if count == 0:
                c.executemany("""
                    INSERT INTO products(name, category, description, price, stock)
                    VALUES (?, ?, ?, ?, ?)
                """, [
                    ("Moulin Modèl 180", "Moulin",
                     "Moulen pou mayi, kafe, kakawo, epis, pistach, manyòk ak lòt pwodwi sèk. Motè gazolin 7.5 HP.", 14000, 5),
                    ("Moulin Modèl 150", "Moulin",
                     "Moulin konplè. Kontakte nou pou pri ak detay.", 0, 0),
                ])

            defaults = {
                "business_name": "JAMES BUSINESS",
                "slogan": "L’innovation, le commerce et le service au cœur de demain",
                "address": "Delmas 33, toupre Hôpital La Paix",
                "whatsapp": "4782 71 34",
                "moncash": "4782 71 34",
                "natcash": "3369 99 16",
                "account_name": "Septembre Jameson",
            }
            for key, value in defaults.items():
                c.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO NOTHING",
                    (key, value),
                )
            # Never rewrite an existing product price during startup.
            # Defaults are applied only when the products table is empty.

            # Add the three existing Supabase product photos to Model 180 once.
            supabase_url = os.environ.get(
                "SUPABASE_URL", "https://bqvgdibcrfckupqcsbvu.supabase.co"
            ).rstrip("/")
            bucket = os.environ.get("SUPABASE_BUCKET", "james-business-photos").strip("/")
            model_180 = c.execute(
                "SELECT id, image FROM products WHERE name='Moulin Modèl 180' ORDER BY id LIMIT 1"
            ).fetchone()
            if model_180:
                photo_names = [
                    "1913bf98ad3f66a49eff7b06_20260718_125814.jpg",
                    "8a62dc2058bdc6c43be5e375_20260727_073426.jpg",
                    "d88427e8f1752df38b04c516_9bdfcd9f145248b49aab22c8784860b3.jpg",
                ]
                photo_urls = [
                    f"{supabase_url}/storage/v1/object/public/{bucket}/products/{name}"
                    for name in photo_names
                ]
                if not model_180["image"]:
                    c.execute(
                        "UPDATE products SET image=? WHERE id=? AND (image IS NULL OR image='')",
                        (photo_urls[0], model_180["id"]),
                    )
                # The first photo is the product's main image; keep only the other
                # two in the detail-page gallery to avoid showing the same photo twice.
                c.execute(
                    "DELETE FROM product_media WHERE product_id=? AND media_url=?",
                    (model_180["id"], photo_urls[0]),
                )
                for position, photo_url in enumerate(photo_urls[1:], start=2):
                    c.execute(
                        """INSERT INTO product_media(product_id, media_type, media_url, sort_order)
                           SELECT ?, 'image', ?, ?
                           WHERE NOT EXISTS (
                               SELECT 1 FROM product_media
                               WHERE product_id=? AND media_url=?
                           )""",
                        (model_180["id"], photo_url, position, model_180["id"], photo_url),
                    )


init_db()


def send_admin_push(title, body, url="/admin#koman"):
    """Send a best-effort Web Push alert to subscribed owner devices."""
    public_key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    private_key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if not public_key or not private_key:
        app.logger.warning("Web Push is not configured; VAPID keys are missing.")
        return
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        app.logger.exception("pywebpush dependency is unavailable")
        return
    with connect() as c:
        row = c.execute("SELECT value FROM settings WHERE key='admin_push_subscriptions'").fetchone()
        subscriptions = json.loads(row["value"]) if row and row["value"] else []
    remaining = []
    changed = False
    for subscription in subscriptions:
        try:
            webpush(
                subscription_info=subscription,
                data=json.dumps({"title": title, "body": body, "url": url}),
                vapid_private_key=private_key,
                vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:admin@james-business-new.onrender.com")},
            )
            remaining.append(subscription)
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status not in (404, 410):
                remaining.append(subscription)
                app.logger.warning("Web Push delivery failed: %s", exc)
            else:
                changed = True
        except Exception:
            remaining.append(subscription)
            app.logger.exception("Unexpected Web Push delivery error")
    if changed:
        with connect() as c:
            c.execute("UPDATE settings SET value=? WHERE key='admin_push_subscriptions'", (json.dumps(remaining),))



def account_is_active():
    now = datetime.now(timezone.utc).timestamp()
    authenticated_at = session.get("authenticated_at")
    last_activity_at = session.get("last_activity_at", authenticated_at)
    # Fèmen sesyon an apre 2 èdtan san aktivite, ak yon limit jeneral 8 èdtan.
    if (
        session.get("auth_session_version") != AUTH_SESSION_VERSION
        or not authenticated_at
        or now - float(authenticated_at) > 8 * 60 * 60
        or not last_activity_at
        or now - float(last_activity_at) > 2 * 60 * 60
    ):
        return False
    user_id = session.get("user_id")
    if not user_id:
        if session.get("role") != "owner":
            return False
        session["last_activity_at"] = now
        return True
    with connect() as c:
        row = c.execute(
            "SELECT active, role, password_changed_at FROM staff_accounts WHERE id=?", (user_id,)
        ).fetchone()
    # Normalize PostgreSQL datetime and signed-cookie string values before comparing.
    active = bool(
        row and row["active"] and row["role"] == session.get("role")
        and str(row["password_changed_at"]) == str(session.get("password_changed_at"))
    )
    if active:
        session["last_activity_at"] = now
    return active


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin") or not account_is_active():
            session.clear()
            return redirect(url_for("login", next=request.path))
        # account_is_active() above enforces a 30-minute idle timeout.
        if session.get("role") == "employee":
            return redirect(url_for("employee_dashboard"))
        if session.get("role") == "codirector":
            return redirect(url_for("codirector_dashboard"))
        if session.get("role") != "owner":
            if session.get("role") == "manager":
                return redirect(url_for("manager_dashboard"))
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def manager_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin") or not account_is_active():
            session.clear()
            return redirect(url_for("manager_login"))
        if session.get("role") != "manager":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def owner_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin") or not account_is_active():
            session.clear()
            return redirect(url_for("login", next=request.path))
        if session.get("role") != "owner":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def settings():
    with connect() as c:
        return {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM settings")}


def valid_staff_username(username):
    # Aksepte non itilizatè senp oswa adrès imel.
    simple = re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,59}", username)
    email = re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:[.][a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", username)
    return bool(simple or email)

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED


def valid_image_content(filename, data):
    """Check that uploaded image bytes match the allowed filename extension."""
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    signatures = {
        "jpg": data.startswith(b"\xff\xd8\xff"),
        "jpeg": data.startswith(b"\xff\xd8\xff"),
        "png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "webp": (
            len(data) >= 12
            and data.startswith(b"RIFF")
            and data[8:12] == b"WEBP"
        ),
    }
    return bool(signatures.get(extension, False))


def image_url(value):
    if not value:
        return ""
    value = str(value).strip()
    if value.startswith(("https://", "http://")):
        # Refize nenpòt ansyen lyen dirèk ki montre prèv peman.
        if "/payments/" in urlparse(value).path:
            return ""
        return value

    # Sipòte ansyen foto lokal yo san chanje fason yo te konn parèt.
    # Pou chemen ki soti nan Supabase (egzanp products/foto.jpg),
    # konstwi URL piblik bucket la olye Flask chèche yo nan static/uploads.
    supabase_url = os.environ.get(
        "SUPABASE_URL", "https://bqvgdibcrfckupqcsbvu.supabase.co"
    ).rstrip("/")
    bucket = os.environ.get("SUPABASE_BUCKET", "james-business-photos").strip("/")
    normalized = value.lstrip("/")
    # Prèv peman yo pa janm dwe gen yon URL piblik.
    if normalized.startswith("payments/") or value.startswith(PRIVATE_MARKER):
        return ""
    if normalized.startswith(("products/", "team/", "special-gallery/", "special-offers/")):
        return f"{supabase_url}/storage/v1/object/public/{bucket}/{quote(normalized, safe='/')}"

    return url_for("static", filename="uploads/" + value)


app.jinja_env.globals["image_url"] = image_url


def media_asset_url(value):
    """Resolve a public video URL or a legacy local upload filename."""
    if not value:
        return ""
    value = str(value).strip()
    if value.startswith(("https://", "http://")):
        return value
    return url_for("static", filename="uploads/" + Path(value).name)


app.jinja_env.globals["media_asset_url"] = media_asset_url


def save_image(file, folder="misc"):
    if not file or not file.filename:
        return ""
    if not allowed_file(file.filename):
        raise ValueError("Fòma foto a pa aksepte. Itilize JPG, PNG oswa WEBP.")
    name = secrets.token_hex(12) + "_" + secure_filename(file.filename)
    # Read only one byte beyond the limit before rejecting an oversized image.
    data = file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("Foto a twò gwo. Limit la se 5 MB.")
    if not valid_image_content(file.filename, data):
        raise ValueError("Kontni fichye a pa koresponn ak fòma foto li deklare a.")
    if folder == "payments":
        # Fail closed: never place customer payment evidence in the public media bucket.
        return upload_private_payment_proof(
            data, name, file.mimetype or "application/octet-stream"
        )

    # Public business photos must live in Supabase, not Render's temporary
    # filesystem. Use this project's known URL/bucket if optional values are blank.
    supabase_url = (os.environ.get(
        "SUPABASE_URL", "https://bqvgdibcrfckupqcsbvu.supabase.co"
    ).strip() or "https://bqvgdibcrfckupqcsbvu.supabase.co").rstrip("/")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    bucket = (os.environ.get("SUPABASE_BUCKET", "").strip() or "james-business-photos")
    if not supabase_key and folder in {"products", "special-gallery", "team"}:
        raise ValueError(
            "Depo foto Supabase la pa konekte sou Render. Verifye SUPABASE_SERVICE_ROLE_KEY."
        )
    if supabase_url and supabase_key and bucket:
        object_path = f"{folder}/{name}"
        endpoint = f"{supabase_url}/storage/v1/object/{bucket}/{object_path}"
        req = Request(endpoint, data=data, method="POST", headers={
            "Authorization": f"Bearer {supabase_key}",
            "apikey": supabase_key,
            "Content-Type": file.mimetype or "application/octet-stream",
            "x-upsert": "false",
        })
        try:
            with urlopen(req, timeout=30) as response:
                if response.status not in (200, 201):
                    raise ValueError("Supabase pa t aksepte foto a.")
        except HTTPError as error:
            # Ekri estati ak mesaj Supabase la nan Render Logs san kle sekrè.
            try:
                detail = error.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                detail = ""
            print(f"Supabase photo upload HTTP {error.code}: {detail}", flush=True)
            raise ValueError(
                f"Upload foto a echwe (HTTP {error.code}). Gade Render Logs pou detay."
            )
        except (URLError, TimeoutError, OSError) as error:
            print(f"Supabase photo upload connection error: {type(error).__name__}", flush=True)
            raise ValueError(f"Upload foto a echwe. Verifye koneksyon Supabase la. ({type(error).__name__})")
        return f"{supabase_url}/storage/v1/object/public/{bucket}/{object_path}"
    # Kenbe ansyen metòd la si Supabase poko konfigire.
    file.stream.seek(0)
    file.save(UPLOAD_DIR / name)
    return name


def add_supabase_storage_to_zip(archive, *, bucket_name=None, archive_prefix="supabase"):
    """Add every object in a configured Supabase bucket to a private backup ZIP."""
    supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    bucket = bucket_name if bucket_name is not None else os.environ.get("SUPABASE_BUCKET", "")
    if not (supabase_url and supabase_key and bucket):
        return 0

    headers = {
        "Authorization": f"Bearer {supabase_key}",
        "apikey": supabase_key,
        "Content-Type": "application/json",
    }
    pending = [""]
    file_count = 0
    total_bytes = 0
    max_files = 2500
    max_total_bytes = 500 * 1024 * 1024

    while pending:
        prefix = pending.pop()
        offset = 0
        while True:
            payload = json.dumps({
                "prefix": prefix,
                "limit": 100,
                "offset": offset,
                "sortBy": {"column": "name", "order": "asc"},
            }).encode("utf-8")
            list_request = Request(
                f"{supabase_url}/storage/v1/object/list/{quote(bucket, safe='')}",
                data=payload, headers=headers, method="POST",
            )
            try:
                with urlopen(list_request, timeout=30) as response:
                    entries = json.loads(response.read().decode("utf-8"))
            except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
                raise ValueError(
                    f"Sovgad Supabase la pa ka li lis fichye yo ({type(error).__name__})."
                )

            if not isinstance(entries, list):
                raise ValueError("Supabase retounen yon lis fichye ki pa valab.")
            for entry in entries:
                name = entry.get("name", "")
                if not name or name in (".", "..") or "/" in name or "\\" in name:
                    continue
                object_path = f"{prefix}/{name}" if prefix else name
                metadata = entry.get("metadata")
                if entry.get("id") is None and metadata is None:
                    pending.append(object_path)
                    continue

                file_count += 1
                if file_count > max_files:
                    raise ValueError("Sovgad Supabase depase limit 2,500 fichye.")
                download_url = (
                    f"{supabase_url}/storage/v1/object/"
                    f"{quote(bucket, safe='')}/{quote(object_path, safe='/')}"
                )
                download_request = Request(download_url, headers={
                    "Authorization": f"Bearer {supabase_key}",
                    "apikey": supabase_key,
                })
                try:
                    with urlopen(download_request, timeout=60) as response:
                        data = response.read(max_total_bytes - total_bytes + 1)
                except (HTTPError, URLError, TimeoutError, OSError) as error:
                    raise ValueError(
                        f"Sovgad Supabase pa ka telechaje yon fichye ({type(error).__name__})."
                    )
                total_bytes += len(data)
                if total_bytes > max_total_bytes:
                    raise ValueError("Foto ak videyo Supabase yo depase limit backup 500 MB.")
                archive.writestr(str(Path(archive_prefix) / object_path), data)

            if len(entries) < 100:
                break
            offset += len(entries)

    return file_count

    
def add_supabase_private_storage_to_zip(archive):
    """Back up payment evidence from the separate private bucket."""
    private_bucket = os.environ.get("SUPABASE_PRIVATE_BUCKET", "").strip()
    if not private_bucket:
        return 0
    return add_supabase_storage_to_zip(
        archive, bucket_name=private_bucket, archive_prefix="supabase-private"
    )

def allowed_video_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_VIDEO


def valid_video_content(filename, data):
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension in {"mp4", "m4v", "mov"}:
        # ISO Base Media (MP4/M4V) and QuickTime files use an ftyp or moov atom.
        return len(data) >= 8 and data[4:8] in {b"ftyp", b"moov"}
    if extension == "webm":
        # WebM is an EBML container.
        return data.startswith(b"\x1a\x45\xdf\xa3")
    return False


def save_video(file, folder="products"):
    if not file or not file.filename:
        return ""
    if not allowed_video_file(file.filename):
        raise ValueError("Fòma videyo a pa aksepte. Itilize MP4, WEBM oswa MOV.")
    name = secrets.token_hex(12) + "_" + secure_filename(file.filename)
    # Read at most 1 byte beyond the limit so oversized uploads do not consume
    # unnecessary memory before they are rejected.
    data = file.read(45 * 1024 * 1024 + 1)
    if len(data) > 45 * 1024 * 1024:
        raise ValueError("Videyo a twò gwo. Limit pou chak videyo se 45 MB.")
    if not valid_video_content(file.filename, data):
        raise ValueError("Kontni fichye a pa sanble ak yon videyo MP4, WEBM oswa MOV.")
    supabase_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    bucket = os.environ.get("SUPABASE_BUCKET", "")
    if supabase_url and supabase_key and bucket:
        object_path = f"{folder}/{name}"
        endpoint = f"{supabase_url}/storage/v1/object/{bucket}/{object_path}"
        req = Request(endpoint, data=data, method="POST", headers={
            "Authorization": f"Bearer {supabase_key}",
            "apikey": supabase_key,
            "Content-Type": file.mimetype or "video/mp4",
            "x-upsert": "false",
        })
        try:
            with urlopen(req, timeout=60) as response:
                if response.status not in (200, 201):
                    raise ValueError("Supabase pa t aksepte videyo a.")
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            raise ValueError(f"Upload videyo a echwe. Verifye limit ak kalite fichye bucket Supabase la. ({type(error).__name__})")
        return f"{supabase_url}/storage/v1/object/public/{bucket}/{object_path}"
    file.stream.seek(0)
    file.save(UPLOAD_DIR / name)
    return name


def valid_video_link(value):
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and host in {
            "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
            "facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch"
        }
    except ValueError:
        return False


def video_embed_url(value):
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
            video_id = parse_qs(parsed.query).get("v", [""])[0]
            if not video_id and parsed.path.startswith("/embed/"):
                video_id = parsed.path.split("/embed/", 1)[1].split("/")[0]
            if not video_id and parsed.path.startswith("/shorts/"):
                video_id = parsed.path.split("/shorts/", 1)[1].split("/")[0]
        elif host == "youtu.be":
            video_id = parsed.path.strip("/").split("/")[0]
        else:
            return "https://www.facebook.com/plugins/video.php?href=" + quote(value, safe="") + "&show_text=false"
        if video_id and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            return "https://www.youtube-nocookie.com/embed/" + video_id
    except (ValueError, AttributeError):
        pass
    return ""


app.jinja_env.globals["video_embed_url"] = video_embed_url


def save_product_media(c, product_id):
    images = [f for f in request.files.getlist("extra_images") if f and f.filename]
    videos = [f for f in request.files.getlist("video_files") if f and f.filename]
    links = [line.strip() for line in request.form.get("video_links", "").splitlines() if line.strip()]
    if len(images) > 10:
        raise ValueError("Ou ka ajoute jiska 10 lòt foto alafwa.")
    if len(videos) > 3:
        raise ValueError("Ou ka ajoute jiska 3 videyo alafwa.")
    if len(links) > 5:
        raise ValueError("Ou ka ajoute jiska 5 lyen videyo alafwa.")
    for file in images:
        error = check_image_upload(file)
        if error:
            raise ValueError(error)
    for file in videos:
        if not allowed_video_file(file.filename):
            raise ValueError("Fòma videyo a pa aksepte. Itilize MP4, WEBM oswa MOV.")
    if any(not valid_video_link(link) for link in links):
        raise ValueError("Lyen videyo a pa valab. Itilize yon lyen HTTPS YouTube oswa Facebook.")
    order = c.execute("SELECT COALESCE(MAX(sort_order),0) FROM product_media WHERE product_id=?", (product_id,)).fetchone()[0]
    for file in images:
        url = save_image(file, "products")
        if url:
            order += 1
            c.execute("INSERT INTO product_media(product_id,media_type,media_url,sort_order) VALUES(?,?,?,?)", (product_id, "image", url, order))
    for file in videos:
        url = save_video(file, "products")
        if url:
            order += 1
            c.execute("INSERT INTO product_media(product_id,media_type,media_url,sort_order) VALUES(?,?,?,?)", (product_id, "video", url, order))
    for link in links:
        order += 1
        c.execute("INSERT INTO product_media(product_id,media_type,media_url,sort_order) VALUES(?,?,?,?)", (product_id, "video_link", link, order))


def remove_local_upload(value):
    if value and not str(value).startswith(("http://", "https://")):
        try:
            (UPLOAD_DIR / Path(str(value)).name).unlink(missing_ok=True)
        except OSError:
            pass


def check_image_upload(file):
    if file and file.filename and not allowed_file(file.filename):
        return "Fòma foto a pa aksepte. Itilize JPG, PNG oswa WEBP."
    return ""


@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https:; "
        "media-src 'self' https: blob:; "
        "frame-src https://www.youtube-nocookie.com https://www.facebook.com; "
        "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
        "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline';"
    )
    # Prevent browsers and intermediary caches from retaining administrator,
    # login, staff, or customer receipt pages containing sensitive information.
    if (
        request.path.startswith(("/admin", "/anplwaye", "/responsab", "/ko-direktris", "/login"))
        or request.path.startswith("/resi/")
    ):
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.context_processor
def inject_settings():
    language = session.get("language", "ht")
    if language not in LANGUAGES:
        language = "ht"
        session["language"] = language
    def translate(key):
        return FINAL_TRANSLATIONS.get(language, {}).get(
            key, MORE_TRANSLATIONS.get(language, {}).get(
                key, EXTRA_TRANSLATIONS.get(language, {}).get(
                    key, TRANSLATIONS.get(language, {}).get(key, key)
                )
            )
        )
    display_values = {
        "ht": {
            "An atant": "An atant", "Ap prepare": "Ap prepare",
            "Valide": "Valide", "Refize": "Refize", "An livrezon": "An livrezon", "Peman verifye": "Peman verifye",
            "L’innovation, le commerce et le service au cœur de demain": "Inovasyon, komès ak sèvis nan kè demen.",
            "L’innovation, le commerce et le service au cœur de demain.": "Inovasyon, komès ak sèvis nan kè demen.",
            "Delmas 33, toupre Hôpital La Paix": "Delmas 33, toupre Lopital La Paix",
            "An preparasyon": "An preparasyon", "An pwosesis": "An pwosesis",
            "Livre": "Livre", "Anile": "Anile", "Verifye": "Verifye", "Resevwa": "Resevwa",
            "Pa verifye": "Pa verifye", "À payer à la livraison": "Peye lè yo livre",
            "Apre validasyon": "Apre validasyon", "Lajan kach (nan men)": "Lajan kach (nan men)",
            "Espèces (remise en main propre)": "Lajan kach (nan men)",
            "Delmas 33, toupre Lopital La Paix": "Delmas 33, toupre Lopital La Paix",
            "L’innovation, le commerce et le service au cœur de demain.": "Inovasyon, komès ak sèvis nan kè demen.",
        },
        "en": {
            "An atant": "Pending", "Ap prepare": "Preparing",
            "Valide": "Approved", "Refize": "Rejected", "An livrezon": "Out for delivery", "Peman verifye": "Payment verified",
            "An preparasyon": "In preparation", "An pwosesis": "Processing",
            "Livre": "Delivered", "Anile": "Cancelled", "Verifye": "Verified",
            "Resevwa": "Received", "Pa verifye": "Not verified",
            "À payer à la livraison": "Pay on delivery",
            "Apre validasyon": "After validation",
            "Lajan kach (nan men)": "Cash (in person)",
            "Espèces (remise en main propre)": "Cash (in person)",
            "Inovasyon, komès ak sèvis nan kè demen.": "Innovation, commerce and service at the heart of tomorrow.",
            "L’innovation, le commerce et le service au cœur de demain": "Innovation, commerce and service at the heart of tomorrow.",
            "Delmas 33, toupre Hôpital La Paix": "Delmas 33, near Hôpital La Paix",
            "Delmas 33, toupre Lopital La Paix": "Delmas 33, near Hôpital La Paix",
            "L’innovation, le commerce et le service au cœur de demain.": "Innovation, commerce and service at the heart of tomorrow.",
        },
        "es": {
            "An atant": "Pendiente", "Ap prepare": "En preparación",
            "Valide": "Aprobado", "Refize": "Rechazado", "An livrezon": "En reparto", "Peman verifye": "Pago verificado",
            "An preparasyon": "En preparación", "An pwosesis": "En proceso",
            "Livre": "Entregado", "Anile": "Cancelado", "Verifye": "Verificado",
            "Resevwa": "Recibido", "Pa verifye": "No verificado",
            "À payer à la livraison": "Pagar contra entrega",
            "Apre validasyon": "Después de la validación",
            "Lajan kach (nan men)": "Efectivo (en persona)",
            "Espèces (remise en main propre)": "Efectivo (en persona)",
            "Inovasyon, komès ak sèvis nan kè demen.": "La innovación, el comercio y el servicio en el corazón del mañana.",
            "L’innovation, le commerce et le service au cœur de demain": "La innovación, el comercio y el servicio en el corazón del mañana.",
            "Delmas 33, toupre Hôpital La Paix": "Delmas 33, cerca del Hospital La Paix",
            "Delmas 33, toupre Lopital La Paix": "Delmas 33, cerca del Hospital La Paix",
            "L’innovation, le commerce et le service au cœur de demain.": "La innovación, el comercio y el servicio en el corazón del mañana.",
        },
        "fr": {
            "Delmas 33, toupre Lopital La Paix": "Delmas 33, près de l’Hôpital La Paix",
            "L’innovation, le commerce et le service au cœur de demain.": "L’innovation, le commerce et le service au cœur de demain.",
            "An atant": "En attente", "Ap prepare": "En préparation",
            "Valide": "Validée", "Refize": "Refusé", "An livrezon": "En livraison", "Peman verifye": "Paiement vérifié",
            "Inovasyon, komès ak sèvis nan kè demen.": "L’innovation, le commerce et le service au cœur de demain.",
            "L’innovation, le commerce et le service au cœur de demain": "L’innovation, le commerce et le service au cœur de demain.",
            "Delmas 33, toupre Hôpital La Paix": "Delmas 33, près de l’Hôpital La Paix",
            "An preparasyon": "En préparation", "An pwosesis": "En cours de traitement",
            "Livre": "Livré", "Anile": "Annulée", "Verifye": "Vérifié", "Resevwa": "Reçue",
            "Pa verifye": "Non vérifié", "À payer à la livraison": "À payer à la livraison",
            "Apre validasyon": "Après validation", "Lajan kach (nan men)": "Espèces (remise en main propre)",
            "Espèces (remise en main propre)": "Espèces (remise en main propre)"
        }
    }
    def display_text(value):
        if value is None:
            return ""
        value = str(value)
        return display_values.get(language, {}).get(value, value)

    static_text = {
        "Administrasyon - JAMES BUSINESS": ("Administration - JAMES BUSINESS", "Administration - JAMES BUSINESS", "Administración - JAMES BUSINESS"),
        "Espas anplwaye - JAMES BUSINESS": ("Espace employé - JAMES BUSINESS", "Employee area - JAMES BUSINESS", "Área de empleados - JAMES BUSINESS"),
        "Jesyon depatman - JAMES BUSINESS": ("Gestion du département - JAMES BUSINESS", "Department management - JAMES BUSINESS", "Gestión del departamento - JAMES BUSINESS"),
        "Tablo administrasyon": ("Tableau d’administration", "Administration dashboard", "Panel de administración"),
        "Jere pwodwi, foto, kòmann ak verifikasyon peman yo nan menm espas la.": ("Gérez les produits, les photos, les commandes et les paiements au même endroit.", "Manage products, photos, orders, and payment verification in one place.", "Gestione productos, fotos, pedidos y verificación de pagos en un solo lugar."),
        "Retounen nan administrasyon": ("Retour à l’administration", "Back to administration", "Volver a administración"),
        "Wè sit piblik la ↗": ("Voir le site public ↗", "View public website ↗", "Ver sitio público ↗"),
        "SEKIRITE DONE": ("SÉCURITÉ DES DONNÉES", "DATA SECURITY", "SEGURIDAD DE DATOS"),
        "Sovgad biznis la": ("Sauvegarde de l’entreprise", "Business backup", "Copia de seguridad del negocio"),
        "Telechaje yon kopi bazdone a ansanm ak foto ki sou sit la. Kenbe fichye ZIP la yon kote prive.": ("Téléchargez une copie de la base de données et des photos du site. Conservez le fichier ZIP dans un endroit privé.", "Download a copy of the database and website photos. Keep the ZIP file somewhere private.", "Descargue una copia de la base de datos y las fotos del sitio. Guarde el archivo ZIP en un lugar privado."),
        "Telechaje sovgad la ↓": ("Télécharger la sauvegarde ↓", "Download backup ↓", "Descargar copia ↓"),
        "Limit fichye ZIP pou telechajman restorasyon: 150 MB. Kontni ZIP la ka rive jiska 600 MB apre dekonpresyon.": ("Limite du fichier ZIP à téléverser pour la restauration : 150 Mo. Le contenu du ZIP peut atteindre 600 Mo après décompression.", "Maximum ZIP file upload for restoration: 150 MB. ZIP contents may reach 600 MB after decompression.", "Límite del archivo ZIP para restaurar: 150 MB. El contenido del ZIP puede alcanzar 600 MB después de la descompresión."),
        "Retabli yon sovgad": ("Restaurer une sauvegarde", "Restore a backup", "Restaurar una copia"),
        "Ajoute pwodwi": ("Ajouter un produit", "Add product", "Añadir producto"),
        "Pwodwi yo": ("Produits", "Products", "Productos"),
        "Ekip nou": ("Notre équipe", "Our team", "Nuestro equipo"),
        "Galri espesyal": ("Galerie spéciale", "Special gallery", "Galería especial"),
        "Ko-direktris": ("Codirectrice", "Co-director", "Codirectora"),
        "Kont anplwaye": ("Comptes des employés", "Employee accounts", "Cuentas de empleados"),
        "Travay ekip la": ("Tâches de l’équipe", "Team tasks", "Tareas del equipo"),
        "Enfòmasyon biznis": ("Informations de l’entreprise", "Business information", "Información del negocio"),
        "PWODWI": ("PRODUITS", "PRODUCTS", "PRODUCTOS"),
        "Ajoute yon nouvo pwodwi": ("Ajouter un nouveau produit", "Add a new product", "Añadir un producto nuevo"),
        "Ranpli enfòmasyon yo epi mete foto pwodwi a.": ("Remplissez les informations et ajoutez une photo du produit.", "Fill in the details and add a product photo.", "Complete la información y añada una foto del producto."),
        "Non pwodwi": ("Nom du produit", "Product name", "Nombre del producto"),
        "Kalite pwodwi": ("Catégorie du produit", "Product category", "Categoría del producto"),
        "Pri an GDS": ("Prix en GDS", "Price in GDS", "Precio en GDS"),
        "Kantite nan stok": ("Quantité en stock", "Stock quantity", "Cantidad en inventario"),
        "Deskripsyon": ("Description", "Description", "Descripción"),
        "Montre pri a sou sit la": ("Afficher le prix sur le site", "Show price on website", "Mostrar el precio en el sitio"),
        "+ Ajoute pwodwi": ("+ Ajouter le produit", "+ Add product", "+ Añadir producto"),
        "KATALÒG": ("CATALOGUE", "CATALOG", "CATÁLOGO"),
        "Modifye non, pri, stok ak foto; ou ka montre oswa kache yon pwodwi.": ("Modifiez le nom, le prix, le stock et les photos ; vous pouvez afficher ou masquer un produit.", "Edit the name, price, stock, and photos; you can show or hide a product.", "Edite el nombre, precio, inventario y fotos; puede mostrar u ocultar un producto."),
        "Kategori": ("Catégorie", "Category", "Categoría"),
        "Pri (GDS)": ("Prix (GDS)", "Price (GDS)", "Precio (GDS)"),
        "Stok": ("Stock", "Stock", "Inventario"),
        "Sove modifikasyon yo": ("Enregistrer les modifications", "Save changes", "Guardar cambios"),
        "Efase": ("Supprimer", "Delete", "Eliminar"),
        "Poko gen pwodwi.": ("Aucun produit pour le moment.", "No products yet.", "Todavía no hay productos."),
        "SOUVENIR JAMES BUSINESS": ("SOUVENIRS JAMES BUSINESS", "JAMES BUSINESS MEMORIES", "RECUERDOS DE JAMES BUSINESS"),
        "Foto administratè": ("Photo de l’administrateur", "Administrator photo", "Foto del administrador"),
        "Foto madanm mwen": ("Photo de mon épouse", "My wife's photo", "Foto de mi esposa"),
        "Espas omaj": ("Espace hommage", "Tribute section", "Sección de homenaje"),
        "Mesaj omaj": ("Message d’hommage", "Tribute message", "Mensaje de homenaje"),
        "Seksyon": ("Section", "Section", "Sección"),
        "Chwazi seksyon": ("Choisir une section", "Choose a section", "Elegir una sección"),
        "Anivèsè": ("Anniversaire", "Birthday", "Cumpleaños"),
        "Souvenir ak moman espesyal": ("Souvenirs et moments spéciaux", "Memories and special moments", "Recuerdos y momentos especiales"),
        "Ekip JAMES BUSINESS": ("Équipe JAMES BUSINESS", "JAMES BUSINESS team", "Equipo JAMES BUSINESS"),
        "Reyalizasyon ak siksè": ("Réalisations et réussites", "Achievements and success", "Logros y éxitos"),
        "Dat": ("Date", "Date", "Fecha"),
        "Foto": ("Photo", "Photo", "Foto"),
        "EKIP JAMES BUSINESS": ("ÉQUIPE JAMES BUSINESS", "JAMES BUSINESS TEAM", "EQUIPO JAMES BUSINESS"),
        "Jere ekip nou": ("Gérer notre équipe", "Manage our team", "Gestionar nuestro equipo"),
        "Non konplè": ("Nom complet", "Full name", "Nombre completo"),
        "Fonksyon": ("Fonction", "Role", "Cargo"),
        "Prezantasyon": ("Présentation", "Introduction", "Presentación"),
        "Ajoute manm ekip la": ("Ajouter un membre à l’équipe", "Add team member", "Añadir miembro del equipo"),
        "DIREKSYON": ("DIRECTION", "MANAGEMENT", "DIRECCIÓN"),
        "Jesyon Ko-direktris": ("Gestion de la codirectrice", "Co-director management", "Gestión de la codirectora"),
        "Non itilizatè": ("Nom d’utilisateur", "Username", "Nombre de usuario"),
        "Modpas inisyal (omwen 10 karaktè)": ("Mot de passe initial (10 caractères minimum)", "Initial password (at least 10 characters)", "Contraseña inicial (mínimo 10 caracteres)"),
        "AKSÈ AK SEKIRITE": ("ACCÈS ET SÉCURITÉ", "ACCESS AND SECURITY", "ACCESO Y SEGURIDAD"),
        "Kont responsab ak anplwaye": ("Comptes des responsables et employés", "Manager and employee accounts", "Cuentas de responsables y empleados"),
        "SÈVIS KLIYAN": ("SERVICE CLIENT", "CUSTOMER SERVICE", "ATENCIÓN AL CLIENTE"),
        "Kòmann ak verifikasyon peman": ("Commandes et vérification des paiements", "Orders and payment verification", "Pedidos y verificación de pagos"),
        "Kliyan": ("Client", "Customer", "Cliente"),
        "Telefòn": ("Téléphone", "Phone", "Teléfono"),
        "WhatsApp": ("WhatsApp", "WhatsApp", "WhatsApp"),
        "Adrès": ("Adresse", "Address", "Dirección"),
        "Pwodwi": ("Produit", "Product", "Producto"),
        "Peman": ("Paiement", "Payment", "Pago"),
        "Non moun ki voye peman an": ("Nom de la personne ayant envoyé le paiement", "Name of person who sent the payment", "Nombre de la persona que envió el pago"),
        "Nimewo ki voye peman an": ("Numéro ayant envoyé le paiement", "Phone number used for payment", "Número utilizado para el pago"),
        "Gade foto prèv peman ↗": ("Voir la preuve de paiement ↗", "View payment proof ↗", "Ver comprobante de pago ↗"),
        "Kliyan an poko voye foto prèv peman.": ("Le client n’a pas encore envoyé de preuve de paiement.", "The customer has not sent payment proof yet.", "El cliente aún no ha enviado el comprobante de pago."),
        "Pri final pou tout kòmann lan (GDS)": ("Prix final de toute la commande (GDS)", "Final price for the entire order (GDS)", "Precio final de todo el pedido (GDS)"),
        "Validasyon kòmann": ("Validation de la commande", "Order validation", "Validación del pedido"),
        "Sove pri final ak validasyon": ("Enregistrer le prix final et valider", "Save final price and validation", "Guardar precio final y validación"),
        "Verifikasyon peman": ("Vérification du paiement", "Payment verification", "Verificación del pago"),
        "An atant": ("En attente", "Pending", "Pendiente"),
        "À payer à la livraison": ("À payer à la livraison", "Pay on delivery", "Pagar contra entrega"),
        "Verifye": ("Vérifié", "Verified", "Verificado"),
        "Refize": ("Refusé", "Rejected", "Rechazado"),
        "Eta kòmann": ("Statut de la commande", "Order status", "Estado del pedido"),
        "Poko gen kòmann.": ("Aucune commande pour le moment.", "No orders yet.", "Todavía no hay pedidos."),
        "KONFIGIRASYON": ("CONFIGURATION", "SETTINGS", "CONFIGURACIÓN"),
        "Enfòmasyon biznis la": ("Informations de l’entreprise", "Business information", "Información del negocio"),
        "Modifye enfòmasyon ki parèt nan pye paj sit la.": ("Modifiez les informations affichées dans le pied de page du site.", "Edit the information shown in the website footer.", "Edite la información que aparece en el pie de página del sitio."),
        "Non biznis": ("Nom de l’entreprise", "Business name", "Nombre del negocio"),
        "Slogan": ("Slogan", "Slogan", "Eslogan"),
        "Telefòn / WhatsApp": ("Téléphone / WhatsApp", "Phone / WhatsApp", "Teléfono / WhatsApp"),
        "MonCash": ("MonCash", "MonCash", "MonCash"),
        "NatCash": ("NatCash", "NatCash", "NatCash"),
        "Non sou kont yo": ("Noms des titulaires des comptes", "Account holder names", "Nombres de los titulares"),
        "Anplwaye depatman an": ("Employés du département", "Department employees", "Empleados del departamento"),
        "ÒGANIZASYON": ("ORGANISATION", "ORGANIZATION", "ORGANIZACIÓN"),
        "Travay depatman an": ("Tâches du département", "Department tasks", "Tareas del departamento"),
        "Tit travay la": ("Titre de la tâche", "Task title", "Título de la tarea"),
        "Dat limit": ("Date limite", "Due date", "Fecha límite"),
        "Detay": ("Détails", "Details", "Detalles"),
        "Dekonekte": ("Déconnexion", "Log out", "Cerrar sesión"),
        "SEKIRITE KONT": ("SÉCURITÉ DU COMPTE", "ACCOUNT SECURITY", "SEGURIDAD DE LA CUENTA"),
        "Chanje modpas mwen": ("Changer mon mot de passe", "Change my password", "Cambiar mi contraseña"),
        "Modpas aktyèl": ("Mot de passe actuel", "Current password", "Contraseña actual"),
        "Nouvo modpas (omwen 10 karaktè)": ("Nouveau mot de passe (10 caractères minimum)", "New password (at least 10 characters)", "Nueva contraseña (mínimo 10 caracteres)"),
        "Konfime nouvo modpas": ("Confirmer le nouveau mot de passe", "Confirm new password", "Confirmar nueva contraseña"),
        "NOTIFIKASYON": ("NOTIFICATIONS", "NOTIFICATIONS", "NOTIFICACIONES"),
        "Nouvo enfòmasyon pou ou": ("Nouvelles informations pour vous", "New updates for you", "Nuevas notificaciones para usted"),
        "TRAVAY OU": ("VOS TÂCHES", "YOUR TASKS", "SUS TAREAS"),
        "Travay mwen": ("Mes tâches", "My tasks", "Mis tareas"),
        "Dat limit:": ("Date limite :", "Due date:", "Fecha límite:"),
        "Eta travay la": ("Statut de la tâche", "Task status", "Estado de la tarea"),
        "Mete travay la ajou": ("Mettre à jour la tâche", "Update task", "Actualizar tarea"),
        "EKIP OU": ("VOTRE ÉQUIPE", "YOUR TEAM", "SU EQUIPO"),
        "Bay travay la": ("Attribuer la tâche", "Assign task", "Asignar tarea"),
        "Responsab:": ("Responsable :", "Assigned to:", "Responsable:"),
        "Poko gen travay nan depatman sa a.": ("Aucune tâche dans ce département pour le moment.", "No tasks in this department yet.", "Todavía no hay tareas en este departamento."),
        "Atansyon:": ("Attention :", "Warning:", "Atención:"),
        "Restabli yon sovgad": ("Restaurer une sauvegarde", "Restore backup", "Restaurar copia"),
        "operasyon sa a ap ranplase bazdone ak foto ki sou sit la ak sa ki nan ZIP ou chwazi a. Fè yon backup resan anvan ou kontinye.": ("cette opération remplacera la base de données et les photos du site par le contenu du fichier ZIP choisi. Effectuez une sauvegarde récente avant de continuer.", "this operation will replace the website database and photos with the contents of the selected ZIP file. Create a recent backup before continuing.", "esta operación reemplazará la base de datos y las fotos del sitio con el contenido del archivo ZIP seleccionado. Haga una copia de seguridad reciente antes de continuar."),
        "Chwazi ZIP backup JAMES BUSINESS la": ("Choisir le fichier ZIP de sauvegarde JAMES BUSINESS", "Choose the JAMES BUSINESS backup ZIP", "Seleccione el ZIP de copia de seguridad de JAMES BUSINESS"),
        "Mwen konprann restorasyon an ap ranplase done aktyèl yo.": ("Je comprends que la restauration remplacera les données actuelles.", "I understand that restoring will replace current data.", "Entiendo que la restauración reemplazará los datos actuales."),
        "Retabli sovgad la": ("Restaurer la sauvegarde", "Restore backup", "Restaurar copia"),
        "Foto prensipal pwodwi a (JPG, PNG oswa WEBP; maksimòm 5 MB)": ("Photo principale du produit (JPG, PNG ou WEBP ; 5 Mo maximum)", "Main product photo (JPG, PNG, or WEBP; 5 MB maximum)", "Foto principal del producto (JPG, PNG o WEBP; máximo 5 MB)"),
        "Lòt foto pwodwi a (ou ka chwazi jiska 10 foto)": ("Autres photos du produit (jusqu’à 10 photos)", "Additional product photos (up to 10 photos)", "Otras fotos del producto (hasta 10 fotos)"),
        "Videyo ki nan telefòn ou (MP4, WEBM oswa MOV; 45 MB maksimòm pou chak)": ("Vidéo depuis votre téléphone (MP4, WEBM ou MOV ; 45 Mo maximum chacune)", "Video from your phone (MP4, WEBM, or MOV; 45 MB maximum each)", "Vídeo desde su teléfono (MP4, WEBM o MOV; máximo 45 MB cada uno)"),
        "Lyen YouTube oswa Facebook (mete yon lyen sou chak liy)": ("Lien YouTube ou Facebook (un lien par ligne)", "YouTube or Facebook links (one link per line)", "Enlaces de YouTube o Facebook (un enlace por línea)"),
        "PA GEN FOTO": ("AUCUNE PHOTO", "NO PHOTO", "SIN FOTO"),
        "Modifye pwodwi sa a": ("Modifier ce produit", "Edit this product", "Editar este producto"),
        "Ranplase foto prensipal (kite vid pou konsève foto aktyèl la)": ("Remplacer la photo principale (laisser vide pour conserver la photo actuelle)", "Replace main photo (leave blank to keep the current photo)", "Reemplazar foto principal (deje vacío para conservar la actual)"),
        "Ajoute lòt foto (jiska 10)": ("Ajouter d’autres photos (jusqu’à 10)", "Add more photos (up to 10)", "Añadir más fotos (hasta 10)"),
        "Ajoute videyo nan telefòn (MP4, WEBM oswa MOV; 45 MB chak)": ("Ajouter des vidéos depuis le téléphone (MP4, WEBM ou MOV ; 45 Mo chacune)", "Add videos from phone (MP4, WEBM, or MOV; 45 MB each)", "Añadir vídeos desde el teléfono (MP4, WEBM o MOV; 45 MB cada uno)"),
        "Foto ak videyo deja ajoute:": ("Photos et vidéos déjà ajoutées :", "Photos and videos already added:", "Fotos y vídeos ya añadidos:"),
        "Ajoute foto administratè, madanm, omaj, anivèsè, souvenir, ekip ak reyalizasyon. Ou ka modifye, kache oswa efase chak foto.": ("Ajoutez des photos de l’administrateur, de son épouse, des hommages, anniversaires, souvenirs, de l’équipe et des réalisations. Vous pouvez modifier, masquer ou supprimer chaque photo.", "Add photos of the administrator, spouse, tributes, birthdays, memories, team, and achievements. You can edit, hide, or delete each photo.", "Añada fotos del administrador, su esposa, homenajes, cumpleaños, recuerdos, equipo y logros. Puede editar, ocultar o eliminar cada foto."),
        "Espas sa a se sèlman pou foto administratè a.": ("Cet espace est réservé à la photo de l’administrateur.", "This space is only for the administrator's photo.", "Este espacio es solo para la foto del administrador."),
        "Dat (si genyen)": ("Date (facultative)", "Date (if available)", "Fecha (si está disponible)"),
        "Deskripsyon / mesaj": ("Description / message", "Description / message", "Descripción / mensaje"),
        "Mete foto sa kòm foto prensipal seksyon an": ("Définir cette photo comme photo principale de la section", "Set this as the main photo for the section", "Establecer esta foto como principal de la sección"),
        "Pibliye foto administratè a": ("Publier la photo de l’administrateur", "Publish administrator photo", "Publicar foto del administrador"),
        "Espas apa pou foto madanm ou ak ti deskripsyon ou vle mete.": ("Un espace réservé à la photo de votre épouse et à la courte description souhaitée.", "A separate space for your wife's photo and a short description.", "Un espacio para la foto de su esposa y una breve descripción."),
        "Pibliye foto madanm mwen": ("Publier la photo de mon épouse", "Publish my wife's photo", "Publicar la foto de mi esposa"),
        "Mete foto moun ou vle onore ak mesaj omaj pa li.": ("Ajoutez la photo de la personne que vous souhaitez honorer avec son message d’hommage.", "Add the photo of the person you wish to honor with a tribute message.", "Añada la foto de la persona que desea honrar con un mensaje de homenaje."),
        "Pibliye omaj la": ("Publier l’hommage", "Publish tribute", "Publicar homenaje"),
        "Lòt galri: anivèsè, souvenir, ekip ak reyalizasyon": ("Autres galeries : anniversaires, souvenirs, équipe et réalisations", "Other galleries: birthdays, memories, team, and achievements", "Otras galerías: cumpleaños, recuerdos, equipo y logros"),
        "Foto prensipal seksyon an": ("Photo principale de la section", "Section's main photo", "Foto principal de la sección"),
        "Pibliye nan lòt galri a": ("Publier dans l’autre galerie", "Publish in other gallery", "Publicar en otra galería"),
        "Modifye foto, tit oswa dat": ("Modifier la photo, le titre ou la date", "Edit photo, title, or date", "Editar foto, título o fecha"),
        "Ranplase foto (kite vid pou konsève foto aktyèl la)": ("Remplacer la photo (laisser vide pour conserver la photo actuelle)", "Replace photo (leave blank to keep the current photo)", "Reemplazar foto (deje vacío para conservar la actual)"),
        "Sove chanjman yo": ("Enregistrer les modifications", "Save changes", "Guardar cambios"),
        "Poko gen foto espesyal. Ou ka pibliye premye foto a anlè a.": ("Aucune photo spéciale pour le moment. Vous pouvez publier la première photo ci-dessus.", "No special photos yet. You can publish the first photo above.", "Todavía no hay fotos especiales. Puede publicar la primera foto arriba."),
        "Ajoute moun, fonksyon ak foto; modifye oswa efase yo nenpòt lè.": ("Ajoutez des personnes, leurs fonctions et leurs photos ; modifiez-les ou supprimez-les à tout moment.", "Add people, roles, and photos; edit or delete them at any time.", "Añada personas, cargos y fotos; edítelos o elimínelos cuando quiera."),
        "+ Ajoute yon moun nan ekip la": ("+ Ajouter une personne à l’équipe", "+ Add a team member", "+ Añadir una persona al equipo"),
        "Foto moun nan": ("Photo de la personne", "Person's photo", "Foto de la persona"),
        "Modifye non, fonksyon oswa foto": ("Modifier le nom, la fonction ou la photo", "Edit name, role, or photo", "Editar nombre, cargo o foto"),
        "Efase manm sa a": ("Supprimer ce membre", "Delete this member", "Eliminar a este miembro"),
        "Poko gen manm. Ajoute premye moun nan anlè a.": ("Aucun membre pour le moment. Ajoutez la première personne ci-dessus.", "No team members yet. Add the first person above.", "Todavía no hay miembros. Añada la primera persona arriba."),
        "Kreye epi jere kont Ko-direktris la nan yon espas apa.": ("Créez et gérez le compte de la codirectrice dans un espace dédié.", "Create and manage the co-director account in a separate area.", "Cree y gestione la cuenta de la codirectora en un espacio separado."),
        "+ Kreye kont Ko-direktris": ("+ Créer un compte de codirectrice", "+ Create co-director account", "+ Crear cuenta de codirectora"),
        "Depatman / responsablite": ("Département / responsabilité", "Department / responsibility", "Departamento / responsabilidad"),
        "Yon sèl kont Ko-direktris aktif alafwa. Direktè prensipal la ka bloke aksè oswa chanje modpas kont sa a nenpòt lè.": ("Un seul compte de codirectrice peut être actif à la fois. Le directeur principal peut bloquer l’accès ou modifier le mot de passe à tout moment.", "Only one co-director account can be active at a time. The principal director can block access or change its password at any time.", "Solo puede haber una cuenta de codirectora activa a la vez. El director principal puede bloquear el acceso o cambiar la contraseña en cualquier momento."),
        "Kreye kont Ko-direktris": ("Créer le compte de codirectrice", "Create co-director account", "Crear cuenta de codirectora"),
        "Kont Ko-direktris ki deja egziste": ("Compte de codirectrice existant", "Existing co-director account", "Cuenta de codirectora existente"),
        "Dènye chanjman modpas:": ("Dernier changement de mot de passe :", "Last password change:", "Último cambio de contraseña:"),
        "Modifye enfòmasyon kont sa a": ("Modifier les informations de ce compte", "Edit this account information", "Editar la información de esta cuenta"),
        "Anrejistre chanjman yo": ("Enregistrer les modifications", "Save changes", "Guardar cambios"),
        "Reyinisyalize modpas": ("Réinitialiser le mot de passe", "Reset password", "Restablecer contraseña"),
        "Bloke kont": ("Bloquer le compte", "Block account", "Bloquear cuenta"),
        "Debloke kont": ("Débloquer le compte", "Unblock account", "Desbloquear cuenta"),
        "Poko gen kont Ko-direktris.": ("Aucun compte de codirectrice pour le moment.", "No co-director account yet.", "Todavía no hay cuenta de codirectora."),
        "Se Direktè prensipal la sèlman ki kapab kreye, aktive oswa revoke kont sa yo.": ("Seul le directeur principal peut créer, activer ou révoquer ces comptes.", "Only the principal director can create, activate, or revoke these accounts.", "Solo el director principal puede crear, activar o revocar estas cuentas."),
        "+ Kreye kont responsab oswa anplwaye": ("+ Créer un compte de responsable ou d’employé", "+ Create manager or employee account", "+ Crear cuenta de responsable o empleado"),
        "Fonksyon ak nivo aksè": ("Fonction et niveau d’accès", "Role and access level", "Cargo y nivel de acceso"),
        "Responsab depatman": ("Responsable de département", "Department manager", "Responsable de departamento"),
        "Kreye kont la": ("Créer le compte", "Create account", "Crear cuenta"),
        "Kont responsab ak anplwaye ki deja egziste": ("Comptes existants des responsables et employés", "Existing manager and employee accounts", "Cuentas existentes de responsables y empleados"),
        "Poko gen kont responsab oswa anplwaye.": ("Aucun compte de responsable ou d’employé pour le moment.", "No manager or employee accounts yet.", "Todavía no hay cuentas de responsables o empleados."),
        "Bay anplwaye ki gen kont aktif travay, epi swiv pwogrè yo.": ("Attribuez des tâches aux employés actifs et suivez leur progression.", "Assign tasks to active employees and track their progress.", "Asigne tareas a los empleados activos y siga su progreso."),
        "+ Bay yon travay": ("+ Attribuer une tâche", "+ Assign a task", "+ Asignar una tarea"),
        "Anplwaye ki responsab": ("Employé responsable", "Assigned employee", "Empleado responsable"),
        "Chwazi anplwaye": ("Choisir un employé", "Choose employee", "Elegir empleado"),
        "Detay travay la": ("Détails de la tâche", "Task details", "Detalles de la tarea"),
        "Bay travay la": ("Attribuer la tâche", "Assign task", "Asignar tarea"),
        "Eta travay la": ("Statut de la tâche", "Task status", "Estado de la tarea"),
        "Mete eta ajou": ("Mettre à jour le statut", "Update status", "Actualizar estado"),
        "Poko gen travay ki bay anplwaye.": ("Aucune tâche attribuée aux employés pour le moment.", "No tasks assigned to employees yet.", "Todavía no hay tareas asignadas a empleados."),
        "Gade prèv peman kliyan an epi konfime oswa refize peman an.": ("Consultez la preuve de paiement du client et confirmez ou refusez le paiement.", "Review the customer's payment proof and approve or reject the payment.", "Revise el comprobante de pago del cliente y confirme o rechace el pago."),
        "Kijan kliyan an jwenn nou": ("Comment le client nous a connus", "How the customer found us", "Cómo nos conoció el cliente"),
        "Nòt sit la": ("Note du site", "Website rating", "Calificación del sitio"),
        "Temwayaj kliyan an": ("Témoignage du client", "Customer testimonial", "Testimonio del cliente"),
        "Pèmisyon pou pibliye": ("Autorisation de publication", "Permission to publish", "Permiso para publicar"),
        "Ta konseye nou": ("Nous recommanderait", "Would recommend us", "Nos recomendaría"),
        "Koulè kliyan an vle": ("Couleur souhaitée par le client", "Customer's preferred color", "Color que desea el cliente"),
        "Pri kliyan an pwopoze": ("Prix proposé par le client", "Customer's proposed price", "Precio propuesto por el cliente"),
        "Pri final ou bay": ("Prix final proposé", "Your final price", "Precio final que usted ofrece"),
        "Mesaj kliyan an": ("Message du client", "Customer message", "Mensaje del cliente"),
        "Peman kach: kliyan an ap peye lè livrezon. Pa bezwen prèv peman.": ("Paiement en espèces : le client paiera à la livraison. Aucune preuve de paiement n’est nécessaire.", "Cash payment: the customer will pay on delivery. No payment proof is needed.", "Pago en efectivo: el cliente pagará al recibir el pedido. No se necesita comprobante."),
        "Pa bezwen prèv peman kounye a; tann konfimasyon pri a.": ("Aucune preuve de paiement nécessaire pour le moment ; attendez la confirmation du prix.", "No payment proof is needed now; wait for price confirmation.", "No se necesita comprobante de pago por ahora; espere la confirmación del precio."),
        "Sove verifikasyon": ("Enregistrer la vérification", "Save verification", "Guardar verificación"),
        "Pale ak kliyan an sou WhatsApp ↗": ("Contacter le client sur WhatsApp ↗", "Contact customer on WhatsApp ↗", "Contactar al cliente por WhatsApp ↗"),
        "Gade resi kliyan an ↗": ("Voir le reçu du client ↗", "View customer receipt ↗", "Ver recibo del cliente ↗"),
        "Voye lyen resi a sou WhatsApp ↗": ("Envoyer le lien du reçu sur WhatsApp ↗", "Send receipt link on WhatsApp ↗", "Enviar enlace del recibo por WhatsApp ↗"),
        "Anrejistre enfòmasyon yo": ("Enregistrer les informations", "Save information", "Guardar información"),
        "Ou ka jere sèlman anplwaye ki nan depatman sa a.": ("Vous pouvez gérer uniquement les employés de ce département.", "You can manage only employees in this department.", "Solo puede gestionar a los empleados de este departamento."),
        "Kreye kont, reset modpas, oswa bloke/debloke kont anplwaye nan depatman ou sèlman.": ("Créez des comptes, réinitialisez les mots de passe ou bloquez/débloquez uniquement les employés de votre département.", "Create accounts, reset passwords, or block/unblock employees in your department only.", "Cree cuentas, restablezca contraseñas o bloquee/desbloquee solo a los empleados de su departamento."),
        "+ Kreye kont anplwaye": ("+ Créer un compte employé", "+ Create employee account", "+ Crear cuenta de empleado"),
        "Kreye kont": ("Créer le compte", "Create account", "Crear cuenta"),
        "Nouvo modpas (omwen 10 karaktè)": ("Nouveau mot de passe (10 caractères minimum)", "New password (at least 10 characters)", "Nueva contraseña (mínimo 10 caracteres)"),
        "Reset modpas": ("Réinitialiser le mot de passe", "Reset password", "Restablecer contraseña"),
        "Pa gen anplwaye nan depatman sa a pou kounye a.": ("Aucun employé dans ce département pour le moment.", "No employees in this department yet.", "Todavía no hay empleados en este departamento."),
        "Bay travay sèlman bay anplwaye aktif nan depatman ou.": ("Attribuez des tâches uniquement aux employés actifs de votre département.", "Assign tasks only to active employees in your department.", "Asigne tareas solo a empleados activos de su departamento."),
        "Tit travay la": ("Titre de la tâche", "Task title", "Título de la tarea"),
        "Anplwaye": ("Employé", "Employee", "Empleado"),
        "Dat limit": ("Date limite", "Due date", "Fecha límite"),
        "Detay": ("Détails", "Details", "Detalles"),
        "Ou ka chanje modpas ou nenpòt lè. Direktè a ap wè dat dènye chanjman an.": ("Vous pouvez changer votre mot de passe à tout moment. Le directeur verra la date du dernier changement.", "You can change your password at any time. The director will see the date of the last change.", "Puede cambiar su contraseña en cualquier momento. El director verá la fecha del último cambio."),
        "Chanje modpas": ("Changer le mot de passe", "Change password", "Cambiar contraseña"),
        "Mesaj sa yo fè w konnen lè yo ba ou yon nouvo travay.": ("Ces messages vous informent lorsqu’une nouvelle tâche vous est attribuée.", "These messages notify you when you receive a new task.", "Estos mensajes le avisan cuando recibe una nueva tarea."),
        "Men travay Direktè oswa Ko-direktris la ba ou. Ou ka mete eta chak travay ajou.": ("Voici les tâches attribuées par le directeur ou la codirectrice. Vous pouvez mettre à jour le statut de chaque tâche.", "These are tasks assigned by the director or co-director. You can update each task's status.", "Estas son las tareas asignadas por el director o la codirectora. Puede actualizar el estado de cada tarea."),
        "Mete travay la ajou": ("Mettre à jour la tâche", "Update task", "Actualizar tarea"),
        "Ou poko resevwa okenn travay. Kontakte responsab ou.": ("Vous n’avez encore reçu aucune tâche. Contactez votre responsable.", "You have not received any tasks yet. Contact your manager.", "Todavía no ha recibido tareas. Contacte con su responsable."),
        "Atansyon: restorasyon sa a ranplase bazdone ak fichye lokal yo. Li pa modifye foto/videyo ki nan Supabase; fichye Supabase ki deja la yo rete san chanjman.": ("Attention : cette restauration remplace la base de données et les fichiers locaux. Elle ne modifie pas les photos/vidéos dans Supabase ; les fichiers déjà présents dans Supabase restent inchangés.", "Warning: this restore replaces the database and local files. It does not modify photos/videos in Supabase; existing Supabase files remain unchanged.", "Atención: esta restauración reemplaza la base de datos y los archivos locales. No modifica las fotos/vídeos de Supabase; los archivos existentes allí permanecen intactos."),
        "Lyen YouTube oswa Facebook (yon lyen sou chak liy)": ("Liens YouTube ou Facebook (un lien par ligne)", "YouTube or Facebook links (one link per line)", "Enlaces de YouTube o Facebook (un enlace por línea)"),
        "Montre pri a": ("Afficher le prix", "Show price", "Mostrar precio"),
        "Tit": ("Titre", "Title", "Título"),
        "Foto (JPG, PNG oswa WEBP; 5 MB maksimòm)": ("Photo (JPG, PNG ou WEBP ; 5 Mo maximum)", "Photo (JPG, PNG, or WEBP; 5 MB maximum)", "Foto (JPG, PNG o WEBP; máximo 5 MB)"),
        "Deskripsyon / omaj": ("Description / hommage", "Description / tribute", "Descripción / homenaje"),
        "Non": ("Nom", "Name", "Nombre"),
        "Non itilizatè / imel": ("Nom d’utilisateur / e-mail", "Username / email", "Nombre de usuario / correo electrónico"),
        "Dat limit (si genyen)": ("Date limite (facultative)", "Due date (if any)", "Fecha límite (si corresponde)"),
        "Non itilizatè a oswa modpas la pa kòrèk.": ("Le nom d’utilisateur ou le mot de passe est incorrect.", "The username or password is incorrect.", "El nombre de usuario o la contraseña no son correctos."),
        "Antre yon non itilizatè senp oswa yon adrès imel ki valab, ansanm ak non konplè a.": ("Saisissez un nom d’utilisateur simple ou une adresse e-mail valide, ainsi que le nom complet.", "Enter a simple username or valid email address, along with the full name.", "Introduzca un nombre de usuario sencillo o un correo electrónico válido, junto con el nombre completo."),
        "Modpas la dwe gen omwen 10 karaktè.": ("Le mot de passe doit contenir au moins 10 caractères.", "The password must be at least 10 characters long.", "La contraseña debe tener al menos 10 caracteres."),
        "Non itilizatè sa a deja egziste.": ("Ce nom d’utilisateur existe déjà.", "This username already exists.", "Este nombre de usuario ya existe."),
        "Kont anplwaye a kreye nan depatman ou.": ("Le compte de l’employé a été créé dans votre département.", "The employee account has been created in your department.", "La cuenta del empleado se ha creado en su departamento."),
        "Modpas la reset; ansyen sesyon an sispann mache.": ("Le mot de passe a été réinitialisé ; l’ancienne session est invalidée.", "The password was reset; the old session is no longer valid.", "La contraseña se restableció; la sesión anterior dejó de ser válida."),
        "Estati kont lan modifye.": ("Le statut du compte a été modifié.", "The account status has been changed.", "Se ha cambiado el estado de la cuenta."),
        "Tit travay la obligatwa.": ("Le titre de la tâche est obligatoire.", "The task title is required.", "El título de la tarea es obligatorio."),
        "Chwazi yon anplwaye aktif nan depatman ou.": ("Sélectionnez un employé actif de votre département.", "Select an active employee from your department.", "Seleccione un empleado activo de su departamento."),
        "Travay la bay anplwaye a.": ("La tâche a été attribuée à l’employé.", "The task has been assigned to the employee.", "La tarea se ha asignado al empleado."),
        "Modpas aktyèl la pa kòrèk.": ("Le mot de passe actuel est incorrect.", "The current password is incorrect.", "La contraseña actual es incorrecta."),
        "Nouvo modpas la dwe gen omwen 10 karaktè.": ("Le nouveau mot de passe doit contenir au moins 10 caractères.", "The new password must be at least 10 characters long.", "La nueva contraseña debe tener al menos 10 caracteres."),
        "De nouvo modpas yo pa menm.": ("Les deux nouveaux mots de passe ne correspondent pas.", "The two new passwords do not match.", "Las dos contraseñas nuevas no coinciden."),
        "Modpas ou chanje avèk siksè.": ("Votre mot de passe a été modifié avec succès.", "Your password was changed successfully.", "Su contraseña se cambió correctamente."),
        "Eta travay la mete ajou.": ("Le statut de la tâche a été mis à jour.", "The task status has been updated.", "Se ha actualizado el estado de la tarea."),
        "Ou dekonekte.": ("Vous êtes déconnecté.", "You have been logged out.", "Ha cerrado la sesión."),
        "Chwazi fichye ZIP sovgad la anvan.": ("Veuillez d’abord sélectionner le fichier ZIP de sauvegarde.", "Please select the backup ZIP file first.", "Seleccione primero el archivo ZIP de copia de seguridad."),
        "Fichye a dwe yon ZIP backup JAMES BUSINESS.": ("Le fichier doit être une archive ZIP de sauvegarde JAMES BUSINESS.", "The file must be a JAMES BUSINESS backup ZIP archive.", "El archivo debe ser un ZIP de copia de seguridad de JAMES BUSINESS."),
        "Ou dwe konfime ou konprann restorasyon an ap ranplase done aktyèl yo.": ("Vous devez confirmer que vous comprenez que la restauration remplacera les données actuelles.", "You must confirm that you understand the restore will replace the current data.", "Debe confirmar que entiende que la restauración reemplazará los datos actuales."),
        "Chwazi yon anplwaye ki gen kont aktif.": ("Sélectionnez un employé dont le compte est actif.", "Select an employee with an active account.", "Seleccione un empleado con una cuenta activa."),
        "Eta travay la modifye.": ("Le statut de la tâche a été modifié.", "The task status has been changed.", "Se ha cambiado el estado de la tarea."),
        "Antre yon non itilizatè senp oswa yon adrès imel ki valab.": ("Saisissez un nom d’utilisateur simple ou une adresse e-mail valide.", "Enter a simple username or valid email address.", "Introduzca un nombre de usuario sencillo o un correo electrónico válido."),
        "Gen yon ko-direktris/ko-direktè aktif deja. Revoke ansyen kont lan anvan.": ("Une codirectrice ou un codirecteur possède déjà un compte actif. Révoquez l’ancien compte d’abord.", "An active co-director account already exists. Revoke the previous account first.", "Ya existe una cuenta activa de codirector o codirectora. Revoque primero la cuenta anterior."),
        "Non itilizatè sa a deja egziste. Chwazi yon lòt.": ("Ce nom d’utilisateur existe déjà. Choisissez-en un autre.", "This username already exists. Choose another one.", "Este nombre de usuario ya existe. Elija otro."),
        "Kont la kreye. Bay moun nan non itilizatè ak modpas li an sekirite.": ("Le compte a été créé. Transmettez le nom d’utilisateur et le mot de passe de manière sécurisée.", "The account has been created. Share the username and password securely.", "La cuenta se ha creado. Comparta el nombre de usuario y la contraseña de forma segura."),
        "Verifye non konplè a ak non itilizatè/imèl la.": ("Vérifiez le nom complet et le nom d’utilisateur ou l’adresse e-mail.", "Check the full name and username/email address.", "Verifique el nombre completo y el nombre de usuario o correo electrónico."),
        "Non itilizatè/imèl sa a deja itilize. Chwazi yon lòt.": ("Ce nom d’utilisateur ou cette adresse e-mail est déjà utilisé. Choisissez-en un autre.", "This username/email is already in use. Choose another one.", "Este nombre de usuario o correo electrónico ya está en uso. Elija otro."),
        "Enfòmasyon kont lan modifye avèk siksè.": ("Les informations du compte ont été modifiées avec succès.", "The account information was updated successfully.", "La información de la cuenta se actualizó correctamente."),
        "Nouvo modpas la anrejistre. Ansyen sesyon kont sa a ap sispann mache.": ("Le nouveau mot de passe a été enregistré. Les anciennes sessions de ce compte seront invalidées.", "The new password has been saved. Previous sessions for this account will no longer work.", "La nueva contraseña se guardó. Las sesiones anteriores de esta cuenta dejarán de funcionar."),
        "Aksè kont sa a revoke. Moun nan pap kapab konekte ankò.": ("L’accès à ce compte a été révoqué. Cette personne ne pourra plus se connecter.", "Access to this account has been revoked. This person can no longer sign in.", "Se revocó el acceso a esta cuenta. Esta persona ya no podrá iniciar sesión."),
        "Gen yon lòt ko-direktè aktif deja.": ("Un autre codirecteur possède déjà un compte actif.", "Another active co-director account already exists.", "Ya existe otra cuenta activa de codirector."),
        "Kont la aktive ankò.": ("Le compte a été réactivé.", "The account has been reactivated.", "La cuenta se ha reactivado."),
        "Pri final la pa valab.": ("Le prix final n’est pas valide.", "The final price is invalid.", "El precio final no es válido."),
        "Non ak fonksyon manm ekip la obligatwa.": ("Le nom et le rôle du membre de l’équipe sont obligatoires.", "The team member’s name and role are required.", "El nombre y el cargo del miembro del equipo son obligatorios."),
        "Manm ekip la ajoute.": ("Le membre de l’équipe a été ajouté.", "The team member has been added.", "Se ha añadido al miembro del equipo."),
        "Enfòmasyon manm ekip la modifye.": ("Les informations du membre de l’équipe ont été modifiées.", "The team member’s information has been updated.", "Se ha actualizado la información del miembro del equipo."),
        "Manm ekip la efase.": ("Le membre de l’équipe a été supprimé.", "The team member has been deleted.", "Se ha eliminado al miembro del equipo."),
        "Chwazi seksyon an, mete yon tit ak yon foto.": ("Sélectionnez une section, ajoutez un titre et une photo.", "Select a section, add a title, and upload a photo.", "Seleccione una sección, añada un título y cargue una foto."),
        "Foto espesyal la pibliye.": ("La photo spéciale a été publiée.", "The special photo has been published.", "La foto especial se ha publicado."),
        "Chwazi yon seksyon epi antre yon tit ki valab.": ("Sélectionnez une section et saisissez un titre valide.", "Select a section and enter a valid title.", "Seleccione una sección e introduzca un título válido."),
        "Souvenir la modifye.": ("Le souvenir a été modifié.", "The memory has been updated.", "El recuerdo se ha actualizado."),
        "Foto espesyal la efase.": ("La photo spéciale a été supprimée.", "The special photo has been deleted.", "La foto especial se ha eliminado."),
        "Non pwodwi a obligatwa.": ("Le nom du produit est obligatoire.", "The product name is required.", "El nombre del producto es obligatorio."),
        "Pwodwi ajoute.": ("Le produit a été ajouté.", "The product has been added.", "El producto se ha añadido."),
        "Pwodwi a modifye.": ("Le produit a été modifié.", "The product has been updated.", "El producto se ha actualizado."),
        "Foto oswa videyo a efase.": ("La photo ou la vidéo a été supprimée.", "The photo or video has been deleted.", "La foto o el video se ha eliminado."),
        "Pwodwi efase.": ("Le produit a été supprimé.", "The product has been deleted.", "El producto se ha eliminado."),
        "Estati peman an mete ajou.": ("Le statut du paiement a été mis à jour.", "The payment status has been updated.", "Se ha actualizado el estado del pago."),
        "Kòmann lan make Livre. Resi kliyan an disponib kounye a.": ("La commande est marquée comme livrée. Le reçu du client est maintenant disponible.", "The order is marked as delivered. The customer’s receipt is now available.", "El pedido está marcado como entregado. El recibo del cliente ya está disponible."),
        "Enfòmasyon biznis la mete ajou.": ("Les informations de l’entreprise ont été mises à jour.", "The business information has been updated.", "La información del negocio se ha actualizado."),
    }
    def localize_html(value):
        if language == "ht":
            return Markup(value)
        index = {"fr": 0, "en": 1, "es": 2}.get(language, 0)
        for source in sorted(static_text, key=len, reverse=True):
            value = value.replace(source, static_text[source][index])
        return Markup(value)

    return {"biz": settings(), "admin_logged": bool(session.get("admin")),
            "current_role": session.get("role", ""), "display_text": display_text, "localize_html": localize_html,
            "current_name": session.get("full_name", "Direktè prensipal"),
            "lang": language, "languages": LANGUAGES, "t": translate}


@app.get("/language/<language>")
def set_language(language):
    if language not in LANGUAGES:
        abort(404)
    session["language"] = language
    return redirect(request.referrer or url_for("home"))


@app.get("/")
@limiter.exempt
def home():
    # Akèy dwe rete aksesib pou tout wòl; lyen prive retou yo nan meni an.
    with connect() as c:
        featured = c.execute(
            "SELECT * FROM products WHERE visible=1 ORDER BY id DESC LIMIT 3"
        ).fetchall()
        members = c.execute(
            "SELECT * FROM team_members WHERE visible=1 ORDER BY id DESC LIMIT 4"
        ).fetchall()
        admin_photos = c.execute(
            "SELECT * FROM special_gallery WHERE visible=1 AND category='admin' ORDER BY is_featured DESC, sort_order, id DESC LIMIT 6"
        ).fetchall()
    codirector_photo = next(
        (member for member in members
         if member["image"] and any(term in (member["role"] or "").casefold()
                                    for term in ("ko-direktris", "ko direktè", "co-director", "codirector"))),
        None,
    )
    return render_template("home.html", products=featured, members=members,
                           admin_photos=admin_photos, codirector_photo=codirector_photo)


@app.get("/boutik")
def shop():
    search = request.args.get("q", "").strip()[:80]
    category = request.args.get("category", "").strip()[:80]
    clauses = ["visible=1"]
    params = []
    if search:
        clauses.append("(LOWER(name) LIKE LOWER(?) OR LOWER(category) LIKE LOWER(?) OR LOWER(description) LIKE LOWER(?))")
        pattern = "%" + search + "%"
        params.extend((pattern, pattern, pattern))
    if category:
        clauses.append("category=?")
        params.append(category)
    with connect() as c:
        products = c.execute(
            "SELECT * FROM products WHERE " + " AND ".join(clauses) + " ORDER BY id DESC",
            tuple(params),
        ).fetchall()
        categories = c.execute(
            "SELECT DISTINCT category FROM products WHERE visible=1 AND TRIM(COALESCE(category,''))<>'' ORDER BY category"
        ).fetchall()
    return render_template("shop.html", products=products, search=search,
                           selected_category=category,
                           categories=[row["category"] for row in categories])


@app.route("/swivi", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def order_tracking():
    order = None
    searched = False
    if request.method == "POST":
        searched = True
        order_id = request.form.get("order_id", "").strip()
        phone_digits = re.sub(r"\D", "", request.form.get("phone", ""))
        if phone_digits.startswith("509") and len(phone_digits) == 11:
            phone_digits = phone_digits[3:]
        if not order_id.isdigit() or len(order_id) > 10 or len(phone_digits) != 8:
            flash(FINAL_TRANSLATIONS.get(session.get("language", "ht"), FINAL_TRANSLATIONS["ht"])["order_id_phone_error"], "error")
        else:
            with connect() as c:
                candidate = c.execute(
                    "SELECT id, customer, phone, items, status, payment_status, created_at, final_price, receipt_token "
                    "FROM orders WHERE id=?",
                    (int(order_id),),
                ).fetchone()
            stored_phone = re.sub(r"\D", "", candidate["phone"]) if candidate else ""
            if stored_phone.startswith("509") and len(stored_phone) == 11:
                stored_phone = stored_phone[3:]
            if candidate and len(stored_phone) == 8 and stored_phone == phone_digits:
                order = candidate
            else:
                flash(FINAL_TRANSLATIONS.get(session.get("language", "ht"), FINAL_TRANSLATIONS["ht"])["order_not_found"], "error")
    return render_template("tracking.html", order=order, searched=searched)


@app.get("/galri")
def gallery():
    with connect() as c:
        products = c.execute(
            "SELECT * FROM products WHERE visible=1 AND image<>'' ORDER BY id DESC"
        ).fetchall()
    return render_template("gallery.html", products=products)


@app.get("/galri-espesyal")
def special_gallery():
    language = session.get("language", "ht")
    gallery_labels = {
        "ht": {
            "admin": "Administratè", "wife": "Madanm mwen", "tribute": "Omaj espesyal",
            "birthday": "Anivèsè", "memories": "Souvni ak moman espesyal",
            "team": "Ekip JAMES BUSINESS", "achievements": "Reyalizasyon ak siksè",
        },
        "fr": {
            "admin": "Administrateur", "wife": "Mon épouse", "tribute": "Hommage spécial",
            "birthday": "Anniversaire", "memories": "Souvenirs et moments spéciaux",
            "team": "Équipe JAMES BUSINESS", "achievements": "Réalisations et réussites",
        },
        "en": {
            "admin": "Administrator", "wife": "My wife", "tribute": "Special tribute",
            "birthday": "Birthday", "memories": "Memories and special moments",
            "team": "JAMES BUSINESS Team", "achievements": "Achievements and successes",
        },
        "es": {
            "admin": "Administrador", "wife": "Mi esposa", "tribute": "Homenaje especial",
            "birthday": "Cumpleaños", "memories": "Recuerdos y momentos especiales",
            "team": "Equipo JAMES BUSINESS", "achievements": "Logros y éxitos",
        },
    }
    labels = gallery_labels.get(language, gallery_labels["ht"])
    with connect() as c:
        rows = c.execute("SELECT * FROM special_gallery WHERE visible=1 ORDER BY is_featured DESC, sort_order,id DESC").fetchall()
    sections = []
    for key, label in labels.items():
        items = [row for row in rows if row["category"] == key]
        if items:
            sections.append({"category": key, "label": label, "items": items})
    return render_template("special_gallery.html", gallery_sections=sections)


@app.get("/ekip")
def team():
    with connect() as c:
        members = c.execute("SELECT * FROM team_members WHERE visible=1 ORDER BY id DESC").fetchall()
    return render_template("team.html", members=members)


@app.get("/kontak")
def contact():
    with connect() as c:
        rows = c.execute(
            "SELECT full_name, department, whatsapp FROM staff_accounts "
            "WHERE active=1 AND contact_available=1 AND TRIM(whatsapp)<>'' "
            "ORDER BY CASE role WHEN 'codirector' THEN 0 WHEN 'manager' THEN 1 ELSE 2 END, full_name"
        ).fetchall()
    agents = []
    for row in rows:
        digits = re.sub(r"\D", "", row["whatsapp"] or "")
        if len(digits) == 8:
            digits = "509" + digits
        if digits.startswith("509") and len(digits) == 11:
            agents.append({"name": row["full_name"], "department": row["department"], "url": "https://wa.me/" + digits})
    return render_template("contact.html", contact_agents=agents)




def localized_message(creole, french, english=None, spanish=None):
    language = session.get("language", "ht")
    messages = {"ht": creole, "fr": french, "en": english or creole, "es": spanish or creole}
    return messages.get(language, creole)


def get_cart_products():
    cart = session.get("cart", {})
    if not isinstance(cart, dict):
        cart = {}
    clean = {}
    for key, value in cart.items():
        try:
            pid, qty = int(key), int(value)
            if pid > 0 and 1 <= qty <= 100:
                clean[str(pid)] = qty
        except (TypeError, ValueError):
            continue
    session["cart"] = clean
    if not clean:
        return []
    placeholders = ",".join("?" for _ in clean)
    with connect() as c:
        rows = c.execute(
            f"SELECT * FROM products WHERE visible=1 AND id IN ({placeholders})",
            tuple(int(k) for k in clean),
        ).fetchall()
    by_id = {str(row["id"]): row for row in rows}
    items = []
    for key, qty in clean.items():
        product = by_id.get(key)
        if product:
            items.append({"product": product, "quantity": qty})
    return items


@app.post("/panye/ajoute/<int:product_id>")
def cart_add(product_id):
    try:
        quantity = int(request.form.get("quantity", "1"))
    except (TypeError, ValueError):
        quantity = 1
    if not 1 <= quantity <= 100:
        flash(localized_message("Kantite a dwe ant 1 ak 100.", "La quantité doit être comprise entre 1 et 100.", "Quantity must be between 1 and 100.", "La cantidad debe estar entre 1 y 100."), "error")
        return redirect(request.referrer or url_for("shop"))
    with connect() as c:
        product = c.execute(
            "SELECT id FROM products WHERE id=? AND visible=1", (product_id,)
        ).fetchone()
    if not product:
        abort(404)
    cart = session.get("cart", {})
    if not isinstance(cart, dict):
        cart = {}
    try:
        current = int(cart.get(str(product_id), 0))
    except (TypeError, ValueError):
        current = 0
    cart[str(product_id)] = min(100, current + quantity)
    session["cart"] = cart
    flash(localized_message("Pwodwi a ajoute nan panye ou.", "Le produit a été ajouté à votre panier.", "The product was added to your cart.", "El producto se añadió a su carrito."), "success")
    return redirect(request.referrer or url_for("shop"))


@app.get("/panye")
def cart_view():
    items = get_cart_products()
    return render_template("cart.html", items=items)


@app.post("/panye/mete-ajou")
def cart_update():
    cart = {}
    for key, value in request.form.items():
        if not key.startswith("qty_"):
            continue
        try:
            pid = int(key[4:])
            qty = int(value)
            if pid > 0 and 1 <= qty <= 100:
                cart[str(pid)] = qty
        except (TypeError, ValueError):
            continue
    session["cart"] = cart
    flash(localized_message("Panye ou mete ajou.", "Votre panier a été mis à jour.", "Your cart has been updated.", "Su carrito se ha actualizado."), "success")
    return redirect(url_for("cart_view"))


@app.post("/panye/retire/<int:product_id>")
def cart_remove(product_id):
    cart = session.get("cart", {})
    if isinstance(cart, dict):
        cart.pop(str(product_id), None)
    session["cart"] = cart
    flash(localized_message("Pwodwi a retire nan panye a.", "Le produit a été retiré du panier.", "The product was removed from your cart.", "El producto se eliminó de su carrito."), "success")
    return redirect(url_for("cart_view"))


@app.post("/panye/vide")
def cart_clear():
    session["cart"] = {}
    flash(localized_message("Panye a vid kounye a.", "Votre panier est maintenant vide.", "Your cart is now empty.", "Su carrito está vacío."), "success")
    return redirect(url_for("cart_view"))


@app.route("/panye/kòmande", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def cart_checkout():
    items = get_cart_products()
    if not items:
        flash(localized_message("Panye ou vid. Ajoute pwodwi anvan ou kòmande.", "Votre panier est vide. Ajoutez des produits avant de passer commande.", "Your cart is empty. Add products before checking out.", "Su carrito está vacío. Añada productos antes de realizar el pedido."), "error")
        return redirect(url_for("shop"))
    if request.method == "POST":
        customer = request.form.get("customer", "").strip()[:100]
        phone = request.form.get("phone", "").strip()[:40]
        whatsapp = request.form.get("whatsapp", "").strip()[:40]
        if request.form.get("whatsapp_same") == "on":
            whatsapp = phone
        delivery_option = request.form.get("delivery_option", "delivery").strip()
        locality = request.form.get("locality", "").strip()[:120]
        address_detail = request.form.get("address_detail", "").strip()[:300]
        address = ("Pran nan lokal JAMES BUSINESS" if delivery_option == "pickup"
                   else f"Livrezon — {locality} — {address_detail}" if delivery_option == "delivery" and locality and address_detail
                   else "")
        method = request.form.get("method", "").strip()
        reference = request.form.get("reference", "").strip()[:100]
        payer_name = request.form.get("payer_name", "").strip()[:100]
        payer_phone = request.form.get("payer_phone", "").strip()[:40]
        message = request.form.get("customer_message", "").strip()[:1000]
        proof_file = request.files.get("proof_image")
        upload_error = check_image_upload(proof_file)
        valid_methods = ("MonCash", "NatCash", "Apre validasyon", "Lajan kach (nan men)")
        if not customer or not phone or not address:
            flash(localized_message("Tanpri ranpli non, telefòn ak adrès livrezon ou.", "Veuillez renseigner votre nom, votre téléphone et votre adresse de livraison.", "Please enter your name, phone number, and delivery address.", "Complete su nombre, teléfono y dirección de entrega."), "error")
        elif method not in valid_methods:
            flash(localized_message("Chwazi yon metòd peman ki valab.", "Veuillez choisir un mode de paiement valide.", "Please choose a valid payment method.", "Seleccione un método de pago válido."), "error")
        elif method in ("MonCash", "NatCash") and (not payer_name or not payer_phone or not reference or not proof_file):
            flash(localized_message("Pou MonCash/NatCash, ranpli enfòmasyon moun ki peye a, referans lan epi mete prèv peman an.", "Pour MonCash/NatCash, renseignez les coordonnées du payeur, la référence et joignez la preuve de paiement.", "For MonCash/NatCash, enter the payer's details and transaction reference, then attach payment proof.", "Para MonCash/NatCash, introduzca los datos del pagador y la referencia de la transacción, y adjunte el comprobante de pago."), "error")
        elif upload_error:
            flash(upload_error, "error")
        else:
            if method == "Lajan kach (nan men)":
                reference = payer_name = payer_phone = ""
                proof_file = None
            try:
                proof_image = save_image(proof_file, "payments")
            except ValueError as error:
                flash(str(error), "error")
                return render_template("cart_order.html", items=items)
            item_text = "; ".join(
                f'{entry["product"]["name"]} x {entry["quantity"]}'
                for entry in items
            )[:2000]
            receipt_token = secrets.token_urlsafe(32)
            with connect() as c:
                order_result = c.execute("""
                    INSERT INTO orders
                    (customer, phone, address, method, reference, items, total,
                     color, proposed_price, final_price, customer_message,
                     proof_image, payer_name, payer_phone, receipt_token, status, payment_status,
                     whatsapp, discovery_source, customer_rating, testimonial, testimonial_consent, would_recommend)
                    VALUES (?, ?, ?, ?, ?, ?, 0, '', 0, 0, ?, ?, ?, ?, ?, ?, 'An atant', ?, '', 0, '', 0, '')
                    RETURNING id
                """, (
                    customer, phone, address, method, reference, item_text, message,
                    proof_image, payer_name, payer_phone, receipt_token,
                    "À payer à la livraison" if method == "Lajan kach (nan men)" else "An atant",
                    whatsapp,
                ))
                order_id = order_result.fetchone()[0]
            try:
                send_admin_push("Nouvo kòmand JAMES BUSINESS", f"Kòmand #{order_id} — {customer} — {item_text}")
            except Exception:
                app.logger.exception("Could not queue push alert for order %s", order_id)
            session["cart"] = {}
            flash(localized_message(f"KÒMANN #{order_id} RESEVWA! Nou anrejistre tout pwodwi ki nan panye ou. Tann ekip JAMES BUSINESS konfime pri final la ak pwochen etap yo.", f"COMMANDE N° {order_id} REÇUE ! Tous les produits de votre panier ont été enregistrés. Attendez que l’équipe JAMES BUSINESS confirme le prix final et les prochaines étapes.", f"ORDER #{order_id} RECEIVED! All products in your cart have been recorded. Please wait for the JAMES BUSINESS team to confirm the final price and next steps.", f"¡PEDIDO N.º {order_id} RECIBIDO! Hemos registrado todos los productos de su carrito. Espere a que el equipo de JAMES BUSINESS confirme el precio final y los siguientes pasos."), "success")
            return redirect(url_for("customer_receipt", token=receipt_token))
    return render_template("cart_order.html", items=items)


@app.get("/product/<int:product_id>")
def product_detail(product_id):
    with connect() as c:
        product = c.execute(
            "SELECT * FROM products WHERE id=? AND visible=1",
            (product_id,),
        ).fetchone()
        media = c.execute(
            "SELECT * FROM product_media WHERE product_id=? ORDER BY sort_order,id",
            (product_id,),
        ).fetchall()
    if not product:
        abort(404)
    return render_template("product.html", product=product, media=media)


@app.route("/commande/<int:product_id>", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def order(product_id):
    with connect() as c:
        product = c.execute(
            "SELECT * FROM products WHERE id=? AND visible=1",
            (product_id,),
        ).fetchone()
    if not product:
        abort(404)

    if request.method == "POST":
        customer = request.form.get("customer", "").strip()[:100]
        phone = request.form.get("phone", "").strip()[:40]
        delivery_option = request.form.get("delivery_option", "delivery").strip()
        locality = request.form.get("locality", "").strip()[:120]
        address_detail = request.form.get("address_detail", "").strip()[:300]
        address = ("Pran nan lokal JAMES BUSINESS" if delivery_option == "pickup"
                   else f"Livrezon — {locality} — {address_detail}" if delivery_option == "delivery" and locality and address_detail
                   else "")
        color = request.form.get("color", "").strip()[:80]
        customer_message = request.form.get("customer_message", "").strip()[:1000]
        method = request.form.get("method", "").strip()
        reference = request.form.get("reference", "").strip()[:100]
        payer_name = request.form.get("payer_name", "").strip()[:100]
        payer_phone = request.form.get("payer_phone", "").strip()[:40]
        whatsapp = request.form.get("whatsapp", "").strip()[:40]
        if request.form.get("whatsapp_same") == "on":
            whatsapp = phone
        if not whatsapp:
            whatsapp = phone
        discovery_source = request.form.get("discovery_source", "").strip()[:40]
        rating_raw = request.form.get("customer_rating", "0").strip()
        try:
            customer_rating = int(rating_raw or 0)
            if customer_rating not in (0, 1, 2, 3, 4, 5):
                customer_rating = -1
        except ValueError:
            customer_rating = -1
        testimonial = request.form.get("testimonial", "").strip()[:1000]
        testimonial_consent = 1 if request.form.get("testimonial_consent") == "on" else 0
        would_recommend = request.form.get("would_recommend", "").strip()
        quantity_raw = request.form.get("quantity", "").strip()
        quantity_valid = True
        try:
            quantity = int(quantity_raw)
            if quantity < 1 or quantity > 100:
                quantity_valid = False
        except (TypeError, ValueError):
            quantity = 0
            quantity_valid = False
        try:
            proposed_price = max(0, int(request.form.get("proposed_price", "0") or 0))
        except ValueError:
            proposed_price = 0

        proof_file = request.files.get("proof_image")
        upload_error = check_image_upload(proof_file)
        if not customer or not phone or not address:
            flash(localized_message("Kòmann pa voye: tanpri ranpli non konplè, telefòn ak adrès livrezon ou.", "Commande non envoyée : veuillez renseigner votre nom complet, votre téléphone et votre adresse de livraison.", "Order not sent: please enter your full name, phone number, and delivery address.", "Pedido no enviado: introduzca su nombre completo, teléfono y dirección de entrega."), "error")
        elif not quantity_valid:
            flash(localized_message("Kòmann pa voye: kantite a obligatwa epi li dwe ant 1 ak 100.", "Commande non envoyée : la quantité est obligatoire et doit être comprise entre 1 et 100.", "Order not sent: quantity is required and must be between 1 and 100.", "Pedido no enviado: la cantidad es obligatoria y debe estar entre 1 y 100."), "error")
        elif method not in ("MonCash", "NatCash", "Apre validasyon", "Lajan kach (nan men)"):
            flash(localized_message("Kòmann pa voye: tanpri chwazi yon metòd peman ki valab.", "Commande non envoyée : veuillez choisir un mode de paiement valide.", "Order not sent: please choose a valid payment method.", "Pedido no enviado: seleccione un método de pago válido."), "error")
        elif customer_rating == -1:
            flash(localized_message("Kòmann pa voye: chwazi yon nòt ant 1 ak 5 etwal, oswa kite chan an vid.", "Commande non envoyée : choisissez une note de 1 à 5 étoiles ou laissez ce champ vide.", "Order not sent: choose a rating from 1 to 5 stars, or leave this field blank.", "Pedido no enviado: elija una valoración de 1 a 5 estrellas o deje este campo en blanco."), "error")
        elif discovery_source not in ("", "Facebook", "WhatsApp", "TikTok", "Google", "Zanmi/Fanmi", "Kliyan deja achte", "Lòt"):
            flash(localized_message("Kòmann pa voye: chwazi yon sous referans ki valab.", "Commande non envoyée : veuillez choisir une source de recommandation valide.", "Order not sent: please choose a valid referral source.", "Pedido no enviado: seleccione una fuente de referencia válida."), "error")
        elif would_recommend not in ("", "Wi", "Non"):
            flash(localized_message("Kòmann pa voye: repons rekòmandasyon an pa valab.", "Commande non envoyée : la réponse concernant la recommandation n’est pas valide.", "Order not sent: the recommendation response is invalid.", "Pedido no enviado: la respuesta sobre la recomendación no es válida."), "error")
        elif method in ("MonCash", "NatCash") and (not payer_name or not payer_phone or not reference):
            flash(localized_message("Kòmann pa voye: pou MonCash/NatCash, antre non ak telefòn moun ki peye a ansanm ak referans tranzaksyon an.", "Commande non envoyée : pour MonCash/NatCash, indiquez le nom et le téléphone du payeur ainsi que la référence de transaction.", "Order not sent: for MonCash/NatCash, enter the payer's name, phone number, and transaction reference.", "Pedido no enviado: para MonCash/NatCash, introduzca el nombre, teléfono del pagador y la referencia de la transacción."), "error")
        elif method in ("MonCash", "NatCash") and not proof_file:
            flash(localized_message("Kòmann pa voye: si ou chwazi MonCash oswa NatCash, ou dwe mete foto prèv peman an.", "Commande non envoyée : si vous choisissez MonCash ou NatCash, vous devez joindre une preuve de paiement.", "Order not sent: if you choose MonCash or NatCash, you must attach payment proof.", "Pedido no enviado: si elige MonCash o NatCash, debe adjuntar el comprobante de pago."), "error")
        elif upload_error:
            flash(upload_error, "error")
        else:
            if method == "Lajan kach (nan men)":
                reference = ""
                payer_name = ""
                payer_phone = ""
                proof_file = None
            try:
                proof_image = save_image(proof_file, "payments")
            except ValueError as error:
                flash(str(error), "error")
                return render_template("order.html", p=product)
            with connect() as c:
                order_result = c.execute("""
                    INSERT INTO orders
                    (customer, phone, address, method, reference, items, total,
                     color, proposed_price, final_price, customer_message,
                     proof_image, payer_name, payer_phone, receipt_token, status, payment_status,
                     whatsapp, discovery_source, customer_rating, testimonial, testimonial_consent, would_recommend)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, 'An atant', ?, ?, ?, ?, ?, ?)
                    RETURNING id
                """, (
                    customer, phone, address, method, reference,
                    f'{product["name"]} x {quantity}', 0,
                    color, proposed_price, customer_message, proof_image,
                    payer_name, payer_phone, secrets.token_urlsafe(32),
                    "À payer à la livraison" if method == "Lajan kach (nan men)" else "An atant",
                    whatsapp, discovery_source, customer_rating, testimonial, testimonial_consent, would_recommend,
                ))
                order_id = order_result.fetchone()[0]
            try:
                send_admin_push("Nouvo kòmand JAMES BUSINESS", f"Kòmand #{order_id} — {customer} — {product['name']} x {quantity}")
            except Exception:
                app.logger.exception("Could not queue push alert for order %s", order_id)
            flash(localized_message(f"KÒMANN #{order_id} RESEVWA! Mèsi paske ou chwazi JAMES BUSINESS. Nou anrejistre demann ou an. Tanpri tann repons ekip nou an pou konfimasyon pri final la ak pwochen etap yo.", f"COMMANDE N° {order_id} REÇUE ! Merci d’avoir choisi JAMES BUSINESS. Votre demande a été enregistrée. Veuillez attendre la réponse de notre équipe pour la confirmation du prix final et des prochaines étapes.", f"ORDER #{order_id} RECEIVED! Thank you for choosing JAMES BUSINESS. Your request has been recorded. Please wait for our team to confirm the final price and next steps.", f"¡PEDIDO N.º {order_id} RECIBIDO! Gracias por elegir JAMES BUSINESS. Hemos registrado su solicitud. Espere la respuesta de nuestro equipo para confirmar el precio final y los siguientes pasos."), "success")
            return redirect(url_for("home"))
    return render_template("order.html", p=product)


@app.route("/anplwaye/login", methods=["GET", "POST"], endpoint="employee_login")
@app.route("/responsab/login", methods=["GET", "POST"], endpoint="manager_login")
@app.route("/ko-direktris/login", methods=["GET", "POST"], endpoint="codirector_login")
@app.route("/login", methods=["GET", "POST"])
@limiter.limit("15 per 5 minutes", key_func=lambda: f"{get_remote_address()}:{request.path}")
def login():
    codirector_login_mode = request.path.startswith("/ko-direktris/")
    employee_login_mode = request.path.startswith("/anplwaye/")
    manager_login_mode = request.path.startswith("/responsab/")
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()[:60]
        password = request.form.get("password", "")
        if username == "directeur" and ADMIN_PASSWORD and secrets.compare_digest(password, ADMIN_PASSWORD):
            if codirector_login_mode or employee_login_mode or manager_login_mode:
                flash("Cette page est réservée à un compte du personnel.", "error")
                return redirect(url_for("login"))
            session.clear()
            session.update({"admin": True, "role": "owner",
                            "full_name": "Direktè prensipal",
                            "auth_session_version": AUTH_SESSION_VERSION,
                            "authenticated_at": datetime.now(timezone.utc).timestamp(),
                            "last_activity_at": datetime.now(timezone.utc).timestamp()})
            session.permanent = False
            return redirect(url_for("admin"))
        with connect() as c:
            account = c.execute(
                "SELECT * FROM staff_accounts WHERE username=? AND active=1",
                (username,),
            ).fetchone()
        if account and check_password_hash(account["password_hash"], password):
            expected_roles = (
                ("codirector",) if codirector_login_mode else
                ("employee", "manager") if employee_login_mode else
                ("manager",) if manager_login_mode else None
            )
            if expected_roles and account["role"] not in expected_roles:
                flash("Ce compte n’a pas accès à cet espace de travail. Utilisez le lien du personnel qui correspond à votre compte.", "error")
                return redirect(url_for(
                    "codirector_login" if codirector_login_mode else
                    "employee_login" if employee_login_mode else
                    "manager_login"
                ))
            if account["role"] in ("codirector", "employee", "manager") and not expected_roles:
                target = {
                    "codirector": "codirector_login",
                    "employee": "employee_login",
                    "manager": "manager_login",
                }[account["role"]]
                flash("Connectez-vous depuis l’espace sécurisé correspondant à votre rôle.", "info")
                return redirect(url_for(target))
            session.clear()
            session.update({
                "admin": True, "role": account["role"],
                "user_id": account["id"], "full_name": account["full_name"],
                "department": account["department"],
                "password_changed_at": account["password_changed_at"],
                "auth_session_version": AUTH_SESSION_VERSION,
                "authenticated_at": datetime.now(timezone.utc).timestamp(),
                "last_activity_at": datetime.now(timezone.utc).timestamp(),
            })
            session.permanent = False
            if account["role"] == "employee":
                return redirect(url_for("employee_dashboard"))
            if account["role"] == "manager":
                return redirect(url_for("manager_dashboard"))
            if account["role"] == "codirector":
                return redirect(url_for("codirector_dashboard"))
            return redirect(url_for("admin"))
        flash("Non itilizatè a oswa modpas la pa kòrèk.", "error")
    return render_template(
        "login.html",
        codirector_login_mode=codirector_login_mode,
        employee_login_mode=employee_login_mode,
        manager_login_mode=manager_login_mode,
    )


def codirector_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin") or not account_is_active():
            session.clear()
            return redirect(url_for("codirector_login", next=request.path))
        if session.get("role") != "codirector":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


@app.get("/ko-direktris/logout")
def codirector_logout():
    session.clear()
    flash("Vous êtes déconnectée de votre espace.", "success")
    return redirect(url_for("codirector_login"))


@app.get("/ko-direktris")
@codirector_required
def codirector_dashboard():
    staff_id = session.get("user_id")
    with connect() as c:
        tasks = c.execute(
            "SELECT * FROM staff_tasks WHERE assigned_to=? ORDER BY id DESC",
            (staff_id,),
        ).fetchall()
        notifications = c.execute(
            "SELECT * FROM staff_notifications WHERE staff_id=? ORDER BY id DESC LIMIT 10",
            (staff_id,),
        ).fetchall()
        # The co-director has cross-department visibility, while the general
        # manager remains responsible for day-to-day department coordination.
        oversight_staff = c.execute(
            "SELECT id, full_name, role, department, active FROM staff_accounts "
            "WHERE role IN ('employee','manager') ORDER BY department, full_name"
        ).fetchall()
        oversight_tasks = c.execute("""
            SELECT staff_tasks.*, staff_accounts.full_name AS assignee,
                   staff_accounts.department AS assignee_department
            FROM staff_tasks JOIN staff_accounts ON staff_accounts.id=staff_tasks.assigned_to
            ORDER BY staff_tasks.id DESC LIMIT 100
        """).fetchall()
        reports = c.execute("""
            SELECT staff_task_reports.*, staff_tasks.title AS task_title,
                   staff_accounts.full_name AS employee_name,
                   staff_accounts.department AS employee_department
            FROM staff_task_reports
            JOIN staff_tasks ON staff_tasks.id=staff_task_reports.task_id
            JOIN staff_accounts ON staff_accounts.id=staff_task_reports.staff_id
            WHERE staff_accounts.role='employee'
            ORDER BY staff_task_reports.id DESC LIMIT 150
        """).fetchall()
        codirector_photos = c.execute(
            "SELECT * FROM special_gallery WHERE category='codirector' ORDER BY id DESC"
        ).fetchall()
        products = c.execute(
            "SELECT id, name, category, price, price_currency, visible FROM products ORDER BY id DESC LIMIT 30"
        ).fetchall()
    return render_template("codirector.html", tasks=tasks, notifications=notifications,
                           oversight_staff=oversight_staff, oversight_tasks=oversight_tasks,
                           reports=reports, codirector_photos=codirector_photos,
                           products=products)


@app.post("/ko-direktris/product")
@codirector_required
def codirector_add_product():
    name = request.form.get("name", "").strip()[:120]
    if not name:
        flash("Non pwodwi a obligatwa.", "error")
        return redirect(url_for("codirector_dashboard") + "#pwodwi")
    try:
        price = max(0, float(request.form.get("price", "0")))
    except (TypeError, ValueError):
        price = 0
    price_currency = request.form.get("price_currency", "GDS").upper()
    if price_currency not in ("GDS", "USD"):
        price_currency = "GDS"
    try:
        stock = max(0, int(request.form.get("stock", "0")))
    except (TypeError, ValueError):
        stock = 0
    image_file = request.files.get("image")
    upload_error = check_image_upload(image_file)
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("codirector_dashboard") + "#pwodwi")
    try:
        image = save_image(image_file, "products")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("codirector_dashboard") + "#pwodwi")
    with connect() as c:
        result = c.execute("""
            INSERT INTO products
            (name, category, description, price, stock, image, visible, price_visible, price_currency, approval_status)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, 'pending')
            RETURNING id
        """, (
            name, request.form.get("category", "")[:80],
            request.form.get("description", "")[:1000],
            price, stock, image,
            1 if request.form.get("price_visible") == "on" else 0,
            price_currency,
        ))
        try:
            save_product_media(c, result.fetchone()[0])
        except ValueError as error:
            c.rollback()
            flash(str(error), "error")
            return redirect(url_for("codirector_dashboard") + "#pwodwi")
    send_admin_push("Nouvo pwodwi pou verifye", f"{name} ap tann apwobasyon ou.", "/admin#apwobasyon")
    flash("Pwodwi a voye bay administrasyon an. Li ap parèt sou sit la sèlman apre apwobasyon.", "success")
    return redirect(url_for("codirector_dashboard") + "#pwodwi")


@app.post("/ko-direktris/photos")
@codirector_required
def codirector_add_photo():
    title = request.form.get("title", "").strip()[:140]
    description = request.form.get("description", "").strip()[:1200]
    event_date = request.form.get("event_date", "").strip()[:10]
    image_file = request.files.get("image")
    if not title or not image_file or not image_file.filename:
        flash("Mete yon tit epi chwazi yon foto.", "error")
        return redirect(url_for("codirector_dashboard") + "#foto-mwen")
    error = check_image_upload(image_file)
    if error:
        flash(error, "error")
        return redirect(url_for("codirector_dashboard") + "#foto-mwen")
    try:
        image = save_image(image_file, "special-gallery")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("codirector_dashboard") + "#foto-mwen")
    with connect() as c:
        c.execute(
            "INSERT INTO special_gallery(category,title,description,event_date,image,visible,is_featured) VALUES('codirector',?,?,?,?,0,0)",
            (title, description, event_date, image),
        )
    flash("Foto ou a byen resevwa. Tanpri tann administrasyon an verifye epi apwouve li anvan li parèt piblikman.", "success")
    return redirect(url_for("codirector_dashboard") + "#foto-mwen")


@app.post("/ko-direktris/photos/<int:item_id>/delete")
@codirector_required
def codirector_delete_photo(item_id):
    with connect() as c:
        row = c.execute(
            "SELECT image FROM special_gallery WHERE id=? AND category='codirector'",
            (item_id,),
        ).fetchone()
        if not row:
            abort(404)
        c.execute(
            "DELETE FROM special_gallery WHERE id=? AND category='codirector'",
            (item_id,),
        )
    remove_local_upload(row["image"])
    flash("Foto a retire nan espas Ko-direktris la.", "success")
    return redirect(url_for("codirector_dashboard") + "#foto-mwen")


@app.post("/ko-direktris/task/<int:task_id>")
@codirector_required
def codirector_update_task(task_id):
    status = request.form.get("status", "")
    if status not in ("An atant", "An kou", "Fini"):
        abort(400)
    with connect() as c:
        result = c.execute(
            "UPDATE staff_tasks SET status=? WHERE id=? AND assigned_to=?",
            (status, task_id, session.get("user_id")),
        )
        if result.rowcount == 0:
            abort(404)
    flash("Eta travay la mete ajou.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.post("/ko-direktris/tasks")
@codirector_required
def codirector_create_task():
    title = request.form.get("title", "").strip()[:160]
    description = request.form.get("description", "").strip()[:1000]
    due_date = request.form.get("due_date", "").strip()[:16]
    try:
        assigned_to = int(request.form.get("assigned_to", "0"))
    except ValueError:
        assigned_to = 0
    if not title:
        flash("Tit travay la obligatwa.", "error")
        return redirect(url_for("codirector_dashboard"))
    with connect() as c:
        person = c.execute(
            "SELECT id, full_name FROM staff_accounts WHERE id=? AND active=1 AND role IN ('employee','manager')",
            (assigned_to,),
        ).fetchone()
        if not person:
            flash("Chwazi yon responsab oswa anplwaye aktif.", "error")
            return redirect(url_for("codirector_dashboard"))
        result = c.execute(
            "INSERT INTO staff_tasks(title, description, assigned_to, due_date) VALUES(?,?,?,?) RETURNING id",
            (title, description, assigned_to, due_date),
        )
        task_id = result.fetchone()[0]
        c.execute(
            "INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,?)",
            (assigned_to, f"Nouvo travay direksyon an ba ou: {title}", task_id),
        )
    flash(f"Travay la bay {person['full_name']}.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.post("/ko-direktris/tasks/<int:task_id>")
@codirector_required
def codirector_manage_task(task_id):
    status = request.form.get("status", "")
    if status not in ("An atant", "An kou", "Fini"):
        abort(400)
    with connect() as c:
        result = c.execute("UPDATE staff_tasks SET status=? WHERE id=?", (status, task_id))
        if result.rowcount == 0:
            abort(404)
    flash("Eta travay la mete ajou.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.post("/ko-direktris/staff/<int:staff_id>/password")
@codirector_required
def codirector_reset_staff_password(staff_id):
    password = request.form.get("password", "")
    if len(password) < 10:
        flash("Nouvo modpas la dwe gen omwen 10 karaktè.", "error")
        return redirect(url_for("codirector_dashboard"))
    with connect() as c:
        result = c.execute(
            "UPDATE staff_accounts SET password_hash=?, password_changed_at=? "
            "WHERE id=? AND role IN ('employee','manager')",
            (generate_password_hash(password), utc_timestamp_text(), staff_id),
        )
        if result.rowcount == 0:
            abort(404)
    flash("Modpas kont lan reset; ansyen sesyon an sispann mache.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.post("/ko-direktris/staff/<int:staff_id>/toggle")
@codirector_required
def codirector_toggle_staff(staff_id):
    with connect() as c:
        person = c.execute(
            "SELECT active, full_name FROM staff_accounts WHERE id=? AND role IN ('employee','manager')",
            (staff_id,),
        ).fetchone()
        if not person:
            abort(404)
        new_active = 0 if person["active"] else 1
        c.execute("UPDATE staff_accounts SET active=? WHERE id=?", (new_active, staff_id))
    flash("Kont la aktive." if new_active else "Aksè kont la bloke.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.post("/ko-direktris/modpas")
@codirector_required
def codirector_change_password():
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    with connect() as c:
        account = c.execute(
            "SELECT password_hash FROM staff_accounts WHERE id=? AND role='codirector' AND active=1",
            (session.get("user_id"),),
        ).fetchone()
        if not account or not check_password_hash(account["password_hash"], current_password):
            flash("Modpas aktyèl la pa kòrèk.", "error")
            return redirect(url_for("codirector_dashboard"))
        if len(new_password) < 10:
            flash("Nouvo modpas la dwe gen omwen 10 karaktè.", "error")
            return redirect(url_for("codirector_dashboard"))
        if new_password != confirm_password:
            flash("De nouvo modpas yo pa menm.", "error")
            return redirect(url_for("codirector_dashboard"))
        c.execute(
            "UPDATE staff_accounts SET password_hash=?, password_changed_at=? WHERE id=?",
            (generate_password_hash(new_password), utc_timestamp_text(), session.get("user_id")),
        )
        changed = c.execute(
            "SELECT password_changed_at FROM staff_accounts WHERE id=?",
            (session.get("user_id"),),
        ).fetchone()
    session["password_changed_at"] = changed["password_changed_at"]
    flash("Modpas ou chanje avèk siksè.", "success")
    return redirect(url_for("codirector_dashboard"))


@app.get("/responsab/logout")
def manager_logout():
    session.clear()
    flash("Ou dekonekte.", "success")
    return redirect(url_for("manager_login"))


@app.get("/responsab")
@manager_required
def manager_dashboard():
    department = session.get("department", "")
    with connect() as c:
        staff = c.execute(
            "SELECT id, username, full_name, department, active, password_changed_at "
            "FROM staff_accounts WHERE role='employee' AND department=? ORDER BY full_name",
            (department,),
        ).fetchall()
        tasks = c.execute("""
            SELECT staff_tasks.*, staff_accounts.full_name AS assignee
            FROM staff_tasks JOIN staff_accounts ON staff_accounts.id=staff_tasks.assigned_to
            WHERE staff_accounts.department=? AND staff_accounts.role='employee'
            ORDER BY staff_tasks.id DESC LIMIT 100
        """, (department,)).fetchall()
        own_tasks = c.execute(
            "SELECT * FROM staff_tasks WHERE assigned_to=? ORDER BY id DESC LIMIT 100",
            (session.get("user_id"),),
        ).fetchall()
        reports = c.execute("""
            SELECT staff_task_reports.*, staff_tasks.title AS task_title,
                   staff_accounts.full_name AS employee_name
            FROM staff_task_reports
            JOIN staff_tasks ON staff_tasks.id=staff_task_reports.task_id
            JOIN staff_accounts ON staff_accounts.id=staff_task_reports.staff_id
            WHERE staff_accounts.department=? AND staff_accounts.role='employee'
            ORDER BY staff_task_reports.id DESC LIMIT 100
        """, (department,)).fetchall()
    return render_template("manager.html", staff=staff, tasks=tasks,
                           own_tasks=own_tasks, reports=reports, department=department)


@app.post("/responsab/task/<int:task_id>")
@manager_required
def manager_update_assigned_task(task_id):
    status = request.form.get("status", "")
    if status not in ("An atant", "An kou", "Fini"):
        abort(400)
    with connect() as c:
        result = c.execute(
            "UPDATE staff_tasks SET status=? WHERE id=? AND assigned_to=?",
            (status, task_id, session.get("user_id")),
        )
        if result.rowcount == 0:
            abort(404)
    flash("Eta travay ou resevwa a mete ajou.", "success")
    return redirect(url_for("manager_dashboard"))


@app.post("/responsab/staff")
@manager_required
def manager_add_staff():
    username = request.form.get("username", "").strip().lower()[:60]
    full_name = request.form.get("full_name", "").strip()[:120]
    password = request.form.get("password", "")
    department = session.get("department", "")
    if not valid_staff_username(username) or not full_name:
        flash("Antre yon non itilizatè senp oswa yon adrès imel ki valab, ansanm ak non konplè a.", "error")
        return redirect(url_for("manager_dashboard"))
    if len(password) < 10:
        flash("Modpas la dwe gen omwen 10 karaktè.", "error")
        return redirect(url_for("manager_dashboard"))
    try:
        with connect() as c:
            c.execute("""
                INSERT INTO staff_accounts
                (username, full_name, role, department, password_hash, password_changed_at)
                VALUES (?, ?, 'employee', ?, ?, CURRENT_TIMESTAMP)
            """, (username, full_name, department, generate_password_hash(password)))
    except integrity_error_types(sqlite3.IntegrityError):
        flash("Non itilizatè sa a deja egziste.", "error")
        return redirect(url_for("manager_dashboard"))
    flash("Kont anplwaye a kreye nan depatman ou.", "success")
    return redirect(url_for("manager_dashboard"))


@app.post("/responsab/staff/<int:staff_id>/password")
@manager_required
def manager_reset_staff_password(staff_id):
    password = request.form.get("password", "")
    if len(password) < 10:
        flash("Modpas la dwe gen omwen 10 karaktè.", "error")
        return redirect(url_for("manager_dashboard"))
    with connect() as c:
        result = c.execute("""
            UPDATE staff_accounts
            SET password_hash=?, password_changed_at=?
            WHERE id=? AND role='employee' AND department=?
        """, (generate_password_hash(password), utc_timestamp_text(), staff_id, session.get("department", "")))
        if result.rowcount == 0:
            abort(404)
    flash("Modpas la reset; ansyen sesyon an sispann mache.", "success")
    return redirect(url_for("manager_dashboard"))


@app.post("/responsab/staff/<int:staff_id>/toggle")
@manager_required
def manager_toggle_staff(staff_id):
    with connect() as c:
        person = c.execute("""
            SELECT active FROM staff_accounts
            WHERE id=? AND role='employee' AND department=?
        """, (staff_id, session.get("department", ""))).fetchone()
        if not person:
            abort(404)
        c.execute("UPDATE staff_accounts SET active=? WHERE id=?",
                  (0 if person["active"] else 1, staff_id))
    flash("Estati kont lan modifye.", "success")
    return redirect(url_for("manager_dashboard"))


@app.post("/responsab/tasks")
@manager_required
def manager_create_task():
    title = request.form.get("title", "").strip()[:160]
    description = request.form.get("description", "").strip()[:1000]
    due_date = ""
    try:
        amount = int(request.form.get("deadline_amount", "0"))
    except (TypeError, ValueError):
        amount = 0
    unit = request.form.get("deadline_unit", "days")
    if amount < 0 or amount > 10000 or unit not in ("hours", "days", "weeks", "months"):
        flash("Verifye kantite ak inite delè a.", "error")
        return redirect(url_for("manager_dashboard"))
    if amount:
        now_local = datetime.now(ZoneInfo("America/Port-au-Prince"))
        if unit == "hours":
            deadline = now_local + timedelta(hours=amount)
        elif unit == "days":
            deadline = now_local + timedelta(days=amount)
        elif unit == "weeks":
            deadline = now_local + timedelta(weeks=amount)
        else:
            month_index = now_local.month - 1 + amount
            year, month = now_local.year + month_index // 12, month_index % 12 + 1
            import calendar
            deadline = now_local.replace(year=year, month=month, day=min(now_local.day, calendar.monthrange(year, month)[1]))
        due_date = deadline.isoformat(timespec="minutes")
    try:
        assigned_to = int(request.form.get("assigned_to", "0"))
    except ValueError:
        assigned_to = 0
    if not title:
        flash("Tit travay la obligatwa.", "error")
        return redirect(url_for("manager_dashboard"))
    with connect() as c:
        person = c.execute("""
            SELECT id, full_name FROM staff_accounts
            WHERE id=? AND active=1 AND role='employee' AND department=?
        """, (assigned_to, session.get("department", ""))).fetchone()
        if not person:
            flash("Chwazi yon anplwaye aktif nan depatman ou.", "error")
            return redirect(url_for("manager_dashboard"))
        task_result = c.execute("""
            INSERT INTO staff_tasks(title, description, assigned_to, due_date)
            VALUES(?,?,?,?) RETURNING id
        """, (title, description, assigned_to, due_date))
        task_id = task_result.fetchone()[0]
        c.execute(
            "INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,?)",
            (assigned_to, f"Nouvo travay: {title}. Delè: {due_date or 'Pa fikse'}.", task_id),
        )
        c.execute(
            "INSERT INTO staff_task_events(task_id, event_type, message) VALUES(?,?,?)",
            (task_id, "Bay travay", f"Nouvo travay bay {person['full_name']}: {title}. Dat limit: {due_date or 'Pa fikse'}."),
        )
    flash(f"Travay « {title} » bay {person['full_name']}. Dat limit: {due_date or 'Pa fikse'}.", "success")
    return redirect(url_for("manager_dashboard"))


@app.get("/anplwaye/logout")
def employee_logout():
    session.clear()
    flash("Ou dekonekte.", "success")
    return redirect(url_for("employee_login"))


@app.get("/anplwaye")
def employee_dashboard():
    if not session.get("admin") or session.get("role") != "employee" or not account_is_active():
        session.clear()
        return redirect(url_for("employee_login"))
    with connect() as c:
        tasks = c.execute(
            "SELECT * FROM staff_tasks WHERE assigned_to=? ORDER BY id DESC",
            (session["user_id"],),
        ).fetchall()
        notifications = c.execute(
            "SELECT * FROM staff_notifications WHERE staff_id=? ORDER BY id DESC LIMIT 10",
            (session["user_id"],),
        ).fetchall()
        reports = c.execute("""
            SELECT staff_task_reports.*, staff_tasks.title AS task_title
            FROM staff_task_reports JOIN staff_tasks ON staff_tasks.id=staff_task_reports.task_id
            WHERE staff_task_reports.staff_id=? ORDER BY staff_task_reports.id DESC LIMIT 50
        """, (session["user_id"],)).fetchall()
    return render_template("employee.html", tasks=tasks, notifications=notifications, reports=reports)


@app.post("/anplwaye/modpas")
def employee_change_password():
    if not session.get("admin") or session.get("role") != "employee" or not account_is_active():
        session.clear()
        return redirect(url_for("employee_login"))
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    with connect() as c:
        account = c.execute(
            "SELECT password_hash FROM staff_accounts WHERE id=? AND active=1",
            (session["user_id"],),
        ).fetchone()
        if not account or not check_password_hash(account["password_hash"], current_password):
            flash("Modpas aktyèl la pa kòrèk.", "error")
            return redirect(url_for("employee_dashboard"))
        if len(new_password) < 10:
            flash("Nouvo modpas la dwe gen omwen 10 karaktè.", "error")
            return redirect(url_for("employee_dashboard"))
        if new_password != confirm_password:
            flash("De nouvo modpas yo pa menm.", "error")
            return redirect(url_for("employee_dashboard"))
        c.execute(
            "UPDATE staff_accounts SET password_hash=?, password_changed_at=? WHERE id=?",
            (generate_password_hash(new_password), utc_timestamp_text(), session["user_id"]),
        )
        changed = c.execute(
            "SELECT password_changed_at FROM staff_accounts WHERE id=?",
            (session["user_id"],),
        ).fetchone()
    session["password_changed_at"] = changed["password_changed_at"]
    flash("Modpas ou chanje avèk siksè.", "success")
    return redirect(url_for("employee_dashboard"))


@app.post("/anplwaye/task/<int:task_id>")
def employee_update_task(task_id):
    if not session.get("admin") or session.get("role") != "employee" or not account_is_active():
        session.clear()
        return redirect(url_for("employee_login"))
    status = request.form.get("status", "")
    if status not in ("An atant", "An kou"):
        abort(400)
    with connect() as c:
        result = c.execute(
            "UPDATE staff_tasks SET status=? WHERE id=? AND assigned_to=? AND status<>'Terminé'",
            (status, task_id, session["user_id"]),
        )
        if result.rowcount == 0:
            abort(404)
    flash("Eta travay la mete ajou.", "success")
    return redirect(url_for("employee_dashboard"))


@app.post("/anplwaye/task/<int:task_id>/rapo")
def employee_submit_task_report(task_id):
    if not session.get("admin") or session.get("role") != "employee" or not account_is_active():
        session.clear()
        return redirect(url_for("employee_login"))
    report = request.form.get("report", "").strip()[:2000]
    evidence_file = request.files.get("evidence")
    upload_error = check_image_upload(evidence_file)
    if len(report) < 5:
        flash("Rapò a dwe gen omwen 5 karaktè.", "error")
        return redirect(url_for("employee_dashboard"))
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("employee_dashboard"))
    evidence_ref = ""
    if evidence_file and evidence_file.filename:
        try:
            evidence_ref = save_image(evidence_file, "payments")
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("employee_dashboard"))
    stored_report = report + (("\\n\\n[PRÈV-JB:" + evidence_ref + "]") if evidence_ref else "")
    with connect() as c:
        task = c.execute(
            "SELECT id, title FROM staff_tasks WHERE id=? AND assigned_to=?",
            (task_id, session["user_id"]),
        ).fetchone()
        if not task:
            abort(404)
        c.execute(
            "INSERT INTO staff_task_reports(task_id, staff_id, report) VALUES(?,?,?)",
            (task_id, session["user_id"], stored_report),
        )
        c.execute("UPDATE staff_tasks SET status='Ap tann verifikasyon' WHERE id=? AND status<>'Terminé'", (task_id,))
        c.execute("INSERT INTO staff_task_events(task_id, event_type, message) VALUES(?,?,?)",
                  (task_id, "Nouvo rapò", f"Nouvo rapò resevwa sou travay « {task['title']} ». Administrasyon an dwe verifye li."))
        supervisors = c.execute(
            "SELECT id FROM staff_accounts WHERE active=1 AND role IN ('manager','codirector') "
            "AND (role='codirector' OR department=?)",
            (session.get("department", "Jeneral"),),
        ).fetchall()
        for supervisor in supervisors:
            c.execute(
                "INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,?)",
                (supervisor["id"], f"Nouvo rapò sou travay: {task['title']}", task_id),
            )
    flash("Rapò ou a voye bay administrasyon an. Tann verifikasyon; travay la poko make fini.", "success")
    return redirect(url_for("employee_dashboard"))


@app.get("/anplwaye/rapo/<int:report_id>/prev")
def staff_task_report_evidence(report_id):
    role = session.get("role")
    if not session.get("admin") or role not in ("employee", "manager", "codirector") or not account_is_active():
        session.clear()
        abort(403)
    with connect() as c:
        report_row = c.execute("""
            SELECT r.report, r.staff_id, a.department
            FROM staff_task_reports r JOIN staff_accounts a ON a.id=r.staff_id
            WHERE r.id=?
        """, (report_id,)).fetchone()
    if not report_row:
        abort(404)
    if role == "employee" and report_row["staff_id"] != session.get("user_id"):
        abort(403)
    if role == "manager" and report_row["department"] != session.get("department"):
        abort(403)
    match = re.search(r"\[PRÈV-JB:(private-supabase:payments/[^\]]+)\]$", report_row["report"])
    if not match:
        abort(404)
    try:
        data, content_type = download_private_payment_proof(match.group(1))
    except ValueError:
        abort(404)
    response = send_file(io.BytesIO(data), mimetype=content_type, as_attachment=False,
                         download_name=f"employee-task-evidence-{report_id}", max_age=0)
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/logout")
def logout():
    # Kenbe wòl kont lan anvan netwaye sesyon an pou voye moun nan
    # dirèkteman sou bon paj koneksyon an apre dekoneksyon.
    role = session.get("role")
    session.clear()
    flash("Ou dekonekte.", "success")
    login_routes = {
        "owner": "login",
        "codirector": "codirector_login",
        "manager": "manager_login",
        "employee": "employee_login",
    }
    destination = login_routes.get(role)
    return redirect(url_for(destination) if destination else url_for("home"))


@app.get("/admin/order/<int:oid>/payment-proof")
@owner_required
def admin_payment_proof(oid):
    """Serve payment evidence only to the authenticated owner; never expose a public URL."""
    with connect() as c:
        order_row = c.execute(
            "SELECT proof_image FROM orders WHERE id=?", (oid,)
        ).fetchone()
    if not order_row or not order_row["proof_image"]:
        abort(404)
    reference = order_row["proof_image"]
    if not reference.startswith(PRIVATE_MARKER):
        # Legacy public/local references must be migrated before they can be served here.
        abort(404)
    try:
        data, content_type = download_private_payment_proof(reference)
    except ValueError:
        abort(404)
    response = send_file(
        io.BytesIO(data), mimetype=content_type, as_attachment=False,
        download_name=f"payment-proof-{oid}", max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

def _encrypted_backup_response(archive_buffer, stamp):
    """Return an authenticated encrypted archive or fail closed with HTTP 503."""
    try:
        encrypted_payload = encrypt_backup_payload(archive_buffer.getvalue())
    except BackupEncryptionError:
        abort(503, description="Sovgad chifre a pa disponib; kle sekirite a pa konfigire kòrèkteman.")
    return send_file(
        io.BytesIO(encrypted_payload),
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=f"james_business_backup_{stamp}.zip",
        max_age=0,
    )


def _prepare_uploaded_backup(path):
    """Decrypt a current backup in place; retain explicit legacy ZIP restore support."""
    payload = Path(path).read_bytes()
    if payload.startswith(ENCRYPTED_BACKUP_MAGIC):
        Path(path).write_bytes(decrypt_backup_payload(payload))
        return True
    if payload.startswith(b"PK\x03\x04"):
        # Backward compatibility for older, unencrypted backups created before encryption.
        return False
    raise BackupEncryptionError("Fichye a pa yon backup JAMES BUSINESS rekonèt.")


@app.post("/admin/restore")
@owner_required
def restore_backup():
    """Validate and restore a ZIP backup made by the owner-only backup route."""
    backup_file = request.files.get("backup_file")
    if not backup_file or not backup_file.filename:
        flash("Chwazi fichye ZIP sovgad la anvan.", "error")
        return redirect(url_for("admin") + "#sovgad")
    if not backup_file.filename.lower().endswith(".zip"):
        flash("Fichye a dwe yon ZIP backup JAMES BUSINESS.", "error")
        return redirect(url_for("admin") + "#sovgad")
    if request.form.get("confirm_restore") != "yes":
        flash("Ou dwe konfime ou konprann restorasyon an ap ranplase done aktyèl yo.", "error")
        return redirect(url_for("admin") + "#sovgad")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_UTC")
    safety_dir = ROOT / ".restore_safety"
    safety_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="restore_", dir=str(ROOT)))
    old_db = safety_dir / f"database_before_restore_{stamp}.db"
    old_uploads = safety_dir / f"uploads_before_restore_{stamp}"
    db_replaced = False

    try:
        zip_path = temp_dir / "uploaded_backup.zip"
        backup_file.save(zip_path)
        _prepare_uploaded_backup(zip_path)
        if DB_BACKEND == "postgres":
            with zipfile.ZipFile(zip_path, "r") as archive:
                infos = archive.infolist()
                if len(infos) > 3000 or sum(item.file_size for item in infos) > 600 * 1024 * 1024:
                    raise ValueError("Backup la depase limit sekirite 3,000 fichye oswa 600 MB.")
                if archive.testzip() is not None:
                    raise ValueError("ZIP la domaje. Eseye ak kopi backup orijinal la.")
                names = [item.filename for item in infos]
                if names.count("james_business_postgres.json") != 1 or "james_business.db" in names:
                    raise ValueError("Backup la pa koresponn ak bazdone PostgreSQL aplikasyon an.")
                payload = archive.read("james_business_postgres.json")
            with connect() as database:
                restored_counts = restore_postgres_backup(database, payload)
            restored_total = sum(restored_counts.values())
            flash(
                f"Restorasyon PostgreSQL fini: {restored_total} liy nan 10 tab yo. "
                "Restorasyon fichye Supabase yo fèt apa nan seksyon depo a.",
                "success",
            )
            return redirect(url_for("admin") + "#sovgad")
        staged_db = temp_dir / "james_business.db"
        staged_uploads = temp_dir / "uploads"
        staged_uploads.mkdir()

        with zipfile.ZipFile(zip_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > 3000 or sum(item.file_size for item in infos) > 600 * 1024 * 1024:
                raise ValueError("Backup la depase limit sekirite 3,000 fichye oswa 600 MB.")
            if archive.testzip() is not None:
                raise ValueError("ZIP la domaje. Eseye ak kopi backup orijinal la.")
            names = [item.filename for item in infos]
            if names.count("james_business.db") != 1:
                raise ValueError("ZIP la dwe genyen yon sèl james_business.db.")
            seen_names = set()
            supabase_count = 0
            for item in infos:
                name = item.filename.replace("\\", "/")
                parts = Path(name).parts
                if (name.startswith("/") or "\x00" in name or ".." in parts
                        or (parts and ":" in parts[0])):
                    raise ValueError("ZIP la gen yon chemen fichye ki pa an sekirite.")
                if name in seen_names:
                    raise ValueError("ZIP la gen non fichye ki repete; restorasyon an kanpe.")
                seen_names.add(name)
                unix_mode = (item.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise ValueError("ZIP la gen yon lyen fichye ki pa otorize.")
                if name.startswith("supabase/") and not item.is_dir():
                    supabase_count += 1
                    continue
                if name == "james_business.db":
                    with archive.open(item) as source, staged_db.open("wb") as target:
                        shutil.copyfileobj(source, target)
                elif name.startswith("uploads/") and not item.is_dir():
                    relative = Path(*parts[1:])
                    if not relative.parts:
                        continue
                    target_path = staged_uploads / relative
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, target_path.open("wb") as target:
                        shutil.copyfileobj(source, target)

        check = sqlite3.connect(str(staged_db))
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {row[0] for row in check.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if integrity != "ok" or not {"products", "orders", "settings"}.issubset(tables):
                raise ValueError("Bazdone ki nan ZIP la pa sanble ak bazdone JAMES BUSINESS ki valab.")
        finally:
            check.close()

        live_db = Path(DB_PATH)
        live_db.parent.mkdir(parents=True, exist_ok=True)
        if live_db.exists():
            shutil.copy2(live_db, old_db)
        if UPLOAD_DIR.exists():
            shutil.move(str(UPLOAD_DIR), str(old_uploads))
        try:
            os.replace(str(staged_db), str(live_db))
            db_replaced = True
            UPLOAD_DIR.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged_uploads), str(UPLOAD_DIR))
        except Exception:
            if db_replaced and old_db.exists():
                os.replace(str(old_db), str(live_db))
            if old_uploads.exists() and not UPLOAD_DIR.exists():
                shutil.move(str(old_uploads), str(UPLOAD_DIR))
            raise

        flash(
            f"Restorasyon bazdone ak fichye lokal yo fini. {supabase_count} fichye Supabase nan ZIP la pa t modifye; fichye Supabase ki deja sou kont ou rete jan yo te ye.",
            "success",
        )
    except (zipfile.BadZipFile, OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        if old_uploads.exists() and not UPLOAD_DIR.exists():
            shutil.move(str(old_uploads), str(UPLOAD_DIR))
        if old_db.exists() and not Path(DB_PATH).exists():
            os.replace(str(old_db), str(Path(DB_PATH)))
        flash(f"Restorasyon an pa fèt: {error}", "error")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    return redirect(url_for("admin") + "#sovgad")


@app.post("/admin/restore-supabase-storage")
@owner_required
def restore_supabase_storage():
    """Restore only Supabase Storage objects from a private backup ZIP."""
    backup_file = request.files.get("storage_backup_file")
    if not backup_file or not backup_file.filename:
        flash("Chwazi fichye ZIP sovgad la anvan.", "error")
        return redirect(url_for("admin") + "#sovgad")
    if not backup_file.filename.lower().endswith(".zip"):
        flash("Fichye a dwe yon ZIP backup JAMES BUSINESS.", "error")
        return redirect(url_for("admin") + "#sovgad")
    if request.form.get("confirm_storage_restore") != "yes":
        flash("Konfime restorasyon foto ak videyo Supabase yo anvan.", "error")
        return redirect(url_for("admin") + "#sovgad")

    temp_dir = Path(tempfile.mkdtemp(prefix="storage_restore_", dir=str(ROOT)))
    try:
        zip_path = temp_dir / "storage_backup.zip"
        backup_file.save(zip_path)
        _prepare_uploaded_backup(zip_path)
        with zipfile.ZipFile(zip_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > 3000 or sum(item.file_size for item in infos) > 600 * 1024 * 1024:
                raise ValueError("Backup la depase limit sekirite 3,000 fichye oswa 600 MB.")
            if archive.testzip() is not None:
                raise ValueError("ZIP la domaje. Eseye ak kopi backup orijinal la.")
            count = restore_supabase_storage_from_zip(archive)
            private_count = restore_supabase_storage_from_zip(
                archive, archive_prefix="supabase-private", bucket_env="SUPABASE_PRIVATE_BUCKET"
            )
        flash(
            f"{count} fichye piblik ak {private_count} fichye prive retabli. Fichye ki te deja egziste yo pa t ranplase.",
            "success",
        )
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError) as error:
        flash(f"Restorasyon Supabase la pa fèt: {error}", "error")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return redirect(url_for("admin") + "#sovgad")


def _build_backup_archive(stamp):
    """Build a database-consistent archive for the active backend."""
    archive_buffer = io.BytesIO()
    with tempfile.TemporaryDirectory() as temp_dir:
        if DB_BACKEND == "postgres":
            with connect() as source:
                database_payload = export_postgres_backup(source)
            database_name = "james_business_postgres.json"
        else:
            snapshot_path = Path(temp_dir) / "james_business_snapshot.db"
            source = sqlite3.connect(DB_PATH)
            snapshot = sqlite3.connect(str(snapshot_path))
            try:
                source.backup(snapshot)
            finally:
                snapshot.close()
                source.close()
            database_payload = None
            database_name = "james_business.db"

        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            if DB_BACKEND == "postgres":
                archive.writestr(database_name, database_payload)
            else:
                archive.write(snapshot_path, database_name)
            if UPLOAD_DIR.exists():
                for file_path in UPLOAD_DIR.rglob("*"):
                    if file_path.is_file():
                        archive.write(
                            file_path,
                            str(Path("uploads") / file_path.relative_to(UPLOAD_DIR))
                        )
            supabase_count = add_supabase_storage_to_zip(archive)
            private_supabase_count = add_supabase_private_storage_to_zip(archive)
            backend_label = "PostgreSQL" if DB_BACKEND == "postgres" else "SQLite"
            archive.writestr(
                "BACKUP_README.txt",
                "JAMES BUSINESS backup\n"
                f"Created: {stamp}\n"
                f"Contains the {backend_label} database, local uploads, and Supabase Storage files.\n"
                f"Public product-media files included: {supabase_count}\n"
                f"Private payment-proof files included: {private_supabase_count}\n"
                "Keep this ZIP private because it contains customer and business data.\n"
            )
    return archive_buffer


@app.get("/admin/backup")
@owner_required
def download_backup():
    """Create an encrypted backup for the configured database backend."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_UTC")
    return _encrypted_backup_response(_build_backup_archive(stamp), stamp)


@app.get("/api/automatic-backup")
def automatic_backup():
    """Private endpoint for Google Apps Script daily Drive backups."""
    expected = os.environ.get("BACKUP_API_TOKEN", "")
    supplied = request.headers.get("Authorization", "")
    if not expected or len(expected) < 32:
        abort(503)
    if not hmac.compare_digest(supplied, f"Bearer {expected}"):
        abort(401)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_UTC")
    return _encrypted_backup_response(_build_backup_archive(stamp), stamp)


@app.post("/admin/restore-storage")
@owner_required
def restore_storage_backup():
    """Restore one selected Supabase bucket from a private encrypted ZIP backup."""
    backup_file = request.files.get("storage_backup_file")
    storage_kind = request.form.get("storage_kind", "")
    storage_targets = {
        "photos": ("supabase", "SUPABASE_BUCKET", "foto ak videyo piblik"),
        "payment_proofs": ("supabase-private", "SUPABASE_PRIVATE_BUCKET", "prèv peman prive"),
    }
    if storage_kind not in storage_targets:
        abort(400)
    if not backup_file or not backup_file.filename or not backup_file.filename.lower().endswith(".zip"):
        flash("Chwazi yon fichye ZIP backup JAMES BUSINESS.", "error")
        return redirect(url_for("admin") + "#sovgad")
    if request.form.get("confirm_storage_restore") != "yes":
        flash("Ou dwe konfime restorasyon fichye Supabase yo.", "error")
        return redirect(url_for("admin") + "#sovgad")

    archive_prefix, bucket_env, label = storage_targets[storage_kind]
    temp_dir = Path(tempfile.mkdtemp(prefix="storage_restore_", dir=str(ROOT)))
    try:
        zip_path = temp_dir / "uploaded_backup.zip"
        backup_file.save(zip_path)
        _prepare_uploaded_backup(zip_path)
        with zipfile.ZipFile(zip_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > 3000 or sum(item.file_size for item in infos) > 600 * 1024 * 1024:
                raise ValueError("Backup la depase limit sekirite 3,000 fichye oswa 600 MB.")
            if archive.testzip() is not None:
                raise ValueError("ZIP la domaje. Eseye ak kopi backup orijinal la.")
            if not any(
                item.filename.startswith(archive_prefix + "/") and not item.is_dir()
                for item in infos
            ):
                raise ValueError("Backup sa a pa gen fichye pou seksyon Supabase ou chwazi a.")
            restored = restore_supabase_storage_from_zip(
                archive, archive_prefix=archive_prefix, bucket_env=bucket_env
            )
        if restored < 1:
            raise ValueError("Pa gen fichye Supabase ki te retabli.")
        flash(
            f"Restorasyon {label} fini: {restored} fichye ajoute. "
            "Okenn fichye ki te deja egziste pa te ranplase.",
            "success",
        )
    except (ValueError, BackupEncryptionError, zipfile.BadZipFile, OSError, RuntimeError) as error:
        flash(f"Restorasyon Supabase pa fini: {error}", "error")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return redirect(url_for("admin") + "#sovgad")


@app.get("/admin")
@admin_required
def admin():
    with connect() as c:
        products = c.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
        pending_products = c.execute("SELECT * FROM products WHERE approval_status='pending' ORDER BY id DESC").fetchall()
        all_product_media = c.execute("SELECT * FROM product_media ORDER BY sort_order,id").fetchall()
        product_media_by_id = {}
        for media_item in all_product_media:
            product_media_by_id.setdefault(media_item["product_id"], []).append(media_item)
        orders = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 100").fetchall()
        new_orders_count = c.execute(
            "SELECT COUNT(*) FROM orders WHERE status IN ('Resevwa','An atant')"
        ).fetchone()[0]
        members = c.execute("SELECT * FROM team_members ORDER BY id DESC").fetchall()
        special_items = c.execute("SELECT * FROM special_gallery ORDER BY category, is_featured DESC, sort_order,id DESC").fetchall()
        staff = c.execute(
            "SELECT id, username, full_name, role, department, active, created_at, password_changed_at, whatsapp, contact_available "
            "FROM staff_accounts ORDER BY id DESC"
        ).fetchall() if session.get("role") == "owner" else []
        active_staff = c.execute(
            "SELECT id, full_name, role, department FROM staff_accounts "
            "WHERE active=1 ORDER BY full_name"
        ).fetchall()
        tasks = c.execute("""
            SELECT staff_tasks.*, staff_accounts.full_name AS assignee
            FROM staff_tasks JOIN staff_accounts ON staff_accounts.id=staff_tasks.assigned_to
            ORDER BY staff_tasks.id DESC LIMIT 100
        """).fetchall()
        task_reports = c.execute("""
            SELECT staff_task_reports.*, staff_tasks.title AS task_title,
                   staff_accounts.full_name AS staff_name, staff_tasks.status AS task_status
            FROM staff_task_reports
            JOIN staff_tasks ON staff_tasks.id=staff_task_reports.task_id
            JOIN staff_accounts ON staff_accounts.id=staff_task_reports.staff_id
            ORDER BY staff_task_reports.id DESC LIMIT 150
        """).fetchall()
        task_events = c.execute("""
            SELECT staff_task_events.*, staff_tasks.title AS task_title
            FROM staff_task_events JOIN staff_tasks ON staff_tasks.id=staff_task_events.task_id
            ORDER BY staff_task_events.id DESC LIMIT 50
        """).fetchall()
    return render_template("admin.html", products=products, orders=orders,
                           members=members, staff=staff, active_staff=active_staff,
                           tasks=tasks, task_reports=task_reports, task_events=task_events, new_orders_count=new_orders_count,
                           product_media_by_id=product_media_by_id,
                           special_items=special_items, pending_products=pending_products)


@app.post("/admin/tasks")
@admin_required
def create_staff_task():
    title = request.form.get("title", "").strip()[:160]
    description = request.form.get("description", "").strip()[:1000]
    due_date = ""
    try:
        amount = int(request.form.get("deadline_amount", "0"))
    except (TypeError, ValueError):
        amount = 0
    unit = request.form.get("deadline_unit", "days")
    if amount < 0 or amount > 10000 or unit not in ("hours", "days", "weeks", "months"):
        flash("Verifye kantite ak inite delè a.", "error")
        return redirect(url_for("admin") + "#travay-ekip")
    if amount:
        now_local = datetime.now(ZoneInfo("America/Port-au-Prince"))
        if unit == "hours": deadline = now_local + timedelta(hours=amount)
        elif unit == "days": deadline = now_local + timedelta(days=amount)
        elif unit == "weeks": deadline = now_local + timedelta(weeks=amount)
        else:
            month_index = now_local.month - 1 + amount
            year, month = now_local.year + month_index // 12, month_index % 12 + 1
            import calendar
            deadline = now_local.replace(year=year, month=month, day=min(now_local.day, calendar.monthrange(year, month)[1]))
        due_date = deadline.isoformat(timespec="minutes")
    try:
        assigned_to = int(request.form.get("assigned_to", "0"))
    except ValueError:
        assigned_to = 0
    if not title:
        flash("Tit travay la obligatwa.", "error")
        return redirect(url_for("admin") + "#travay-ekip")
    with connect() as c:
        person = c.execute(
            "SELECT id, full_name FROM staff_accounts WHERE id=? AND active=1 AND role IN ('employee','codirector')",
            (assigned_to,),
        ).fetchone()
        if not person:
            flash("Chwazi yon anplwaye ki gen kont aktif.", "error")
            return redirect(url_for("admin") + "#travay-ekip")
        task_result = c.execute(
            "INSERT INTO staff_tasks(title, description, assigned_to, due_date) VALUES(?,?,?,?) RETURNING id",
            (title, description, assigned_to, due_date),
        )
        task_id = task_result.fetchone()[0]
        c.execute(
            "INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,?)",
            (assigned_to, f"Nouvo travay: {title}. Delè: {due_date or 'Pa fikse'}.", task_id),
        )
        c.execute(
            "INSERT INTO staff_task_events(task_id, event_type, message) VALUES(?,?,?)",
            (task_id, "Bay travay", f"Nouvo travay bay {person['full_name']}: {title}. Dat limit: {due_date or 'Pa fikse'}."),
        )
    flash(f"Travay « {title} » bay {person['full_name']}. Dat limit: {due_date or 'Pa fikse'}.", "success")
    return redirect(url_for("admin") + "#travay-ekip")


@app.post("/admin/tasks/<int:task_id>/review/<int:report_id>")
@owner_required
def owner_review_task_report(task_id, report_id):
    action = request.form.get("action", "")
    note = request.form.get("note", "").strip()[:1000]
    if action not in ("accept", "refuse", "reprimand", "extend"):
        abort(400)
    if action in ("refuse", "reprimand") and len(note) < 3:
        flash("Bay yon rezon anvan ou refize oswa bay reprimand.", "error")
        return redirect(url_for("admin") + "#rapo-travay")
    with connect() as c:
        report_row = c.execute("""
            SELECT r.id, r.staff_id, a.full_name, t.title, t.due_date
            FROM staff_task_reports r
            JOIN staff_accounts a ON a.id=r.staff_id
            JOIN staff_tasks t ON t.id=r.task_id
            WHERE r.id=? AND r.task_id=?
        """, (report_id, task_id)).fetchone()
        if not report_row:
            abort(404)
        if action == "accept":
            c.execute("UPDATE staff_task_reports SET review_status='Aksepte', review_note=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (note, report_id))
            c.execute("UPDATE staff_tasks SET status='Terminé' WHERE id=?", (task_id,))
            message, event_type = f"Rapò ou sou « {report_row['title']} » aksepte. Travay la make Terminé.", "Aksepte"
        elif action == "refuse":
            c.execute("UPDATE staff_task_reports SET review_status='Refize', review_note=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (note, report_id))
            c.execute("UPDATE staff_tasks SET status='An kou' WHERE id=? AND status<>'Terminé'", (task_id,))
            message, event_type = f"Rapò ou sou « {report_row['title']} » refize. Rezon: {note}", "Refize"
        elif action == "reprimand":
            c.execute("UPDATE staff_task_reports SET review_status='Reprimande', review_note=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (note, report_id))
            c.execute("UPDATE staff_tasks SET status='An kou' WHERE id=? AND status<>'Terminé'", (task_id,))
            message, event_type = f"Avètisman ofisyèl pou travay « {report_row['title']} »: {note}", "Reprimande"
        else:
            try:
                amount = int(request.form.get("extension_amount", "0"))
            except (TypeError, ValueError):
                amount = 0
            unit = request.form.get("extension_unit", "days")
            if amount < 1 or amount > 10000 or unit not in ("hours", "days", "weeks", "months"):
                flash("Antre yon kantite delè valab.", "error")
                return redirect(url_for("admin") + "#rapo-travay")
            zone = ZoneInfo("America/Port-au-Prince")
            base = datetime.now(zone)
            if report_row["due_date"]:
                try:
                    base = datetime.fromisoformat(report_row["due_date"])
                    if base.tzinfo is None:
                        base = base.replace(tzinfo=zone)
                except ValueError:
                    pass
            if unit == "hours": extended = base + timedelta(hours=amount)
            elif unit == "days": extended = base + timedelta(days=amount)
            elif unit == "weeks": extended = base + timedelta(weeks=amount)
            else:
                month_index = base.month - 1 + amount
                year, month = base.year + month_index // 12, month_index % 12 + 1
                import calendar
                extended = base.replace(year=year, month=month, day=min(base.day, calendar.monthrange(year, month)[1]))
            new_due = extended.isoformat(timespec="minutes")
            c.execute("UPDATE staff_tasks SET due_date=?, status='An kou' WHERE id=?", (new_due, task_id))
            c.execute("UPDATE staff_task_reports SET review_status='Delè ogmante', review_note=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (f"Nouvo dat limit: {new_due}", report_id))
            message, event_type = f"Nouvo delè pou « {report_row['title']} »: {new_due} (lè Ayiti).", "Ogmante delè"
        c.execute("INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,?)", (report_row["staff_id"], message, task_id))
        c.execute("INSERT INTO staff_task_events(task_id, event_type, message) VALUES(?,?,?)", (task_id, event_type, f"{event_type} — {report_row['full_name']}: {note or message}"))
    flash("Desizyon an anrejistre; anplwaye a resevwa notifikasyon.", "success")
    return redirect(url_for("admin") + "#rapo-travay")


@app.post("/admin/tasks/<int:task_id>/delete")
@admin_required
def admin_delete_task(task_id):
    with connect() as c:
        task = c.execute("SELECT id FROM staff_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            abort(404)
        # Remove dependent records first to respect foreign-key constraints.
        c.execute("DELETE FROM staff_task_reports WHERE task_id=?", (task_id,))
        c.execute("DELETE FROM staff_task_events WHERE task_id=?", (task_id,))
        c.execute("DELETE FROM staff_notifications WHERE task_id=?", (task_id,))
        c.execute("DELETE FROM staff_tasks WHERE id=?", (task_id,))
    flash("Travay la ak rapò ki te asosye avè l efase.", "success")
    return redirect(url_for("admin") + "#travay-ekip")


@app.post("/admin/staff")
@owner_required
def add_staff_account():
    username = request.form.get("username", "").strip().lower()[:60]
    full_name = request.form.get("full_name", "").strip()[:120]
    role = request.form.get("role", "employee")
    department = request.form.get("department", "Jeneral").strip()[:80]
    whatsapp = request.form.get("whatsapp", "").strip()[:30]
    contact_available = 1 if request.form.get("contact_available") == "on" else 0
    password = request.form.get("password", "")
    if not valid_staff_username(username):
        flash("Antre yon non itilizatè senp oswa yon adrès imel ki valab.", "error")
        section = "#ko-direktris" if role == "codirector" else "#kont-anplwaye"
        return redirect(url_for("admin") + section)
    if len(password) < 10:
        flash("Modpas la dwe gen omwen 10 karaktè.", "error")
        section = "#ko-direktris" if role == "codirector" else "#kont-anplwaye"
        return redirect(url_for("admin") + section)
    if not full_name or role not in ("codirector", "manager", "employee"):
        abort(400)
    with connect() as c:
        if role == "codirector":
            exists = c.execute(
                "SELECT id FROM staff_accounts WHERE role='codirector' AND active=1"
            ).fetchone()
            if exists:
                flash("Gen yon ko-direktris/ko-direktè aktif deja. Revoke ansyen kont lan anvan.", "error")
                return redirect(url_for("admin") + "#ko-direktris")
        try:
            c.execute("""
                INSERT INTO staff_accounts
                (username, full_name, role, department, password_hash, password_changed_at, whatsapp, contact_available)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?)
            """, (username, full_name, role, department, generate_password_hash(password), whatsapp, contact_available))
        except integrity_error_types(sqlite3.IntegrityError):
            flash("Non itilizatè sa a deja egziste. Chwazi yon lòt.", "error")
            section = "#ko-direktris" if role == "codirector" else "#kont-anplwaye"
            return redirect(url_for("admin") + section)
    flash("Kont la kreye. Bay moun nan non itilizatè ak modpas li an sekirite.", "success")
    section = "#ko-direktris" if role == "codirector" else "#kont-anplwaye"
    return redirect(url_for("admin") + section)


@app.post("/admin/staff/<int:staff_id>/edit")
@owner_required
def edit_staff_account(staff_id):
    username = request.form.get("username", "").strip().lower()[:60]
    full_name = request.form.get("full_name", "").strip()[:120]
    department = request.form.get("department", "").strip()[:80] or "Jeneral"
    whatsapp = request.form.get("whatsapp", "").strip()[:30]
    contact_available = 1 if request.form.get("contact_available") == "on" else 0
    if not valid_staff_username(username) or not full_name:
        flash("Verifye non konplè a ak non itilizatè/imèl la.", "error")
        with connect() as c:
            person = c.execute("SELECT role FROM staff_accounts WHERE id=?", (staff_id,)).fetchone()
        if not person:
            abort(404)
        section = "#ko-direktris" if person["role"] == "codirector" else "#kont-anplwaye"
        return redirect(url_for("admin") + section)
    with connect() as c:
        person = c.execute("SELECT role FROM staff_accounts WHERE id=?", (staff_id,)).fetchone()
        if not person:
            abort(404)
        try:
            c.execute(
                "UPDATE staff_accounts SET username=?, full_name=?, department=?, whatsapp=?, contact_available=? WHERE id=?",
                (username, full_name, department, whatsapp, contact_available, staff_id),
            )
        except integrity_error_types(sqlite3.IntegrityError):
            flash("Non itilizatè/imèl sa a deja itilize. Chwazi yon lòt.", "error")
            section = "#ko-direktris" if person["role"] == "codirector" else "#kont-anplwaye"
            return redirect(url_for("admin") + section)
    flash("Enfòmasyon kont lan modifye avèk siksè.", "success")
    section = "#ko-direktris" if person["role"] == "codirector" else "#kont-anplwaye"
    return redirect(url_for("admin") + section)


@app.post("/admin/staff/<int:staff_id>/password")
@owner_required
def reset_staff_password(staff_id):
    password = request.form.get("password", "")
    if len(password) < 10:
        flash("Nouvo modpas la dwe gen omwen 10 karaktè.", "error")
        with connect() as c:
            person = c.execute("SELECT role FROM staff_accounts WHERE id=?", (staff_id,)).fetchone()
        section = "#ko-direktris" if person and person["role"] == "codirector" else "#kont-anplwaye"
        return redirect(url_for("admin") + section)
    with connect() as c:
        person = c.execute("SELECT role FROM staff_accounts WHERE id=?", (staff_id,)).fetchone()
        result = c.execute(
            "UPDATE staff_accounts SET password_hash=?, password_changed_at=? WHERE id=?",
            (generate_password_hash(password), utc_timestamp_text(), staff_id),
        )
        if result.rowcount == 0:
            abort(404)
    flash("Nouvo modpas la anrejistre. Ansyen sesyon kont sa a ap sispann mache.", "success")
    section = "#ko-direktris" if person["role"] == "codirector" else "#kont-anplwaye"
    return redirect(url_for("admin") + section)


@app.post("/admin/staff/<int:staff_id>/revoke")
@owner_required
def revoke_staff_account(staff_id):
    with connect() as c:
        result = c.execute(
            "UPDATE staff_accounts SET active=0 WHERE id=?", (staff_id,)
        )
        if result.rowcount == 0:
            abort(404)
    flash("Aksè kont sa a revoke. Moun nan pap kapab konekte ankò.", "success")
    return redirect(url_for("admin") + "#kont-anplwaye")


@app.post("/admin/staff/<int:staff_id>/restore")
@owner_required
def restore_staff_account(staff_id):
    with connect() as c:
        row = c.execute("SELECT role FROM staff_accounts WHERE id=?", (staff_id,)).fetchone()
        if not row:
            abort(404)
        if row["role"] == "codirector":
            other = c.execute(
                "SELECT id FROM staff_accounts WHERE role='codirector' AND active=1 AND id<>?",
                (staff_id,),
            ).fetchone()
            if other:
                flash("Gen yon lòt ko-direktè aktif deja.", "error")
                return redirect(url_for("admin") + "#kont-anplwaye")
        c.execute("UPDATE staff_accounts SET active=1 WHERE id=?", (staff_id,))
    flash("Kont la aktive ankò.", "success")
    return redirect(url_for("admin") + "#kont-anplwaye")


@app.post("/admin/order/<int:oid>/offer")
@admin_required
def update_order_offer(oid):
    try:
        final_price = max(0, int(request.form.get("final_price", "0")))
    except ValueError:
        flash("Pri final la pa valab.", "error")
        return redirect(url_for("admin") + "#koman")
    status = request.form.get("status", "An atant")
    if status not in ("An atant", "Valide", "Refize", "An preparasyon", "An livrezon", "Livre", "Anile"):
        abort(400)
    with connect() as c:
        order_row = c.execute("SELECT id FROM orders WHERE id=?", (oid,)).fetchone()
        if not order_row:
            abort(404)
        delivered_by = session.get("full_name") or ("Direktè prensipal" if session.get("role") == "owner" else "Administrasyon")
        delivered_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
        c.execute("""
            UPDATE orders
            SET final_price=?, total=?, status=?,
                delivered_by=CASE WHEN ?='Livre' THEN ? ELSE delivered_by END,
                delivered_at=CASE WHEN ?='Livre' THEN COALESCE(NULLIF(delivered_at,''), ?) ELSE delivered_at END
            WHERE id=?
        """, (final_price, final_price, status, status, delivered_by, status, delivered_at, oid))
        order_row = c.execute("SELECT customer, phone, items, payment_status, receipt_token FROM orders WHERE id=?", (oid,)).fetchone()
        if status == "Livre" and order_row["payment_status"] == "Verifye" and final_price and not order_row["receipt_token"]:
            c.execute(
                "UPDATE orders SET receipt_token=? WHERE id=?",
                (secrets.token_urlsafe(32), oid),
            )
    flash(f"Pri final ak eta kòmann #{oid} mete ajou.", "success")
    return redirect(url_for("admin") + "#koman")


@app.post("/admin/team")
@admin_required
def add_team_member():
    name = request.form.get("name", "").strip()[:120]
    role = request.form.get("role", "").strip()[:120]
    bio = request.form.get("bio", "").strip()[:1000]
    image_file = request.files.get("image")
    upload_error = check_image_upload(image_file)
    if not name or not role:
        flash("Non ak fonksyon manm ekip la obligatwa.", "error")
        return redirect(url_for("admin") + "#ekip")
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("admin") + "#ekip")
    try:
        image = save_image(image_file, "team")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("admin") + "#ekip")
    with connect() as c:
        c.execute("INSERT INTO team_members(name, role, bio, image) VALUES(?,?,?,?)", (name, role, bio, image))
    flash("Manm ekip la ajoute.", "success")
    return redirect(url_for("admin") + "#ekip")

@app.post("/admin/team/<int:member_id>/edit")
@admin_required
def edit_team_member(member_id):
    name = request.form.get("name", "").strip()[:120]
    role = request.form.get("role", "").strip()[:120]
    bio = request.form.get("bio", "").strip()[:1000]
    if not name or not role:
        flash("Non ak fonksyon manm ekip la obligatwa.", "error")
        return redirect(url_for("admin") + "#ekip")
    with connect() as c:
        row = c.execute("SELECT image FROM team_members WHERE id=?", (member_id,)).fetchone()
        if not row: abort(404)
        image_file = request.files.get("image")
        upload_error = check_image_upload(image_file)
        if upload_error:
            flash(upload_error, "error")
            return redirect(url_for("admin") + "#ekip")
        try:
            image = save_image(image_file, "team") or row["image"]
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("admin") + "#ekip")
        c.execute("UPDATE team_members SET name=?, role=?, bio=?, image=? WHERE id=?", (name, role, bio, image, member_id))
    flash("Enfòmasyon manm ekip la modifye.", "success")
    return redirect(url_for("admin") + "#ekip")

@app.post("/admin/team/<int:member_id>/delete")
@admin_required
def delete_team_member(member_id):
    with connect() as c:
        row = c.execute("SELECT image FROM team_members WHERE id=?", (member_id,)).fetchone()
        if not row: abort(404)
        c.execute("DELETE FROM team_members WHERE id=?", (member_id,))
    if row["image"]:
        try: (UPLOAD_DIR / row["image"]).unlink(missing_ok=True)
        except OSError: pass
    flash("Manm ekip la efase.", "success")
    return redirect(url_for("admin") + "#ekip")


@app.post("/admin/special-gallery")
@admin_required
def add_special_gallery_item():
    category = request.form.get("category", "")
    allowed_categories = {"admin", "wife", "tribute", "birthday", "memories", "team", "achievements"}
    title = request.form.get("title", "").strip()[:140]
    description = request.form.get("description", "").strip()[:1200]
    event_date = request.form.get("event_date", "").strip()[:10]
    image_file = request.files.get("image")
    if category not in allowed_categories or not title or not image_file or not image_file.filename:
        flash("Chwazi seksyon an, mete yon tit ak yon foto.", "error")
        return redirect(url_for("admin") + "#galri-espesyal")
    error = check_image_upload(image_file)
    if error:
        flash(error, "error")
        return redirect(url_for("admin") + "#galri-espesyal")
    try:
        image = save_image(image_file, "special-gallery")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("admin") + "#galri-espesyal")
    with connect() as c:
        featured = 1 if request.form.get("is_featured") == "on" else 0
        if featured:
            c.execute("UPDATE special_gallery SET is_featured=0 WHERE category=?", (category,))
        c.execute("INSERT INTO special_gallery(category,title,description,event_date,image,is_featured) VALUES(?,?,?,?,?,?)",
                  (category, title, description, event_date, image, featured))
    flash("Foto espesyal la pibliye.", "success")
    return redirect(url_for("admin") + "#galri-espesyal")


@app.post("/admin/special-gallery/<int:item_id>/edit")
@admin_required
def edit_special_gallery_item(item_id):
    category = request.form.get("category", "")
    allowed_categories = {"admin", "wife", "tribute", "birthday", "memories", "team", "achievements"}
    title = request.form.get("title", "").strip()[:140]
    description = request.form.get("description", "").strip()[:1200]
    event_date = request.form.get("event_date", "").strip()[:10]
    image_file = request.files.get("image")
    if category not in allowed_categories or not title:
        flash("Chwazi yon seksyon epi antre yon tit ki valab.", "error")
        return redirect(url_for("admin") + "#galri-espesyal")
    error = check_image_upload(image_file)
    if error:
        flash(error, "error")
        return redirect(url_for("admin") + "#galri-espesyal")
    with connect() as c:
        row = c.execute("SELECT image, category FROM special_gallery WHERE id=?", (item_id,)).fetchone()
        if not row:
            abort(404)
        try:
            image = save_image(image_file, "special-gallery") or row["image"]
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("admin") + "#galri-espesyal")
        featured = 1 if request.form.get("is_featured") == "on" else 0
        if featured:
            c.execute("UPDATE special_gallery SET is_featured=0 WHERE category=? AND id<>?", (category, item_id))
        c.execute("UPDATE special_gallery SET category=?,title=?,description=?,event_date=?,image=?,is_featured=? WHERE id=?",
                  (category, title, description, event_date, image, featured, item_id))
    if image != row["image"]:
        remove_local_upload(row["image"])
    flash("Souvenir la modifye.", "success")
    return redirect(url_for("admin") + "#galri-espesyal")


@app.post("/admin/special-gallery/<int:item_id>/visibility")
@admin_required
def toggle_special_gallery_visibility(item_id):
    with connect() as c:
        item = c.execute(
            "SELECT category, visible, title FROM special_gallery WHERE id=?",
            (item_id,),
        ).fetchone()
        if not item:
            abort(404)
        new_visible = 0 if item["visible"] else 1
        c.execute(
            "UPDATE special_gallery SET visible=? WHERE id=?",
            (new_visible, item_id),
        )
        if item["category"] == "codirector" and new_visible == 1:
            codirector = c.execute(
                "SELECT id FROM staff_accounts WHERE role='codirector' AND active=1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if codirector:
                c.execute(
                    "INSERT INTO staff_notifications(staff_id, message, task_id) VALUES(?,?,0)",
                    (
                        codirector["id"],
                        f"Bon nouvèl! Foto ou a «{item['title']}» apwouve epi pibliye pa administrasyon an.",
                    ),
                )
    return redirect(url_for("admin") + "#galri-espesyal")


@app.post("/admin/special-gallery/<int:item_id>/delete")
@admin_required
def delete_special_gallery_item(item_id):
    with connect() as c:
        row = c.execute("SELECT image FROM special_gallery WHERE id=?", (item_id,)).fetchone()
        if not row:
            abort(404)
        c.execute("DELETE FROM special_gallery WHERE id=?", (item_id,))
    remove_local_upload(row["image"])
    flash("Foto espesyal la efase.", "success")
    return redirect(url_for("admin") + "#galri-espesyal")


@app.post("/admin/product")
@admin_required
def save_product():
    name = request.form.get("name", "").strip()[:120]
    if not name:
        flash("Non pwodwi a obligatwa.", "error")
        return redirect(url_for("admin"))
    try:
        price = max(0, float(request.form.get("price", "0")))
    except ValueError:
        price = 0
    price_currency = request.form.get("price_currency", "GDS").upper()
    if price_currency not in ("GDS", "USD"):
        price_currency = "GDS"
    try:
        stock = max(0, int(request.form.get("stock", "0")))
    except ValueError:
        stock = 0
    image_file = request.files.get("image")
    upload_error = check_image_upload(image_file)
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("admin"))
    try:
        image = save_image(image_file, "products")
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("admin"))
    with connect() as c:
        result = c.execute("""
            INSERT INTO products
            (name, category, description, price, stock, image, visible, price_visible, price_currency)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            RETURNING id
        """, (
            name, request.form.get("category", "")[:80],
            request.form.get("description", "")[:1000],
            price, stock, image,
            1 if request.form.get("price_visible") == "on" else 0,
            price_currency,
        ))
        try:
            save_product_media(c, result.fetchone()[0])
        except ValueError as error:
            c.rollback()
            flash(str(error), "error")
            return redirect(url_for("admin") + "#ajoute")
    flash("Pwodwi ajoute. Ou ka verifye li nan lis pwodwi yo.", "success")
    return redirect(url_for("admin") + "#pwodwi")


@app.post("/admin/product/<int:pid>/approve")
@admin_required
def approve_codirector_product(pid):
    with connect() as c:
        result = c.execute("UPDATE products SET approval_status='approved', visible=1 WHERE id=? AND approval_status='pending'", (pid,))
        if not result.rowcount:
            abort(404)
    flash("Pwodwi a apwouve epi li pibliye sou sit la.", "success")
    return redirect(url_for("admin") + "#apwobasyon")


@app.post("/admin/product/<int:pid>/reject")
@admin_required
def reject_codirector_product(pid):
    with connect() as c:
        result = c.execute("UPDATE products SET approval_status='rejected', visible=0 WHERE id=? AND approval_status='pending'", (pid,))
        if not result.rowcount:
            abort(404)
    flash("Pwodwi a pa apwouve. Li pap parèt sou sit la.", "success")
    return redirect(url_for("admin") + "#apwobasyon")


@app.post("/admin/product/<int:pid>/edit")
@admin_required
def edit_product(pid):
    name = request.form.get("name", "").strip()[:120]
    if not name:
        flash("Non pwodwi a obligatwa.", "error")
        return redirect(url_for("admin"))
    try:
        price = max(0, float(request.form.get("price", "0")))
    except ValueError:
        price = 0
    price_currency = request.form.get("price_currency", "GDS").upper()
    if price_currency not in ("GDS", "USD"):
        price_currency = "GDS"
    try:
        stock = max(0, int(request.form.get("stock", "0")))
    except ValueError:
        stock = 0

    with connect() as c:
        row = c.execute("SELECT image FROM products WHERE id=?", (pid,)).fetchone()
        if not row:
            abort(404)
        image_file = request.files.get("image")
        upload_error = check_image_upload(image_file)
        if upload_error:
            flash(upload_error, "error")
            return redirect(url_for("admin"))
        try:
            image = save_image(image_file, "products") or row["image"]
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("admin"))
        c.execute("""
            UPDATE products
            SET name=?, category=?, description=?, price=?, stock=?, image=?, price_visible=?, price_currency=?
            WHERE id=?
        """, (
            name, request.form.get("category", "")[:80],
            request.form.get("description", "")[:1000],
            price, stock, image,
            1 if request.form.get("price_visible") == "on" else 0,
            price_currency, pid,
        ))
        try:
            save_product_media(c, pid)
        except ValueError as error:
            c.rollback()
            flash(str(error), "error")
            return redirect(url_for("admin") + "#pwodwi")
    flash("Pwodwi a modifye.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/product/<int:pid>/price-visibility")
@admin_required
def price_visibility(pid):
    with connect() as c:
        c.execute("""
            UPDATE products
            SET price_visible=CASE price_visible WHEN 1 THEN 0 ELSE 1 END
            WHERE id=?
        """, (pid,))
    return redirect(url_for("admin"))


@app.post("/admin/product/<int:pid>/visibility")
@admin_required
def visibility(pid):
    with connect() as c:
        c.execute("""
            UPDATE products
            SET visible=CASE visible WHEN 1 THEN 0 ELSE 1 END
            WHERE id=?
        """, (pid,))
    return redirect(url_for("admin"))


@app.post("/admin/product-media/<int:media_id>/delete")
@admin_required
def delete_product_media(media_id):
    with connect() as c:
        row = c.execute("SELECT media_url FROM product_media WHERE id=?", (media_id,)).fetchone()
        if not row:
            abort(404)
        c.execute("DELETE FROM product_media WHERE id=?", (media_id,))
    remove_local_upload(row["media_url"])
    flash("Foto oswa videyo a efase.", "success")
    return redirect(url_for("admin") + "#pwodwi")


@app.post("/admin/product/<int:pid>/delete")
@admin_required
def delete_product(pid):
    with connect() as c:
        row = c.execute("SELECT image FROM products WHERE id=?", (pid,)).fetchone()
        media_rows = c.execute("SELECT media_url FROM product_media WHERE product_id=?", (pid,)).fetchall()
        c.execute("DELETE FROM product_media WHERE product_id=?", (pid,))
        c.execute("DELETE FROM products WHERE id=?", (pid,))
    if row and row["image"]:
        remove_local_upload(row["image"])
    for media_row in media_rows:
        remove_local_upload(media_row["media_url"])
    flash("Pwodwi efase.", "success")
    return redirect(url_for("admin"))


@app.get("/resi/<token>")
def customer_receipt(token):
    with connect() as c:
        order = c.execute(
            "SELECT * FROM orders WHERE receipt_token=?",
            (token,),
        ).fetchone()
    if not order:
        abort(404)
    if order["status"] != "Livre" or order["payment_status"] != "Verifye" or not order["final_price"]:
        response = app.make_response(render_template("receipt_pending.html", order=order))
    else:
        response = app.make_response(render_template("receipt.html", order=order, biz=settings()))
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.post("/admin/order/<int:oid>/delete")
@owner_required
def delete_order(oid):
    """Allow only the owner to permanently delete an order that was not delivered."""
    with connect() as c:
        order = c.execute(
            "SELECT status FROM orders WHERE id=?",
            (oid,),
        ).fetchone()
        if not order:
            abort(404)
        if order["status"] == "Livre":
            flash("Ou pa ka efase yon kòmann ki deja livre.", "error")
            return redirect(url_for("admin") + "#koman")
        c.execute("DELETE FROM orders WHERE id=?", (oid,))
    flash(f"Kòmann #{oid} ki poko fini efase definitivman.", "success")
    return redirect(url_for("admin") + "#koman")


@app.post("/admin/order/<int:oid>/payment")
@admin_required
def payment_status(oid):
    status = request.form.get("payment_status", "")
    if status not in ("An atant", "À payer à la livraison", "Verifye", "Refize"):
        abort(400)
    with connect() as c:
        result = c.execute("""
            UPDATE orders
            SET payment_status=?,
                status=CASE
                    WHEN ?='Verifye' AND status<>'Livre' THEN 'Peman verifye'
                    WHEN ?='Refize' THEN 'Resevwa'
                    ELSE status
                END
            WHERE id=?
        """, (status, status, status, oid))
        if result.rowcount == 0:
            abort(404)
        row = c.execute("SELECT status, final_price, receipt_token FROM orders WHERE id=?", (oid,)).fetchone()
        if status == "Verifye" and row["status"] == "Livre" and row["final_price"] and not row["receipt_token"]:
            c.execute(
                "UPDATE orders SET receipt_token=? WHERE id=?",
                (secrets.token_urlsafe(32), oid),
            )
    flash("Estati peman an mete ajou.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/order/<int:oid>/status")
@admin_required
def order_status(oid):
    status = request.form.get("status", "Resevwa")
    if status not in (
        "Resevwa", "Peman verifye", "An preparasyon",
        "An livrezon", "Livre", "Anile",
    ):
        abort(400)
    with connect() as c:
        delivered_by = session.get("full_name") or ("Direktè prensipal" if session.get("role") == "owner" else "Administrasyon")
        delivered_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
        c.execute("""
            UPDATE orders
            SET status=?,
                delivered_by=CASE WHEN ?='Livre' THEN ? ELSE delivered_by END,
                delivered_at=CASE WHEN ?='Livre' THEN COALESCE(NULLIF(delivered_at,''), ?) ELSE delivered_at END
            WHERE id=?
        """, (status, status, delivered_by, status, delivered_at, oid))
        row = c.execute("SELECT payment_status, final_price, receipt_token FROM orders WHERE id=?", (oid,)).fetchone()
        if status == "Livre" and row and row["payment_status"] == "Verifye" and row["final_price"]:
            if not row["receipt_token"]:
                c.execute(
                    "UPDATE orders SET receipt_token=? WHERE id=?",
                    (secrets.token_urlsafe(32), oid),
                )
            flash("Kòmann lan make Livre. Resi kliyan an disponib kounye a.", "success")
    return redirect(url_for("admin") + "#koman")


@app.route("/admin/settings", methods=["POST"])
@admin_required
def save_settings():
    allowed = {
        "business_name", "slogan", "address", "whatsapp", "whatsapp_2", "whatsapp_3",
        "moncash", "natcash", "account_name", "special_offer",
    }
    image_file = request.files.get("special_offer_image")
    video_file = request.files.get("special_offer_video")
    upload_error = check_image_upload(image_file)
    if upload_error:
        flash(upload_error, "error")
        return redirect(url_for("admin") + "#biznis")
    try:
        image_value = None
        video_value = None
        if image_file and image_file.filename:
            image_value = save_image(image_file, "special-offers")
        elif request.form.get("remove_special_offer_image") == "on":
            image_value = ""
        if video_file and video_file.filename:
            video_value = save_video(video_file, "special-offers")
        elif request.form.get("remove_special_offer_video") == "on":
            video_value = ""
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("admin") + "#biznis")
    with connect() as c:
        for key in allowed:
            value = request.form.get(key)
            if value is not None:
                max_length = 1000 if key == "special_offer" else 250
                c.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value.strip()[:max_length]),
                )
        if image_value is not None:
            c.execute(
                "INSERT INTO settings(key,value) VALUES('special_offer_image',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (image_value,),
            )
        if video_value is not None:
            c.execute(
                "INSERT INTO settings(key,value) VALUES('special_offer_video',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (video_value,),
            )
    flash("Enfòmasyon biznis la mete ajou.", "success")
    return redirect(url_for("admin"))


@app.get("/health")
@app.get("/.")
@limiter.exempt
def health():
    """Report healthy only when every required application table is queryable."""
    required_tables = (
        "products", "special_gallery", "product_media", "orders",
        "settings", "team_members", "staff_accounts", "staff_tasks",
        "staff_notifications", "staff_task_reports",
    )
    try:
        with connect() as c:
            for table in required_tables:
                # Table names are fixed above; SELECT 1 works on SQLite and PostgreSQL.
                try:
                    c.execute(f"SELECT 1 FROM {table} LIMIT 0")
                except Exception:
                    app.logger.exception("Health check found a missing or unreadable table: %s", table)
                    return {"status": "error", "database": "not_ready"}, 503
    except Exception:
        app.logger.exception("Health check could not connect to the application database")
        return {"status": "error", "database": "unavailable"}, 503
    return {"status": "ok"}


@app.get("/admin/push/public-key")
@admin_required
def admin_push_public_key():
    return {"publicKey": os.environ.get("VAPID_PUBLIC_KEY", "")}


@app.post("/admin/push/subscribe")
@admin_required
def admin_push_subscribe():
    if session.get("role") != "owner":
        abort(403)
    subscription = request.get_json(silent=True) or {}
    if not isinstance(subscription, dict) or not isinstance(subscription.get("endpoint"), str):
        return {"error": "Invalid subscription"}, 400
    keys = subscription.get("keys")
    if not isinstance(keys, dict) or not keys.get("p256dh") or not keys.get("auth"):
        return {"error": "Invalid subscription keys"}, 400
    with connect() as c:
        row = c.execute("SELECT value FROM settings WHERE key='admin_push_subscriptions'").fetchone()
        subscriptions = json.loads(row["value"]) if row and row["value"] else []
        subscriptions = [item for item in subscriptions if item.get("endpoint") != subscription["endpoint"]]
        subscriptions.append(subscription)
        c.execute("INSERT INTO settings(key,value) VALUES('admin_push_subscriptions',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(subscriptions),))
    return {"ok": True}


@app.get("/sw.js")
def service_worker():
    response = app.make_response(send_file(ROOT / "static" / "sw.js", mimetype="application/javascript"))
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/manifest.json")
def manifest():
    return {
        "name": "JAMES BUSINESS",
        "short_name": "JB",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f4f7fb",
        "theme_color": "#071b36",
        "icons": [
            {"src": "/static/james-business-icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/james-business-icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/james-business-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}
        ],
    }


if __name__ == "__main__":
    app.run(debug=False)
