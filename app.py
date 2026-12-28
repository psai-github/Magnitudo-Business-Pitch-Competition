import os
import secrets
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, session, url_for

load_dotenv()

# Optional Firebase Admin SDK initialization
firebase_admin_ready = False
try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth
    from firebase_admin import credentials

    cred_path = os.getenv("FIREBASE_CREDENTIALS_PATH")
    if cred_path and os.path.exists(cred_path):
        if not firebase_admin._apps:
            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred)
        firebase_admin_ready = True
except Exception as exc:
    print(f"[WARN] Firebase Admin SDK not initialized: {exc}")

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)

is_production = os.getenv("FLASK_ENV") == "production"
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=is_production,
)


def get_firebase_client_config():
    return {
        "apiKey": os.getenv("FIREBASE_API_KEY", ""),
        "authDomain": os.getenv("FIREBASE_AUTH_DOMAIN", ""),
        "projectId": os.getenv("FIREBASE_PROJECT_ID", ""),
        "storageBucket": os.getenv("FIREBASE_STORAGE_BUCKET", ""),
        "messagingSenderId": os.getenv("FIREBASE_MESSAGING_SENDER_ID", ""),
        "appId": os.getenv("FIREBASE_APP_ID", ""),
    }


def is_firebase_client_configured():
    cfg = get_firebase_client_config()
    return bool(cfg["apiKey"] and cfg["authDomain"] and cfg["projectId"])


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            return redirect(url_for("auth_page", mode="signin"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = session.get("user")
        if not user:
            return redirect(url_for("auth_page", mode="signin"))
        if user.get("role") != "admin":
            return redirect(url_for("portal"))
        return view(*args, **kwargs)

    return wrapped


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/auth")
@app.route("/login")
@app.route("/signup")
def auth_page():
    if session.get("user"):
        target = "admin_dashboard" if session["user"].get("role") == "admin" else "portal"
        return redirect(url_for(target))

    mode = request.args.get("mode")
    if not mode:
        mode = "signup" if request.path == "/signup" else "signin"
    if mode not in ("signin", "signup"):
        mode = "signin"

    return render_template(
        "auth.html",
        initial_mode=mode,
        firebase_config=get_firebase_client_config(),
        firebase_configured=is_firebase_client_configured(),
    )


@app.route("/api/auth/session", methods=["POST"])
def create_session():
    if not firebase_admin_ready:
        return (
            jsonify(
                {
                    "error": (
                        "Server authentication is not configured yet. "
                        "Add your Firebase service account JSON and set FIREBASE_CREDENTIALS_PATH in .env."
                    )
                }
            ),
            503,
        )

    payload = request.get_json(silent=True) or {}
    id_token = payload.get("idToken")
    if not id_token or not isinstance(id_token, str):
        return jsonify({"error": "Missing Firebase ID token."}), 400

    try:
        decoded = firebase_auth.verify_id_token(id_token)
    except Exception:
        return jsonify({"error": "Invalid or expired authentication token."}), 401

    role = "admin" if decoded.get("admin") is True else "participant"
    session.clear()
    session["user"] = {
        "uid": decoded.get("uid"),
        "email": decoded.get("email", ""),
        "name": decoded.get("name", ""),
        "email_verified": bool(decoded.get("email_verified")),
        "role": role,
    }

    redirect_url = url_for("admin_dashboard") if role == "admin" else url_for("portal")
    return jsonify({"ok": True, "role": role, "redirect": redirect_url})


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True, "redirect": url_for("home")})


@app.route("/portal")
@login_required
def portal():
    user = session["user"]
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>Portal — Magnitudo</title>"
        f"<link rel='stylesheet' href='{url_for('static', filename='styles.css')}'></head>"
        f"<body><main class='container' style='padding-block:4rem'>"
        f"<p class='eyebrow'>COMPETITOR PORTAL</p>"
        f"<h1>Welcome, {user.get('name') or user.get('email')}</h1>"
        f"<p>Signed in as <strong>{user.get('email')}</strong> ({user.get('role')}).</p>"
        f"<p>The proposal submission editor is the next step.</p>"
        f"<button class='button button-dark' onclick=\"fetch('/api/auth/logout',{{method:'POST'}}).then(()=>location='/')\">Sign out</button>"
        f"</main></body></html>"
    )


@app.route("/admin")
@admin_required
def admin_dashboard():
    user = session["user"]
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>Admin — Magnitudo</title>"
        f"<link rel='stylesheet' href='{url_for('static', filename='styles.css')}'></head>"
        f"<body><main class='container' style='padding-block:4rem'>"
        f"<p class='eyebrow'>ADMIN CONSOLE</p>"
        f"<h1>Admin Dashboard</h1>"
        f"<p>Signed in as <strong>{user.get('email')}</strong>.</p>"
        f"<p>User directory and proposal grading view will live here.</p>"
        f"<button class='button button-dark' onclick=\"fetch('/api/auth/logout',{{method:'POST'}}).then(()=>location='/')\">Sign out</button>"
        f"</main></body></html>"
    )


if __name__ == "__main__":
    app.run(debug=not is_production)
