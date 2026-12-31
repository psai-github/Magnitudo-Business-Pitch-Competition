import hashlib
import hmac
import json
import logging
import os
import secrets
import smtplib
import ssl
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, session, url_for

load_dotenv()

# Optional Firebase Admin SDK initialization
firebase_admin_ready = False
db = None
try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth
    from firebase_admin import credentials, firestore

    cred_path = os.getenv("FIREBASE_CREDENTIALS_PATH")
    if cred_path and os.path.exists(cred_path):
        if not firebase_admin._apps:
            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred)
        db = firestore.client()
        firebase_admin_ready = True
except Exception as exc:
    print(f"[WARN] Firebase Admin SDK not initialized: {exc}")

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
app.logger.setLevel(logging.INFO)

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


def send_email(to_email, subject, body):
    brevo_key = os.getenv("BREVO_API_KEY", "").strip()
    sender_email = parseaddr(
        os.getenv("BREVO_SENDER_EMAIL") or os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER") or ""
    )[1]
    sender_name = os.getenv("BREVO_SENDER_NAME", "Magnitudo").strip()
    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    provider = os.getenv("EMAIL_PROVIDER", "").strip().lower() or (
        "brevo" if brevo_key else "resend" if resend_key else "smtp"
    )

    if provider == "brevo":
        if not brevo_key or not sender_email:
            raise RuntimeError("Set BREVO_API_KEY and a verified BREVO_SENDER_EMAIL.")
        if not os.getenv("BREVO_SENDER_EMAIL", "").strip():
            app.logger.warning("BREVO_SENDER_EMAIL is not set; using the existing sender configuration. Verify that address in Brevo.")
        payload = json.dumps(
            {
                "sender": {"name": sender_name, "email": sender_email},
                "to": [{"email": to_email}],
                "subject": subject,
                "textContent": body,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.brevo.com/v3/smtp/email",
            data=payload,
            headers={
                "api-key": brevo_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Magnitudo/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read())
                if resp.status != 201 or not result.get("messageId"):
                    raise RuntimeError("Brevo did not return a transactional message ID.")
                app.logger.info("Brevo accepted transactional email: %s", result["messageId"])
        except urllib.error.HTTPError as exc:
            # Keep provider diagnostics in Render logs, not in the public signup form.
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Brevo HTTP {exc.code}: {err_body}") from exc
        return

    sender = os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER") or "Magnitudo <onboarding@resend.dev>"

    if provider == "resend":
        if not resend_key:
            raise RuntimeError("Set RESEND_API_KEY.")
        payload = json.dumps(
            {
                "from": sender,
                "to": [to_email],
                "subject": subject,
                "text": body,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {resend_key}",
                "Content-Type": "application/json",
                "User-Agent": "Magnitudo/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Resend error ({exc.code}): {err_body}") from exc
        return

    if provider != "smtp":
        raise RuntimeError("EMAIL_PROVIDER must be brevo, resend or smtp.")
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASSWORD", "")

    if not user or not password:
        raise RuntimeError(
            "Email is not configured yet. Add BREVO_API_KEY or SMTP credentials."
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(body)

    tls = ssl.create_default_context()
    connection = (
        smtplib.SMTP_SSL(host, port, timeout=10, context=tls)
        if port == 465 else smtplib.SMTP(host, port, timeout=10)
    )
    with connection as smtp:
        if port != 465:
            smtp.starttls(context=tls)
        smtp.login(user, password)
        smtp.send_message(msg)


def _hash_value(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _email_doc_id(email):
    return _hash_value(email.strip().lower())


def _generate_code():
    return f"{secrets.randbelow(900000) + 100000:06d}"


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.endpoint in {"home", "auth_page", "portal", "admin_dashboard", "sponsors_page"}:
        # These pages depend on the signed-in session. Don't reuse a previous
        # guest homepage or another account's dashboard from the browser cache.
        response.headers["Cache-Control"] = "no-store"
    return response


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            return redirect(url_for("auth_page", mode="signin"))
        return view(*args, **kwargs)

    return wrapped


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user"):
            return jsonify({"error": "Authentication required."}), 401
        return view(*args, **kwargs)

    return wrapped


def api_admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = session.get("user")
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        if user.get("role") != "admin":
            return jsonify({"error": "Admin access required."}), 403
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = session.get("user")
        if not user:
            return redirect(url_for("auth_page", mode="signin"))
        if user.get("role") != "admin":
            return redirect(url_for("home"))
        return view(*args, **kwargs)

    return wrapped


@app.route("/")
def home():
    user = session.get("user")
    if user:
        template = "admin.html" if user.get("role") == "admin" else "portal.html"
        return render_template(template, user=user)
    return render_template("index.html", firebase_config=get_firebase_client_config())


@app.route("/login")
def auth_page():
    if session.get("user"):
        return redirect(url_for("home"))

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


# Signup codes are kept in Firestore, but passwords are never stored there.
# Firebase Auth accounts are created only after the user proves email ownership.
SIGNUP_CODE_TTL = 600
SIGNUP_RESEND_DELAY = 30
SIGNUP_MAX_ATTEMPTS = 5


class SignupError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _signup_user(email):
    try:
        return firebase_auth.get_user_by_email(email)
    except firebase_auth.UserNotFoundError:
        return None


def _check_pending_user(user, pending):
    if user is None:
        return
    # Only recover a disabled, unverified account that belongs to a known
    # unfinished signup. Never enable an existing verified or suspended user.
    if not user.disabled or user.email_verified or pending.get("uid") != user.uid:
        raise SignupError("An account with this email already exists. Please sign in.", 409)
    profile = db.collection("users").document(user.uid).get()
    if profile.exists and not (profile.to_dict() or {}).get("signupPending"):
        raise SignupError("An account with this email already exists. Please contact support.", 409)


def _signup_transaction(fn, *args):
    return firestore.transactional(fn)(db.transaction(), *args)


def _reserve_signup(transaction, ref, user, fields, now):
    snap = ref.get(transaction=transaction)
    old = (snap.to_dict() or {}) if snap.exists else {}
    _check_pending_user(user, old)
    if old.get("status") == "verifying" and now < old.get("claimedAt", 0) + 300:
        raise SignupError("Verification is in progress. Please wait and try again.", 409)
    if now < old.get("requestedAt", 0) + SIGNUP_RESEND_DELAY:
        raise SignupError("Please wait 30 seconds before requesting another code.", 429)
    fields["uid"] = user.uid if user else secrets.token_hex(20)
    transaction.set(ref, fields)


def _update_signup(transaction, ref, challenge, updates):
    snap = ref.get(transaction=transaction)
    pending = (snap.to_dict() or {}) if snap.exists else {}
    if pending.get("challenge") != challenge:
        return False
    transaction.update(ref, updates)
    return True


def _claim_signup(transaction, ref, challenge, code, now):
    snap = ref.get(transaction=transaction)
    pending = (snap.to_dict() or {}) if snap.exists else {}
    if pending.get("challenge") != challenge or pending.get("status") != "sent":
        return None, "No active verification found. Please request a new code."
    if now >= pending.get("expiresAt", 0):
        return None, "Verification code expired. Please request a new one."
    attempts = pending.get("attempts", 0)
    if attempts >= SIGNUP_MAX_ATTEMPTS:
        return None, "Too many incorrect attempts. Please request a new code."
    if not hmac.compare_digest(_hash_value(challenge + code), pending.get("codeHash", "")):
        transaction.update(ref, {"attempts": attempts + 1})
        return None, "Invalid verification code."
    transaction.update(ref, {"status": "verifying", "claimedAt": now})
    return pending, None


@app.route("/api/auth/send-signup-code", methods=["POST"])
def send_signup_code():
    if session.get("user"):
        return jsonify({"error": "You're already signed in. Go to My Account."}), 409
    if not firebase_admin_ready or db is None:
        return jsonify({"error": "Server Firebase is not configured."}), 503

    data = request.get_json(silent=True) or {}
    first_name = str(data.get("firstName") or "").strip()
    last_name = str(data.get("lastName") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    grade = str(data.get("grade") or "").strip()
    if not first_name or not last_name or not email or "@" not in email:
        return jsonify({"error": "Please fill in your name and a valid email."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters."}), 400

    now = int(time.time())
    code = _generate_code()
    challenge = secrets.token_urlsafe(32)
    ref = db.collection("signup_codes").document(_email_doc_id(email))
    fields = {
        "email": email,
        "firstName": first_name,
        "lastName": last_name,
        "grade": grade,
        "challenge": challenge,
        "codeHash": _hash_value(challenge + code),
        "expiresAt": now + SIGNUP_CODE_TTL,
        "requestedAt": now,
        "attempts": 0,
        "status": "sending",
    }
    try:
        _signup_transaction(_reserve_signup, ref, _signup_user(email), fields, now)
    except SignupError as exc:
        return jsonify({"error": str(exc)}), exc.status
    except Exception:
        app.logger.exception("Could not reserve signup verification")
        return jsonify({"error": "Could not start signup. Please try again."}), 503

    try:
        send_email(
            email,
            "Your Magnitudo verification code",
            f"Hi {first_name},\n\nYour Magnitudo verification code is: {code}\n\nThis code expires in 10 minutes.",
        )
        if not _signup_transaction(_update_signup, ref, challenge, {"status": "sent"}):
            raise RuntimeError("Signup request was superseded.")
    except Exception as exc:
        app.logger.error("Signup email failed: %s", exc)
        try:
            _signup_transaction(_update_signup, ref, challenge, {"status": "failed", "codeHash": ""})
        except Exception:
            app.logger.exception("Could not mark signup email as failed")
        return jsonify({"error": "We couldn't send your verification email. Please try again in 30 seconds."}), 502

    return jsonify({"ok": True, "challenge": challenge})


@app.route("/api/auth/verify-signup-code", methods=["POST"])
def verify_signup_code():
    if session.get("user"):
        return jsonify({"error": "You're already signed in. Go to My Account."}), 409
    if not firebase_admin_ready or db is None:
        return jsonify({"error": "Server Firebase is not configured."}), 503

    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()
    code = str(data.get("code") or "").strip()
    challenge = str(data.get("challenge") or "")
    password = str(data.get("password") or "")
    if not email or not challenge or len(code) != 6 or not code.isascii() or not code.isdigit():
        return jsonify({"error": "Enter the 6-digit verification code or request a new one."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters."}), 400

    ref = db.collection("signup_codes").document(_email_doc_id(email))
    try:
        pending, error = _signup_transaction(_claim_signup, ref, challenge, code, int(time.time()))
    except Exception:
        app.logger.exception("Could not check signup verification")
        return jsonify({"error": "Could not verify account. Please try again."}), 503
    if error:
        return jsonify({"error": error}), 400

    uid = pending["uid"]
    display_name = f"{pending['firstName']} {pending['lastName']}".strip()
    profile_ref = db.collection("users").document(uid)
    try:
        existing = _signup_user(email)
        _check_pending_user(existing, pending)
        if existing is None:
            firebase_auth.create_user(uid=uid, email=email, password=password,
                                      display_name=display_name, email_verified=False, disabled=True)
        else:
            # A legacy pending account may have been created with a different
            # password. Replace it only after successful email verification.
            firebase_auth.update_user(uid, password=password, display_name=display_name)

        profile_ref.set({
            "uid": uid,
            "firstName": pending["firstName"],
            "lastName": pending["lastName"],
            "name": display_name,
            "email": email,
            "grade": pending.get("grade", ""),
            "role": "participant",
            "pitchId": None,
            "createdAt": firestore.SERVER_TIMESTAMP,
            "signupPending": True,
        })
        firebase_auth.update_user(uid, email_verified=True, disabled=False)
    except Exception as exc:
        app.logger.error("Could not complete verified signup: %s", exc)
        try:
            _signup_transaction(_update_signup, ref, challenge, {"status": "sent"})
        except Exception:
            app.logger.exception("Could not reopen signup verification")
        return jsonify({"error": "Could not create account. Please try verifying again."}), 503

    # Failure to remove temporary metadata must not prevent a verified user from signing in.
    try:
        profile_ref.update({"signupPending": firestore.DELETE_FIELD})
        ref.delete()
    except Exception:
        app.logger.exception("Could not clean up completed signup metadata")
    session.clear()
    session["user"] = {
        "uid": uid,
        "email": email,
        "name": display_name,
        "email_verified": True,
        "role": "participant",
    }
    return jsonify({"ok": True, "redirect": url_for("home")})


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
    if role != "admin" and db is not None:
        usnap = db.collection("users").document(decoded.get("uid")).get()
        if usnap.exists:
            ud = usnap.to_dict() or {}
            if ud.get("admin") is True or ud.get("role") == "admin":
                role = "admin"
    session.clear()
    session["user"] = {
        "uid": decoded.get("uid"),
        "email": decoded.get("email", ""),
        "name": decoded.get("name", ""),
        "email_verified": bool(decoded.get("email_verified")),
        "role": role,
    }

    return jsonify({"ok": True, "role": role, "redirect": url_for("home")})


@app.route("/api/pitch", methods=["GET"])
@api_login_required
def get_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    user_data = user_snap.to_dict() if user_snap.exists else {}
    pitch_id = user_data.get("pitchId")
    if not pitch_id:
        return jsonify({"pitch": None})

    pitch_snap = db.collection("pitches").document(pitch_id).get()
    if not pitch_snap.exists:
        db.collection("users").document(uid).set({"pitchId": None}, merge=True)
        return jsonify({"pitch": None})

    pitch = pitch_snap.to_dict()
    if pitch.get("deleted") is True:
        db.collection("users").document(uid).set({"pitchId": None}, merge=True)
        return jsonify({"pitch": None})
    members = []
    for member_uid in pitch.get("members", []):
        msnap = db.collection("users").document(member_uid).get()
        if msnap.exists:
            md = msnap.to_dict()
            members.append(
                {
                    "uid": member_uid,
                    "name": md.get("name") or f"{md.get('firstName', '')} {md.get('lastName', '')}".strip() or md.get("email", ""),
                    "email": md.get("email", ""),
                    "role": "Owner" if member_uid == pitch.get("ownerUid") else "Collaborator",
                }
            )

    return jsonify(
        {
            "pitch": {
                "id": pitch_id,
                "ownerUid": pitch.get("ownerUid"),
                "title": pitch.get("title", ""),
                "category": pitch.get("category", ""),
                "deckUrl": pitch.get("deckUrl", ""),
                "questions": pitch.get("questions", {}),
                "feedback": pitch.get("feedback", ""),
                "decision": pitch.get("decision", "pending"),
                "rankScore": pitch.get("rankScore"),
                "status": pitch.get("status", "draft"),
                "isOwner": pitch.get("ownerUid") == uid,
                "members": members,
            }
        }
    )


@app.route("/api/pitch/create", methods=["POST"])
@api_login_required
def create_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_ref = db.collection("users").document(uid)
    user_snap = user_ref.get()
    if user_snap.exists and user_snap.to_dict().get("pitchId"):
        return jsonify({"error": "You can only be part of one pitch at a time."}), 400

    data = request.get_json(silent=True) or {}
    title = str(data.get("title") or "").strip()
    category = str(data.get("category") or "").strip()
    if not title:
        return jsonify({"error": "Pitch title is required."}), 400

    pitch_ref = db.collection("pitches").document()
    pitch_ref.set(
        {
            "id": pitch_ref.id,
            "ownerUid": uid,
            "title": title,
            "category": category,
            "members": [uid],
            "questions": {"problem": "", "solution": "", "market": "", "model": ""},
            "status": "draft",
            "createdAt": firestore.SERVER_TIMESTAMP,
        }
    )
    user_ref.set({"pitchId": pitch_ref.id}, merge=True)
    return jsonify({"ok": True, "pitchId": pitch_ref.id})


@app.route("/api/pitch/update", methods=["POST"])
@api_login_required
def update_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "No pitch found."}), 404

    pitch_ref = db.collection("pitches").document(pitch_id)
    pitch_snap = pitch_ref.get()
    if not pitch_snap.exists:
        return jsonify({"error": "Pitch not found."}), 404

    pitch = pitch_snap.to_dict()
    if uid not in pitch.get("members", []):
        return jsonify({"error": "Forbidden."}), 403
    if pitch.get("status") == "submitted":
        return jsonify({"error": "This pitch has already been submitted and is locked."}), 400

    data = request.get_json(silent=True) or {}
    updates = {}
    if "title" in data:
        updates["title"] = str(data.get("title") or "").strip()
    if "category" in data:
        updates["category"] = str(data.get("category") or "").strip()
    if "deckUrl" in data:
        updates["deckUrl"] = str(data.get("deckUrl") or "").strip()
    if "questions" in data and isinstance(data["questions"], dict):
        q = data["questions"]
        updates["questions"] = {
            "problem": str(q.get("problem") or "").strip(),
            "solution": str(q.get("solution") or "").strip(),
            "market": str(q.get("market") or "").strip(),
            "model": str(q.get("model") or "").strip(),
        }

    if updates:
        pitch_ref.update(updates)
    return jsonify({"ok": True})


@app.route("/api/pitch/submit", methods=["POST"])
@api_login_required
def submit_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "No pitch found."}), 404

    pitch_ref = db.collection("pitches").document(pitch_id)
    pitch = pitch_ref.get().to_dict() or {}
    q = pitch.get("questions") or {}
    if not pitch.get("title") or not pitch.get("category") or not all(
        str(q.get(k) or "").strip() for k in ("problem", "solution", "market", "model")
    ):
        return jsonify({"error": "Complete Pitch Details and Questions before submitting."}), 400

    pitch_ref.update({"status": "submitted", "submittedAt": firestore.SERVER_TIMESTAMP})
    return jsonify({"ok": True})


@app.route("/api/pitch/invite", methods=["POST"])
@api_login_required
def invite_member():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "Create a pitch first."}), 400

    pitch = db.collection("pitches").document(pitch_id).get().to_dict() or {}
    if pitch.get("ownerUid") != uid:
        return jsonify({"error": "Only the pitch creator can invite members."}), 403
    if pitch.get("status") == "submitted":
        return jsonify({"error": "Cannot invite members to a submitted pitch."}), 400

    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return jsonify({"error": "Enter a valid email address."}), 400

    try:
        invited_user = firebase_auth.get_user_by_email(email)
    except firebase_auth.UserNotFoundError:
        return jsonify({"error": "No Magnitudo account found with that email."}), 404

    invited_snap = db.collection("users").document(invited_user.uid).get()
    if invited_snap.exists and invited_snap.to_dict().get("pitchId"):
        return jsonify({"error": "That user is already part of a pitch."}), 400

    code = _generate_code()
    db.collection("invites").document(code).set(
        {
            "code": code,
            "pitchId": pitch_id,
            "pitchTitle": pitch.get("title", "Untitled Pitch"),
            "email": email,
            "expiresAt": int(time.time()) + 86400,  # 24 hours
        }
    )

    try:
        send_email(
            email,
            f"You're invited to join {pitch.get('title', 'a pitch')} on Magnitudo",
            (
                f"Hi,\n\nYou have been invited to join the pitch \"{pitch.get('title', 'Untitled Pitch')}\" "
                f"on Magnitudo.\n\nSign in to your account, click \"Join Existing Pitch\", and enter this code:\n\n"
                f"{code}\n\nThis code expires in 24 hours."
            ),
        )
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify({"ok": True})


@app.route("/api/pitch/join", methods=["POST"])
@api_login_required
def join_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    email = (session["user"].get("email") or "").strip().lower()
    user_ref = db.collection("users").document(uid)
    user_snap = user_ref.get()
    if user_snap.exists and user_snap.to_dict().get("pitchId"):
        return jsonify({"error": "You can only be part of one pitch at a time."}), 400

    data = request.get_json(silent=True) or {}
    code = str(data.get("code") or "").strip()
    if not code:
        return jsonify({"error": "Enter your invite code."}), 400

    invite_ref = db.collection("invites").document(code)
    invite_snap = invite_ref.get()
    if not invite_snap.exists:
        return jsonify({"error": "Invalid invite code."}), 400

    invite = invite_snap.to_dict()
    if int(time.time()) > int(invite.get("expiresAt", 0)):
        invite_ref.delete()
        return jsonify({"error": "This invite code has expired."}), 400
    if invite.get("email", "").lower() != email:
        return jsonify({"error": "This invite code was sent to a different email address."}), 403

    pitch_id = invite.get("pitchId")
    pitch_ref = db.collection("pitches").document(pitch_id)
    if not pitch_ref.get().exists:
        invite_ref.delete()
        return jsonify({"error": "This pitch no longer exists."}), 404

    pitch_ref.update({"members": firestore.ArrayUnion([uid])})
    user_ref.set({"pitchId": pitch_id}, merge=True)
    invite_ref.delete()
    return jsonify({"ok": True})


@app.route("/api/pitch/members/remove", methods=["POST"])
@api_login_required
def remove_member():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "No pitch found."}), 404

    pitch_ref = db.collection("pitches").document(pitch_id)
    pitch = pitch_ref.get().to_dict() or {}
    if pitch.get("ownerUid") != uid:
        return jsonify({"error": "Only the pitch creator can remove members."}), 403

    data = request.get_json(silent=True) or {}
    target_uid = str(data.get("uid") or "").strip()
    if not target_uid or target_uid == uid:
        return jsonify({"error": "Invalid member."}), 400

    pitch_ref.update({"members": firestore.ArrayRemove([target_uid])})
    db.collection("users").document(target_uid).set({"pitchId": None}, merge=True)
    return jsonify({"ok": True})


@app.route("/api/pitch/leave", methods=["POST"])
@api_login_required
def leave_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_ref = db.collection("users").document(uid)
    user_snap = user_ref.get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "No pitch found."}), 404

    pitch_ref = db.collection("pitches").document(pitch_id)
    pitch = pitch_ref.get().to_dict() or {}
    if pitch.get("ownerUid") == uid:
        return jsonify({"error": "The creator cannot leave. Delete the pitch instead."}), 400

    pitch_ref.update({"members": firestore.ArrayRemove([uid])})
    user_ref.set({"pitchId": None}, merge=True)
    return jsonify({"ok": True})


@app.route("/api/pitch", methods=["DELETE"])
@api_login_required
def delete_pitch():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    uid = session["user"]["uid"]
    user_snap = db.collection("users").document(uid).get()
    pitch_id = (user_snap.to_dict() or {}).get("pitchId") if user_snap.exists else None
    if not pitch_id:
        return jsonify({"error": "No pitch found."}), 404

    pitch_ref = db.collection("pitches").document(pitch_id)
    pitch = pitch_ref.get().to_dict() or {}
    if pitch.get("ownerUid") != uid:
        return jsonify({"error": "Only the pitch creator can delete the pitch."}), 403

    for member_uid in pitch.get("members", []):
        db.collection("users").document(member_uid).set({"pitchId": None}, merge=True)

    for inv in db.collection("invites").where("pitchId", "==", pitch_id).stream():
        inv.reference.delete()

    pitch_ref.update(
        {
            "deleted": True,
            "deletedAt": firestore.SERVER_TIMESTAMP,
            "deletedBy": uid,
        }
    )
    return jsonify({"ok": True})


@app.route("/api/auth/logout", methods=["POST"])
@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    if request.path == "/logout":
        return redirect(url_for("home"))
    return jsonify({"ok": True, "redirect": url_for("home")})


@app.route("/api/feedback", methods=["POST"])
@api_login_required
def submit_competition_feedback():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    user = session["user"]
    data = request.get_json(silent=True) or {}
    rating = data.get("rating")
    enjoyed = str(data.get("enjoyed") or "").strip()
    improve = str(data.get("improve") or "").strip()
    comments = str(data.get("comments") or "").strip()

    try:
        rating_int = max(1, min(5, int(rating)))
    except Exception:
        return jsonify({"error": "Please select a rating from 1 to 5."}), 400

    db.collection("competition_feedback").add(
        {
            "uid": user.get("uid"),
            "name": user.get("name") or user.get("email", ""),
            "email": user.get("email", ""),
            "rating": rating_int,
            "enjoyed": enjoyed,
            "improve": improve,
            "comments": comments,
            "createdAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return jsonify({"ok": True})


@app.route("/api/sponsors/inquiry", methods=["POST"])
def create_sponsor_inquiry():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    organization = str(data.get("organization") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    interest = str(data.get("partnership_interest") or "").strip()
    message = str(data.get("message") or "").strip()

    if not name or not organization or not email:
        return jsonify({"error": "Name, organization, and email are required."}), 400

    db.collection("sponsor_inquiries").add(
        {
            "name": name,
            "organization": organization,
            "email": email,
            "partnership_interest": interest,
            "message": message,
            "createdAt": firestore.SERVER_TIMESTAMP,
        }
    )
    return jsonify({"ok": True})


@app.route("/api/admin/overview", methods=["GET"])
@api_admin_required
def admin_overview():
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    users = []
    schools_map = {}
    users_by_uid = {}
    for snap in db.collection("users").stream():
        u = snap.to_dict() or {}
        u["uid"] = snap.id
        users_by_uid[snap.id] = u
        school = (u.get("school") or "").strip()
        if school:
            schools_map[school] = schools_map.get(school, 0) + 1
        users.append(
            {
                "uid": snap.id,
                "name": u.get("name") or f"{u.get('firstName', '')} {u.get('lastName', '')}".strip() or u.get("email", ""),
                "email": u.get("email", ""),
                "grade": u.get("grade", ""),
                "school": school,
                "role": u.get("role", "participant"),
                "pitchId": u.get("pitchId"),
            }
        )

    pitches = []
    for snap in db.collection("pitches").stream():
        p = snap.to_dict() or {}
        owner = users_by_uid.get(p.get("ownerUid"), {})
        pitches.append(
            {
                "id": snap.id,
                "title": p.get("title", "Untitled Pitch"),
                "category": p.get("category", ""),
                "deckUrl": p.get("deckUrl", ""),
                "status": p.get("status", "draft"),
                "decision": p.get("decision", "pending"),
                "rankScore": p.get("rankScore"),
                "feedback": p.get("feedback", ""),
                "deleted": bool(p.get("deleted")),
                "ownerUid": p.get("ownerUid", ""),
                "ownerName": owner.get("name") or owner.get("email", ""),
                "memberCount": len(p.get("members", [])),
                "questions": p.get("questions", {}),
            }
        )

    inquiries = []
    for snap in db.collection("sponsor_inquiries").stream():
        inq = snap.to_dict() or {}
        inquiries.append(
            {
                "id": snap.id,
                "name": inq.get("name", ""),
                "organization": inq.get("organization", ""),
                "email": inq.get("email", ""),
                "partnership_interest": inq.get("partnership_interest", ""),
                "message": inq.get("message", ""),
            }
        )

    competition_feedback = []
    for snap in db.collection("competition_feedback").stream():
        fb = snap.to_dict() or {}
        competition_feedback.append(
            {
                "id": snap.id,
                "name": fb.get("name", ""),
                "email": fb.get("email", ""),
                "rating": fb.get("rating", 0),
                "enjoyed": fb.get("enjoyed", ""),
                "improve": fb.get("improve", ""),
                "comments": fb.get("comments", ""),
            }
        )

    schools = [{"name": k, "count": v} for k, v in sorted(schools_map.items(), key=lambda x: (-x[1], x[0]))]
    return jsonify(
        {
            "users": users,
            "pitches": pitches,
            "schools": schools,
            "inquiries": inquiries,
            "feedback": competition_feedback,
        }
    )


@app.route("/api/admin/pitch/<pitch_id>/review", methods=["POST"])
@api_admin_required
def admin_review_pitch(pitch_id):
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    pitch_ref = db.collection("pitches").document(pitch_id)
    if not pitch_ref.get().exists:
        return jsonify({"error": "Pitch not found."}), 404

    data = request.get_json(silent=True) or {}
    updates = {}
    if "decision" in data and data["decision"] in ("pending", "passed", "rejected"):
        updates["decision"] = data["decision"]
    if "rankScore" in data:
        raw = data["rankScore"]
        updates["rankScore"] = None if raw in ("", None) else max(0, min(100, int(raw)))
    if "feedback" in data:
        updates["feedback"] = str(data.get("feedback") or "").strip()

    if updates:
        pitch_ref.update(updates)
    return jsonify({"ok": True})


@app.route("/api/admin/pitch/<pitch_id>/restore", methods=["POST"])
@api_admin_required
def admin_restore_pitch(pitch_id):
    if db is None:
        return jsonify({"error": "Firestore is not configured."}), 503

    pitch_ref = db.collection("pitches").document(pitch_id)
    snap = pitch_ref.get()
    if not snap.exists:
        return jsonify({"error": "Pitch not found."}), 404

    pitch_ref.update({"deleted": False})
    return jsonify({"ok": True})


@app.route("/sponsors")
def sponsors_page():
    return render_template("sponsors.html")


@app.route("/portal")
@login_required
def portal():
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(debug=not is_production)
