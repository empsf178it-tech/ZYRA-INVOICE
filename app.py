import base64
from datetime import date, datetime, timedelta
import csv
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
import io
import json
from decimal import Decimal
from functools import wraps
import os
import secrets
import smtplib
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory, session
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from backend.config import BASE_DIR, Config
from backend.db import ensure_demo_user, get_connection, init_db, warm_pool
from backend.pdf_generator import generate_invoice_pdf

PUBLIC_DIR = os.path.join(BASE_DIR, "public")

app = Flask(__name__, static_folder=PUBLIC_DIR, static_url_path="")
app.config["SECRET_KEY"] = Config.SECRET_KEY


def _serialize(obj):
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize(v) for v in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return obj


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return jsonify({"error": "Authentication required"}), 401
        return fn(*args, **kwargs)

    return wrapper


_OVERDUE_REFRESH_CACHE = {}


def _refresh_overdue_invoices(cur, user_id):
    """Mark Sent or Partially Paid invoices past due_date as Overdue (throttled per user)."""
    now = time.time()
    if now - _OVERDUE_REFRESH_CACHE.get(user_id, 0) < 300:
        return
    _OVERDUE_REFRESH_CACHE[user_id] = now
    cur.execute(
        """
        UPDATE invoices
        SET status = 'Overdue'
        WHERE user_id = %s
          AND status IN ('Sent', 'Partially Paid')
          AND due_date < CURRENT_DATE
          AND paid_amount < total_amount
        """,
        (user_id,),
    )


def _recalculate_invoice_payment_status(cur, invoice_id):
    cur.execute("SELECT total_amount, due_date, status FROM invoices WHERE id = %s", (invoice_id,))
    inv = cur.fetchone()
    if not inv:
        return
    cur.execute("SELECT COALESCE(SUM(amount), 0) AS paid FROM payments WHERE invoice_id = %s", (invoice_id,))
    paid = float(cur.fetchone()["paid"])
    total = float(inv["total_amount"])

    if paid >= total and total > 0:
        new_status = "Paid"
    elif paid > 0:
        new_status = "Overdue" if inv["due_date"] < date.today() else "Partially Paid"
    else:
        if inv["status"] == "Draft":
            new_status = "Draft"
        elif inv["due_date"] < date.today():
            new_status = "Overdue"
        else:
            new_status = "Sent"

    cur.execute(
        "UPDATE invoices SET paid_amount = %s, status = %s WHERE id = %s",
        (round(paid, 2), new_status, invoice_id),
    )


# -------------------- Static Page Routes --------------------


@app.route("/")
def serve_home():
    return send_from_directory(PUBLIC_DIR, "index.html")


@app.route("/app")
def serve_app():
    return send_from_directory(PUBLIC_DIR, "app.html")


@app.route("/app/")
def serve_app_slash():
    return redirect("/app")


@app.route("/invoice/<token>")
def serve_public_invoice(token):
    return send_from_directory(PUBLIC_DIR, "invoice.html")


@app.route("/demo")
def direct_demo():
    try:
        user_id = ensure_demo_user()
        session["user_id"] = user_id
        return redirect("/app")
    except Exception as exc:
        return f"Database error: {exc}. Make sure Supabase DATABASE_URL is configured.", 500


# -------------------- Health & Contact --------------------


@app.route("/api/health")
def health():
    try:
        conn = get_connection()
        conn.close()
        return jsonify({"status": "ok", "database": "connected"})
    except Exception as exc:
        return jsonify({"status": "error", "database": "disconnected", "detail": str(exc)}), 500


@app.route("/api/contact", methods=["POST"])
def submit_contact():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip()
    subject = (data.get("subject") or "General Inquiry").strip()
    message = (data.get("message") or "").strip()

    if not name or not email or not message:
        return jsonify({"error": "Name, email, and message are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO contact_messages (name, email, subject, message) VALUES (%s, %s, %s, %s)",
                (name, email, subject, message),
            )
        conn.commit()
        return jsonify({"message": "Thank you! Your message has been received."}), 201
    finally:
        conn.close()


# -------------------- Authentication & Profile --------------------


@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    full_name = (data.get("full_name") or "").strip()
    business_name = (data.get("business_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    password = data.get("password") or ""

    if not full_name or not business_name or not email or len(password) < 6:
        return jsonify({"error": "Full name, business name, valid email, and password (min 6 chars) are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %s", (email,))
            if cur.fetchone():
                return jsonify({"error": "An account with this email already exists."}), 409

            cur.execute(
                """
                INSERT INTO users (full_name, business_name, email, phone, password_hash)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (full_name, business_name, email, phone, generate_password_hash(password)),
            )
            user_id = cur.fetchone()["id"]
        conn.commit()
        session["user_id"] = user_id
        return jsonify({"message": "Account created successfully.", "user_id": user_id}), 201
    finally:
        conn.close()


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE email = %s", (email,))
            user = cur.fetchone()
            if not user or not check_password_hash(user["password_hash"], password):
                return jsonify({"error": "Invalid email or password."}), 401

        session["user_id"] = user["id"]
        user.pop("password_hash", None)
        return jsonify({"user": _serialize(user)})
    finally:
        conn.close()


@app.route("/api/auth/demo-login", methods=["POST"])
def demo_login():
    try:
        user_id = ensure_demo_user()
        session["user_id"] = user_id
        return jsonify({"message": "Logged into demo workspace.", "user_id": user_id})
    except Exception as exc:
        return jsonify({"error": f"Database error: {exc}. Make sure Supabase DATABASE_URL is configured."}), 500


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logged out."})


def _get_reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="zyra-password-reset")


def _is_email_configured():
    return bool(Config.BREVO_API_KEY or Config.RESEND_API_KEY or Config.SMTP_HOST)


def _post_json_email_api(url, headers, payload):
    req = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Email API returned status {resp.status}")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Email API error {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Email API connection failed: {exc.reason}") from exc


def _send_smtp_email(to_email, subject, body_text, attachment_bytes=None, attachment_name=None):
    raw_from = Config.EMAIL_FROM or Config.SMTP_FROM or Config.SMTP_USER or "noreply@zyrainvoice.com"
    parsed_name, parsed_addr = parseaddr(raw_from)
    from_email = parsed_addr or raw_from
    sender_name = parsed_name or "ZYRA Invoice"
    formatted_from = formataddr((sender_name, from_email))

    if Config.BREVO_API_KEY:
        payload = {
            "sender": {"email": from_email, "name": sender_name},
            "to": [{"email": to_email}],
            "subject": subject,
            "textContent": body_text,
        }
        if attachment_bytes and attachment_name:
            payload["attachment"] = [{
                "content": base64.b64encode(attachment_bytes).decode("ascii"),
                "name": attachment_name,
            }]
        _post_json_email_api(
            "https://api.brevo.com/v3/smtp/email",
            {
                "api-key": Config.BREVO_API_KEY,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            payload,
        )
        return True

    if Config.RESEND_API_KEY:
        payload = {
            "from": formatted_from,
            "to": [to_email],
            "subject": subject,
            "text": body_text,
        }
        if attachment_bytes and attachment_name:
            payload["attachments"] = [{
                "filename": attachment_name,
                "content": base64.b64encode(attachment_bytes).decode("ascii"),
            }]
        _post_json_email_api(
            "https://api.resend.com/emails",
            {
                "Authorization": f"Bearer {Config.RESEND_API_KEY}",
                "Content-Type": "application/json",
            },
            payload,
        )
        return True

    if not Config.SMTP_HOST:
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formatted_from
    msg["To"] = to_email
    msg.set_content(body_text)
    if attachment_bytes and attachment_name:
        msg.add_attachment(attachment_bytes, maintype="application", subtype="pdf", filename=attachment_name)
    with smtplib.SMTP(Config.SMTP_HOST, Config.SMTP_PORT, timeout=15) as server:
        server.starttls()
        if Config.SMTP_USER and Config.SMTP_PASSWORD:
            server.login(Config.SMTP_USER, Config.SMTP_PASSWORD)
        server.send_message(msg)
    return True


@app.route("/api/auth/forgot-password", methods=["POST"])
def forgot_password():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    if not email:
        return jsonify({"error": "Email is required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, full_name FROM users WHERE email = %s", (email,))
            user = cur.fetchone()
        if not user:
            return jsonify({"message": "If an account exists for that email, a reset link has been generated."})

        token = _get_reset_serializer().dumps({"uid": user["id"], "email": email})
        reset_url = f"{request.host_url.rstrip('/')}/?reset_token={token}"
        sent = False
        if _is_email_configured():
            try:
                sent = _send_smtp_email(
                    email,
                    "ZYRA Invoice — Password Reset",
                    f"Hi {user['full_name']},\n\nClick the link below to reset your password (valid for 1 hour):\n{reset_url}\n",
                )
            except Exception:
                sent = False

        res = {"message": "Password reset link sent to your email." if sent else "Password reset token generated. Enter your new password below."}
        if not sent:
            res["reset_token"] = token
            res["reset_url"] = reset_url
        return jsonify(res)
    finally:
        conn.close()


@app.route("/api/auth/reset-password", methods=["POST"])
def reset_password():
    data = request.get_json(silent=True) or {}
    token = (data.get("token") or "").strip()
    new_password = data.get("new_password") or ""
    if not token or len(new_password) < 6:
        return jsonify({"error": "Valid reset token and password (min 6 characters) are required."}), 400

    try:
        payload = _get_reset_serializer().loads(token, max_age=3600)
    except SignatureExpired:
        return jsonify({"error": "Reset link has expired. Please request a new one."}), 400
    except BadSignature:
        return jsonify({"error": "Invalid reset token."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s AND email = %s",
                (generate_password_hash(new_password), payload["uid"], payload["email"]),
            )
        conn.commit()
        return jsonify({"message": "Password updated successfully. You can now login."})
    finally:
        conn.close()


@app.route("/api/auth/me", methods=["GET"])
@login_required
def get_me():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, full_name, business_name, email, phone, business_address,
                       gst_number, invoice_prefix, default_payment_terms, currency, currency_symbol, logo_data, created_at
                FROM users WHERE id = %s
                """,
                (session["user_id"],),
            )
            user = cur.fetchone()
            if not user:
                session.clear()
                return jsonify({"error": "User not found"}), 401
            return jsonify({"user": _serialize(user)})
    finally:
        conn.close()


@app.route("/api/auth/profile", methods=["PUT"])
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET full_name = %s,
                    business_name = %s,
                    phone = %s,
                    business_address = %s,
                    gst_number = %s,
                    invoice_prefix = %s,
                    default_payment_terms = %s,
                    currency = %s,
                    currency_symbol = %s,
                    logo_data = %s
                WHERE id = %s
                """,
                (
                    (data.get("full_name") or "").strip(),
                    (data.get("business_name") or "").strip(),
                    (data.get("phone") or "").strip(),
                    (data.get("business_address") or "").strip(),
                    (data.get("gst_number") or "").strip(),
                    (data.get("invoice_prefix") or "INV-").strip(),
                    (data.get("default_payment_terms") or "Net 15").strip(),
                    (data.get("currency") or "INR").strip(),
                    (data.get("currency_symbol") or "₹").strip(),
                    (data.get("logo_data") or "").strip(),
                    session["user_id"],
                ),
            )
        conn.commit()
        return jsonify({"message": "Business profile updated."})
    finally:
        conn.close()


# -------------------- Dashboard --------------------


@app.route("/api/dashboard", methods=["GET"])
@login_required
def dashboard():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _refresh_overdue_invoices(cur, uid)
            conn.commit()

            cur.execute(
                """
                SELECT
                    COALESCE(SUM(paid_amount), 0) AS total_received,
                    COALESCE(SUM(total_amount), 0) AS total_billed,
                    COUNT(*) AS total_invoices,
                    SUM(CASE WHEN status = 'Paid' THEN 1 ELSE 0 END) AS paid_invoices,
                    SUM(CASE WHEN status IN ('Sent', 'Partially Paid', 'Overdue') THEN 1 ELSE 0 END) AS unpaid_invoices,
                    SUM(CASE WHEN status = 'Overdue' THEN 1 ELSE 0 END) AS overdue_invoices,
                    COALESCE(SUM(CASE WHEN status IN ('Sent', 'Partially Paid', 'Overdue') THEN (total_amount - paid_amount) ELSE 0 END), 0) AS outstanding_amount
                FROM invoices
                WHERE user_id = %s
                """,
                (uid,),
            )
            summary = cur.fetchone()

            cur.execute(
                """
                SELECT TO_CHAR(invoice_date, 'YYYY-MM') AS month_key,
                       TO_CHAR(invoice_date, 'Mon YYYY') AS month_label,
                       COALESCE(SUM(total_amount), 0) AS billed,
                       COALESCE(SUM(paid_amount), 0) AS received
                FROM invoices
                WHERE user_id = %s
                GROUP BY month_key, month_label
                ORDER BY month_key ASC
                LIMIT 6
                """,
                (uid,),
            )
            monthly = cur.fetchall()

            cur.execute(
                """
                SELECT status, COUNT(*) AS count, COALESCE(SUM(total_amount), 0) AS amount
                FROM invoices
                WHERE user_id = %s
                GROUP BY status
                """,
                (uid,),
            )
            status_breakdown = cur.fetchall()

            cur.execute(
                """
                SELECT i.id, i.invoice_number, i.invoice_date, i.due_date, i.total_amount, i.paid_amount, i.status,
                       c.name AS customer_name, c.business_name AS customer_business
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.user_id = %s
                ORDER BY i.created_at DESC
                LIMIT 6
                """,
                (uid,),
            )
            recent_invoices = cur.fetchall()

            cur.execute(
                """
                SELECT p.id, p.payment_date, p.amount, p.payment_method, p.reference_number,
                       i.invoice_number, c.name AS customer_name, c.business_name AS customer_business
                FROM payments p
                JOIN invoices i ON i.id = p.invoice_id
                JOIN customers c ON c.id = i.customer_id
                WHERE p.user_id = %s
                ORDER BY p.payment_date DESC, p.created_at DESC
                LIMIT 5
                """,
                (uid,),
            )
            recent_payments = cur.fetchall()

            return jsonify(
                _serialize(
                    {
                        "summary": summary,
                        "monthly": monthly,
                        "status_breakdown": status_breakdown,
                        "recent_invoices": recent_invoices,
                        "recent_payments": recent_payments,
                    }
                )
            )
    finally:
        conn.close()


# -------------------- Customers --------------------


@app.route("/api/customers", methods=["GET"])
@login_required
def list_customers():
    uid = session["user_id"]
    search = (request.args.get("search") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT c.*,
                       COUNT(i.id) AS invoice_count,
                       COALESCE(SUM(i.total_amount), 0) AS total_billed,
                       COALESCE(SUM(i.total_amount - i.paid_amount), 0) AS outstanding_balance
                FROM customers c
                LEFT JOIN invoices i ON i.customer_id = c.id AND i.status != 'Draft'
                WHERE c.user_id = %s
            """
            params = [uid]
            if status in ("Active", "Archived"):
                sql += " AND c.status = %s"
                params.append(status)
            if search:
                like = f"%{search}%"
                sql += " AND (c.name LIKE %s OR c.business_name LIKE %s OR c.email LIKE %s OR c.phone LIKE %s)"
                params.extend([like, like, like, like])
            sql += " GROUP BY c.id ORDER BY c.created_at DESC"
            cur.execute(sql, params)
            return jsonify({"customers": _serialize(cur.fetchall())})
    finally:
        conn.close()


def _auto_send_customer_welcome_email_async(cid, uid, customer_name, customer_email):
    def _worker():
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT business_name FROM users WHERE id = %s", (uid,))
                user = cur.fetchone()
            if not user:
                return
            biz_name = user.get("business_name") or "ZYRA Invoice"
            subject = f"Welcome! Added as a customer by {biz_name}"
            body = (
                f"Dear {customer_name},\n\n"
                f"You have been added as a customer by {biz_name} on ZYRA Invoice.\n"
                f"You will receive your invoices and billing updates at this email address ({customer_email}).\n\n"
                f"Thank you,\n{biz_name}"
            )
            _send_smtp_email(customer_email, subject, body)
        except Exception as exc:
            print(f"Auto-email skipped/failed for customer {cid}: {exc}")
        finally:
            conn.close()

    threading.Thread(target=_worker, daemon=True).start()


@app.route("/api/customers", methods=["POST"])
@login_required
def create_customer():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Customer name is required."}), 400

    email = (data.get("email") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO customers (user_id, name, business_name, email, phone, billing_address, gst_number, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'Active')
                RETURNING id
                """,
                (
                    uid,
                    name,
                    (data.get("business_name") or "").strip(),
                    email,
                    (data.get("phone") or "").strip(),
                    (data.get("billing_address") or "").strip(),
                    (data.get("gst_number") or "").strip(),
                ),
            )
            cid = cur.fetchone()["id"]
        conn.commit()
        if email and _is_email_configured():
            _auto_send_customer_welcome_email_async(cid, uid, name, email)
        return jsonify({"id": cid, "message": "Customer added."}), 201
    finally:
        conn.close()


@app.route("/api/customers/<int:cid>", methods=["PUT"])
@login_required
def update_customer(cid):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Customer name is required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE customers
                SET name = %s, business_name = %s, email = %s, phone = %s, billing_address = %s, gst_number = %s
                WHERE id = %s AND user_id = %s
                """,
                (
                    name,
                    (data.get("business_name") or "").strip(),
                    (data.get("email") or "").strip(),
                    (data.get("phone") or "").strip(),
                    (data.get("billing_address") or "").strip(),
                    (data.get("gst_number") or "").strip(),
                    cid,
                    uid,
                ),
            )
        conn.commit()
        return jsonify({"message": "Customer updated."})
    finally:
        conn.close()


@app.route("/api/customers/<int:cid>/archive", methods=["PATCH"])
@login_required
def toggle_archive_customer(cid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM customers WHERE id = %s AND user_id = %s", (cid, uid))
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "Customer not found."}), 404
            new_status = "Archived" if row["status"] == "Active" else "Active"
            cur.execute("UPDATE customers SET status = %s WHERE id = %s AND user_id = %s", (new_status, cid, uid))
        conn.commit()
        return jsonify({"status": new_status})
    finally:
        conn.close()


@app.route("/api/customers/<int:cid>/invoices", methods=["GET"])
@login_required
def customer_invoices(cid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, invoice_number, invoice_date, due_date, total_amount, paid_amount, status
                FROM invoices
                WHERE user_id = %s AND customer_id = %s
                ORDER BY invoice_date DESC
                """,
                (uid, cid),
            )
            return jsonify({"invoices": _serialize(cur.fetchall())})
    finally:
        conn.close()


# -------------------- Products & Services --------------------


@app.route("/api/products", methods=["GET"])
@login_required
def list_products():
    uid = session["user_id"]
    search = (request.args.get("search") or "").strip()
    status = (request.args.get("status") or "").strip()
    item_type = (request.args.get("item_type") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = "SELECT * FROM products WHERE user_id = %s"
            params = [uid]
            if status in ("Active", "Archived"):
                sql += " AND status = %s"
                params.append(status)
            if item_type in ("Service", "Product"):
                sql += " AND item_type = %s"
                params.append(item_type)
            if search:
                like = f"%{search}%"
                sql += " AND (name ILIKE %s OR item_code ILIKE %s OR hsn_sac ILIKE %s OR description ILIKE %s)"
                params.extend([like, like, like, like])
            sql += " ORDER BY created_at DESC"
            cur.execute(sql, params)
            return jsonify({"products": _serialize(cur.fetchall())})
    finally:
        conn.close()


@app.route("/api/products", methods=["POST"])
@login_required
def create_product():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Product or service name is required."}), 400

    item_type = data.get("item_type") if data.get("item_type") in ("Service", "Product") else "Service"
    raw_stock = data.get("stock_qty")
    stock_qty = float(raw_stock) if raw_stock not in (None, "") else None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO products (user_id, name, item_type, item_code, hsn_sac, description, unit_price, unit_of_measure, tax_rate, stock_qty, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Active')
                RETURNING id
                """,
                (
                    uid,
                    name,
                    item_type,
                    (data.get("item_code") or "").strip(),
                    (data.get("hsn_sac") or "").strip(),
                    (data.get("description") or "").strip(),
                    float(data.get("unit_price") or 0),
                    (data.get("unit_of_measure") or "Unit").strip(),
                    float(data.get("tax_rate") or 0),
                    stock_qty,
                ),
            )
            pid = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"id": pid, "message": "Product/Service added."}), 201
    finally:
        conn.close()


@app.route("/api/products/<int:pid>", methods=["PUT"])
@login_required
def update_product(pid):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Product or service name is required."}), 400

    item_type = data.get("item_type") if data.get("item_type") in ("Service", "Product") else "Service"
    raw_stock = data.get("stock_qty")
    stock_qty = float(raw_stock) if raw_stock not in (None, "") else None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE products
                SET name = %s, item_type = %s, item_code = %s, hsn_sac = %s, description = %s,
                    unit_price = %s, unit_of_measure = %s, tax_rate = %s, stock_qty = %s
                WHERE id = %s AND user_id = %s
                """,
                (
                    name,
                    item_type,
                    (data.get("item_code") or "").strip(),
                    (data.get("hsn_sac") or "").strip(),
                    (data.get("description") or "").strip(),
                    float(data.get("unit_price") or 0),
                    (data.get("unit_of_measure") or "Unit").strip(),
                    float(data.get("tax_rate") or 0),
                    stock_qty,
                    pid,
                    uid,
                ),
            )
        conn.commit()
        return jsonify({"message": "Product/Service updated."})
    finally:
        conn.close()


@app.route("/api/products/<int:pid>/archive", methods=["PATCH"])
@login_required
def toggle_archive_product(pid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM products WHERE id = %s AND user_id = %s", (pid, uid))
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "Product not found."}), 404
            new_status = "Archived" if row["status"] == "Active" else "Active"
            cur.execute("UPDATE products SET status = %s WHERE id = %s AND user_id = %s", (new_status, pid, uid))
        conn.commit()
        return jsonify({"status": new_status})
    finally:
        conn.close()


@app.route("/api/products/<int:pid>", methods=["DELETE"])
@login_required
def delete_product(pid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM products WHERE id = %s AND user_id = %s", (pid, uid))
            if cur.rowcount == 0:
                return jsonify({"error": "Product not found."}), 404
        conn.commit()
        return jsonify({"message": "Product/Service deleted."})
    finally:
        conn.close()


@app.route("/api/products/export", methods=["GET"])
@login_required
def export_products_csv():
    uid = session["user_id"]
    conn = get_connection()
    try:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Name", "Type", "Code", "HSN/SAC", "Unit Price", "Unit", "Tax %", "Stock Qty", "Status", "Description"])
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM products WHERE user_id = %s ORDER BY created_at DESC", (uid,))
            for r in cur.fetchall():
                writer.writerow([
                    r["name"],
                    r.get("item_type") or "Service",
                    r["item_code"],
                    r.get("hsn_sac") or "",
                    r["unit_price"],
                    r["unit_of_measure"],
                    r["tax_rate"],
                    "" if r.get("stock_qty") is None else r["stock_qty"],
                    r["status"],
                    r["description"],
                ])
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=zyra-products.csv"},
        )
    finally:
        conn.close()


# -------------------- Invoices --------------------


def _generate_next_invoice_number(cur, uid):
    cur.execute("SELECT invoice_prefix FROM users WHERE id = %s", (uid,))
    prefix = (cur.fetchone() or {}).get("invoice_prefix") or "INV-"
    cur.execute("SELECT invoice_number FROM invoices WHERE user_id = %s", (uid,))
    existing = {r["invoice_number"] for r in cur.fetchall()}
    max_num = 1000
    for num_str in existing:
        if num_str and num_str.startswith(prefix):
            tail = num_str[len(prefix):]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
    candidate = max_num + 1
    while f"{prefix}{candidate}" in existing:
        candidate += 1
    return f"{prefix}{candidate}"


def _generate_next_quote_number(cur, uid):
    prefix = "QT-"
    cur.execute("SELECT quote_number FROM quotes WHERE user_id = %s", (uid,))
    existing = {r["quote_number"] for r in cur.fetchall()}
    max_num = 1000
    for num_str in existing:
        if num_str and num_str.startswith(prefix):
            tail = num_str[len(prefix):]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
    candidate = max_num + 1
    while f"{prefix}{candidate}" in existing:
        candidate += 1
    return f"{prefix}{candidate}"


@app.route("/api/invoices/next-number", methods=["GET"])
@login_required
def next_invoice_number():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            return jsonify({"invoice_number": _generate_next_invoice_number(cur, uid)})
    finally:
        conn.close()


@app.route("/api/invoices", methods=["GET"])
@login_required
def list_invoices():
    uid = session["user_id"]
    search = (request.args.get("search") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _refresh_overdue_invoices(cur, uid)
            conn.commit()

            sql = """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business, c.email AS customer_email
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.user_id = %s
            """
            params = [uid]
            if status in ("Draft", "Sent", "Paid", "Partially Paid", "Overdue"):
                sql += " AND i.status = %s"
                params.append(status)
            if search:
                like = f"%{search}%"
                sql += " AND (i.invoice_number LIKE %s OR c.name LIKE %s OR c.business_name LIKE %s)"
                params.extend([like, like, like])
            sql += " ORDER BY i.invoice_date DESC, i.id DESC"
            cur.execute(sql, params)
            return jsonify({"invoices": _serialize(cur.fetchall())})
    finally:
        conn.close()


def _compute_invoice_totals(items, discount_amount):
    subtotal = 0.0
    tax_amount = 0.0
    clean_items = []
    for item in items:
        desc = (item.get("description") or "").strip()
        if not desc:
            continue
        qty = max(0.0, float(item.get("quantity") or 1))
        price = max(0.0, float(item.get("unit_price") or 0))
        tax_rate = max(0.0, float(item.get("tax_rate") or 0))
        base = qty * price
        line_tax = round(base * (tax_rate / 100.0), 2)
        line_total = round(base + line_tax, 2)
        subtotal += base
        tax_amount += line_tax
        clean_items.append(
            {
                "product_id": item.get("product_id") or None,
                "description": desc,
                "quantity": qty,
                "unit_price": price,
                "tax_rate": tax_rate,
                "line_total": line_total,
            }
        )
    subtotal = round(subtotal, 2)
    tax_amount = round(tax_amount, 2)
    discount = max(0.0, min(float(discount_amount or 0), subtotal))
    total = round(max(0.0, subtotal - discount + tax_amount), 2)
    return clean_items, subtotal, discount, tax_amount, total


@app.route("/api/invoices", methods=["POST"])
@login_required
def create_invoice():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    customer_id = data.get("customer_id")
    invoice_number = (data.get("invoice_number") or "").strip()
    invoice_date = data.get("invoice_date") or date.today().isoformat()
    due_date = data.get("due_date") or invoice_date
    items = data.get("items") or []
    status = data.get("status") if data.get("status") in ("Draft", "Sent") else "Sent"

    if not customer_id or not invoice_number or not items:
        return jsonify({"error": "Customer, invoice number, and at least one line item are required."}), 400

    clean_items, subtotal, discount, tax_amount, total = _compute_invoice_totals(items, data.get("discount_amount", 0))
    if not clean_items:
        return jsonify({"error": "At least one valid line item is required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM customers WHERE id = %s AND user_id = %s", (customer_id, uid))
            if not cur.fetchone():
                return jsonify({"error": "Invalid customer."}), 400

            cur.execute(
                """
                INSERT INTO invoices (
                    user_id, customer_id, invoice_number, invoice_date, due_date,
                    payment_terms, subtotal, discount_amount, tax_amount, total_amount,
                    paid_amount, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0.00, %s, %s)
                RETURNING id
                """,
                (
                    uid,
                    customer_id,
                    invoice_number,
                    invoice_date,
                    due_date,
                    (data.get("payment_terms") or "Net 15").strip(),
                    subtotal,
                    discount,
                    tax_amount,
                    total,
                    status,
                    (data.get("notes") or "").strip(),
                ),
            )
            inv_id = cur.fetchone()["id"]

            for it in clean_items:
                cur.execute(
                    """
                    INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (inv_id, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
        conn.commit()
        if status == "Sent" and _is_email_configured():
            _auto_send_invoice_email_async(inv_id, uid, request.host_url.rstrip("/"))
        return jsonify({"id": inv_id, "message": "Invoice created."}), 201
    except Exception as exc:
        conn.rollback()
        if "uniq_user_invoice_number" in str(exc):
            return jsonify({"error": f"Invoice number '{invoice_number}' already exists."}), 409
        raise
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>", methods=["GET"])
@login_required
def get_invoice(inv_id):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.id = %s AND i.user_id = %s
                """,
                (inv_id, uid),
            )
            invoice = cur.fetchone()
            if not invoice:
                return jsonify({"error": "Invoice not found."}), 404

            cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (inv_id,))
            items = cur.fetchall()

            cur.execute("SELECT * FROM payments WHERE invoice_id = %s ORDER BY payment_date DESC", (inv_id,))
            payments = cur.fetchall()

            return jsonify({"invoice": _serialize(invoice), "items": _serialize(items), "payments": _serialize(payments)})
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>", methods=["PUT"])
@login_required
def update_invoice(inv_id):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    items = data.get("items") or []
    clean_items, subtotal, discount, tax_amount, total = _compute_invoice_totals(items, data.get("discount_amount", 0))
    if not clean_items:
        return jsonify({"error": "At least one valid line item is required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM invoices WHERE id = %s AND user_id = %s", (inv_id, uid))
            if not cur.fetchone():
                return jsonify({"error": "Invoice not found."}), 404

            cur.execute(
                """
                UPDATE invoices
                SET customer_id = %s, invoice_number = %s, invoice_date = %s, due_date = %s,
                    payment_terms = %s, subtotal = %s, discount_amount = %s, tax_amount = %s,
                    total_amount = %s, notes = %s
                WHERE id = %s AND user_id = %s
                """,
                (
                    data.get("customer_id"),
                    (data.get("invoice_number") or "").strip(),
                    data.get("invoice_date"),
                    data.get("due_date"),
                    (data.get("payment_terms") or "Net 15").strip(),
                    subtotal,
                    discount,
                    tax_amount,
                    total,
                    (data.get("notes") or "").strip(),
                    inv_id,
                    uid,
                ),
            )
            cur.execute("DELETE FROM invoice_items WHERE invoice_id = %s", (inv_id,))
            for it in clean_items:
                cur.execute(
                    """
                    INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (inv_id, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )

            if data.get("status") in ("Draft", "Sent"):
                cur.execute("UPDATE invoices SET status = %s WHERE id = %s", (data["status"], inv_id))
            _recalculate_invoice_payment_status(cur, inv_id)
        conn.commit()
        return jsonify({"message": "Invoice updated."})
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/status", methods=["PATCH"])
@login_required
def update_invoice_status(inv_id):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    status = data.get("status")
    if status not in ("Draft", "Sent", "Paid", "Partially Paid", "Overdue"):
        return jsonify({"error": "Invalid status."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE invoices SET status = %s WHERE id = %s AND user_id = %s", (status, inv_id, uid))
        conn.commit()
        return jsonify({"message": "Invoice status updated."})
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>", methods=["DELETE"])
@login_required
def delete_invoice(inv_id):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM invoices WHERE id = %s AND user_id = %s", (inv_id, uid))
        conn.commit()
        return jsonify({"message": "Invoice deleted."})
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/pdf", methods=["GET"])
@login_required
def download_invoice_pdf(inv_id):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.id = %s AND i.user_id = %s
                """,
                (inv_id, uid),
            )
            invoice = cur.fetchone()
            if not invoice:
                return jsonify({"error": "Invoice not found."}), 404

            cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (inv_id,))
            items = cur.fetchall()

            cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
            user = cur.fetchone()

        pdf_buffer = generate_invoice_pdf(_serialize(invoice), _serialize(items), _serialize(user))
        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{invoice['invoice_number']}.pdf",
        )
    finally:
        conn.close()


def _ensure_invoice_share_token(cur, inv_id):
    cur.execute("SELECT share_token FROM invoices WHERE id = %s", (inv_id,))
    row = cur.fetchone()
    if row and row.get("share_token"):
        return row["share_token"]
    token = secrets.token_urlsafe(18)
    cur.execute("UPDATE invoices SET share_token = %s WHERE id = %s", (token, inv_id))
    return token


def _auto_send_invoice_email_async(inv_id, uid, base_url):
    def _worker():
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                           c.email AS customer_email, c.phone AS customer_phone,
                           c.billing_address AS customer_address, c.gst_number AS customer_gst
                    FROM invoices i
                    JOIN customers c ON c.id = i.customer_id
                    WHERE i.id = %s AND i.user_id = %s
                    """,
                    (inv_id, uid),
                )
                invoice = cur.fetchone()
                if not invoice or not (invoice.get("customer_email") or "").strip():
                    return
                token = _ensure_invoice_share_token(cur, inv_id)
                cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (inv_id,))
                items = cur.fetchall()
                cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
                user = cur.fetchone()
            conn.commit()

            sym = user.get("currency_symbol") or "₹"
            share_url = f"{base_url}/invoice/{token}"
            subject = f"Invoice #{invoice['invoice_number']} from {user['business_name']}"
            body = (
                f"Dear {invoice['customer_name']},\n\n"
                f"Please find attached invoice #{invoice['invoice_number']} for {sym}{float(invoice['total_amount']):,.2f} "
                f"(Due Date: {invoice['due_date']}).\n\n"
                f"View online: {share_url}\n\n"
                f"Thank you,\n{user['business_name']}"
            )
            pdf_buf = generate_invoice_pdf(_serialize(invoice), _serialize(items), _serialize(user))
            _send_smtp_email(
                invoice["customer_email"].strip(),
                subject,
                body,
                pdf_buf.getvalue(),
                f"{invoice['invoice_number']}.pdf",
            )
        except Exception as exc:
            print(f"Auto-email skipped/failed for invoice {inv_id}: {exc}")
        finally:
            conn.close()

    threading.Thread(target=_worker, daemon=True).start()


@app.route("/api/invoices/<int:inv_id>/share", methods=["POST"])
@login_required
def share_invoice(inv_id):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       u.business_name, u.currency_symbol
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                JOIN users u ON u.id = i.user_id
                WHERE i.id = %s AND i.user_id = %s
                """,
                (inv_id, uid),
            )
            inv = cur.fetchone()
            if not inv:
                return jsonify({"error": "Invoice not found."}), 404
            token = _ensure_invoice_share_token(cur, inv_id)
        conn.commit()

        share_url = f"{request.host_url.rstrip('/')}/invoice/{token}"
        sym = inv.get("currency_symbol") or "₹"
        msg = (
            f"Hello {inv['customer_name']},\n\n"
            f"Here is your invoice #{inv['invoice_number']} from {inv['business_name']} "
            f"for {sym}{float(inv['total_amount']):,.2f} (Due: {inv['due_date']}).\n\n"
            f"View & Download PDF: {share_url}"
        )
        subj = f"Invoice #{inv['invoice_number']} from {inv['business_name']}"
        return jsonify({
            "share_url": share_url,
            "customer_email": inv.get("customer_email") or "",
            "whatsapp_url": f"https://wa.me/?text={quote(msg)}",
            "mailto_url": f"mailto:{quote(inv.get('customer_email') or '')}?subject={quote(subj)}&body={quote(msg)}",
        })
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/send-email", methods=["POST"])
@login_required
def send_invoice_email(inv_id):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    to_email = (data.get("to_email") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.id = %s AND i.user_id = %s
                """,
                (inv_id, uid),
            )
            invoice = cur.fetchone()
            if not invoice:
                return jsonify({"error": "Invoice not found."}), 404
            to_email = to_email or (invoice.get("customer_email") or "").strip()
            if not to_email:
                return jsonify({"error": "Customer email address is required."}), 400

            token = _ensure_invoice_share_token(cur, inv_id)
            cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (inv_id,))
            items = cur.fetchall()
            cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
            user = cur.fetchone()
        conn.commit()

        share_url = f"{request.host_url.rstrip('/')}/invoice/{token}"
        sym = user.get("currency_symbol") or "₹"
        subject = f"Invoice #{invoice['invoice_number']} from {user['business_name']}"
        body = (
            f"Dear {invoice['customer_name']},\n\n"
            f"Please find attached invoice #{invoice['invoice_number']} for {sym}{float(invoice['total_amount']):,.2f} "
            f"(Due Date: {invoice['due_date']}).\n\n"
            f"View online: {share_url}\n\n"
            f"Thank you,\n{user['business_name']}"
        )

        if _is_email_configured():
            pdf_buf = generate_invoice_pdf(_serialize(invoice), _serialize(items), _serialize(user))
            try:
                _send_smtp_email(to_email, subject, body, pdf_buf.getvalue(), f"{invoice['invoice_number']}.pdf")
            except Exception as exc:
                return jsonify({"error": f"Failed to send email: {exc}"}), 502
            return jsonify({"mode": "smtp", "message": f"Invoice emailed to {to_email}."})

        return jsonify({
            "mode": "mailto",
            "mailto_url": f"mailto:{quote(to_email)}?subject={quote(subject)}&body={quote(body)}",
            "message": "Opening your email app with the invoice link.",
        })
    finally:
        conn.close()


@app.route("/api/public/invoice/<token>", methods=["GET"])
def get_public_invoice(token):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst,
                       u.business_name AS biz_name, u.business_address AS biz_address,
                       u.email AS biz_email, u.phone AS biz_phone,
                       u.gst_number AS biz_gst, u.currency_symbol AS biz_currency_symbol,
                       u.logo_data AS biz_logo_data
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                JOIN users u ON u.id = i.user_id
                WHERE i.share_token = %s
                """,
                (token,),
            )
            invoice = cur.fetchone()
            if not invoice:
                return jsonify({"error": "Invoice link not found or expired."}), 404
            cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (invoice["id"],))
            items = cur.fetchall()
            cur.execute("SELECT * FROM invoice_proofs WHERE invoice_id = %s ORDER BY id ASC", (invoice["id"],))
            proofs = cur.fetchall()
            cur.execute("SELECT * FROM invoice_negotiations WHERE invoice_id = %s ORDER BY id DESC", (invoice["id"],))
            negotiations = cur.fetchall()
        return jsonify(_serialize({"invoice": invoice, "items": items, "proofs": proofs, "negotiations": negotiations}))
    finally:
        conn.close()


@app.route("/api/public/invoice/<token>/proofs/<int:proof_id>/verify", methods=["POST"])
def verify_public_invoice_proof(token, proof_id):
    data = request.get_json(silent=True) or {}
    verified_by = (data.get("verified_by") or "").strip()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.id, c.name AS customer_name
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.share_token = %s
                """,
                (token,),
            )
            inv = cur.fetchone()
            if not inv:
                return jsonify({"error": "Invoice link not found."}), 404
            signer = verified_by or inv["customer_name"] or "Customer"
            cur.execute(
                """
                UPDATE invoice_proofs
                SET customer_verified = 1, verified_by = %s, verified_at = CURRENT_TIMESTAMP
                WHERE id = %s AND invoice_id = %s
                RETURNING id
                """,
                (signer, proof_id, inv["id"]),
            )
            if not cur.fetchone():
                return jsonify({"error": "Proof item not found."}), 404
        conn.commit()
        return jsonify({"message": f"Work verified & signed off by {signer}."})
    finally:
        conn.close()


@app.route("/api/public/invoice/<token>/negotiate", methods=["POST"])
def submit_public_negotiation(token):
    data = request.get_json(silent=True) or {}
    proposal_type = data.get("proposal_type") or "Item Clarification"
    if proposal_type not in ("Due Date Change", "Installment Plan", "Item Clarification"):
        proposal_type = "Item Clarification"
    proposed_due_date = (data.get("proposed_due_date") or "").strip() or None
    proposed_amount = data.get("proposed_amount")
    if proposed_amount in ("", None):
        proposed_amount = None
    else:
        proposed_amount = max(0.0, float(proposed_amount))
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Please enter a message or proposal details."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, user_id FROM invoices WHERE share_token = %s", (token,))
            inv = cur.fetchone()
            if not inv:
                return jsonify({"error": "Invoice link not found."}), 404
            cur.execute(
                """
                INSERT INTO invoice_negotiations (
                    invoice_id, user_id, sender_role, proposal_type, proposed_due_date, proposed_amount, message, status
                ) VALUES (%s, %s, 'Customer', %s, %s, %s, %s, 'Pending')
                RETURNING id
                """,
                (inv["id"], inv["user_id"], proposal_type, proposed_due_date, proposed_amount, message),
            )
            nid = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"id": nid, "message": "Your request has been sent to the business owner."}), 201
    finally:
        conn.close()


@app.route("/invoice/<token>/pdf", methods=["GET"])
def download_public_invoice_pdf(token):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT i.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                WHERE i.share_token = %s
                """,
                (token,),
            )
            invoice = cur.fetchone()
            if not invoice:
                return "Invoice not found.", 404
            cur.execute("SELECT * FROM invoice_items WHERE invoice_id = %s ORDER BY id ASC", (invoice["id"],))
            items = cur.fetchall()
            cur.execute("SELECT * FROM users WHERE id = %s", (invoice["user_id"],))
            user = cur.fetchone()
        pdf_buffer = generate_invoice_pdf(_serialize(invoice), _serialize(items), _serialize(user))
        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{invoice['invoice_number']}.pdf",
        )
    finally:
        conn.close()


# -------------------- Payments --------------------


@app.route("/api/payments", methods=["GET"])
@login_required
def list_payments():
    uid = session["user_id"]
    method = (request.args.get("method") or "").strip()
    search = (request.args.get("search") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT p.*, i.invoice_number, i.total_amount AS invoice_total, i.status AS invoice_status,
                       c.name AS customer_name, c.business_name AS customer_business
                FROM payments p
                JOIN invoices i ON i.id = p.invoice_id
                JOIN customers c ON c.id = i.customer_id
                WHERE p.user_id = %s
            """
            params = [uid]
            if method:
                sql += " AND p.payment_method = %s"
                params.append(method)
            if search:
                like = f"%{search}%"
                sql += " AND (i.invoice_number LIKE %s OR c.name LIKE %s OR c.business_name LIKE %s OR p.reference_number LIKE %s)"
                params.extend([like, like, like, like])
            sql += " ORDER BY p.payment_date DESC, p.id DESC"
            cur.execute(sql, params)
            return jsonify({"payments": _serialize(cur.fetchall())})
    finally:
        conn.close()


@app.route("/api/payments", methods=["POST"])
@login_required
def record_payment():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    invoice_id = data.get("invoice_id")
    amount = float(data.get("amount") or 0)
    payment_date = data.get("payment_date") or date.today().isoformat()
    payment_method = data.get("payment_method") or "Bank Transfer"

    if not invoice_id or amount <= 0:
        return jsonify({"error": "Valid invoice and positive payment amount are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, total_amount, paid_amount FROM invoices WHERE id = %s AND user_id = %s", (invoice_id, uid))
            inv = cur.fetchone()
            if not inv:
                return jsonify({"error": "Invoice not found."}), 404

            cur.execute(
                """
                INSERT INTO payments (user_id, invoice_id, payment_date, amount, payment_method, reference_number, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    uid,
                    invoice_id,
                    payment_date,
                    round(amount, 2),
                    payment_method,
                    (data.get("reference_number") or "").strip(),
                    (data.get("notes") or "").strip(),
                ),
            )
            pid = cur.fetchone()["id"]
            _recalculate_invoice_payment_status(cur, invoice_id)
        conn.commit()
        return jsonify({"id": pid, "message": "Payment recorded."}), 201
    finally:
        conn.close()


@app.route("/api/payments/<int:pid>", methods=["DELETE"])
@login_required
def delete_payment(pid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT invoice_id FROM payments WHERE id = %s AND user_id = %s", (pid, uid))
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "Payment not found."}), 404
            inv_id = row["invoice_id"]
            cur.execute("DELETE FROM payments WHERE id = %s AND user_id = %s", (pid, uid))
            _recalculate_invoice_payment_status(cur, inv_id)
        conn.commit()
        return jsonify({"message": "Payment deleted."})
    finally:
        conn.close()


# -------------------- Quotes / Estimates --------------------


@app.route("/api/quotes/next-number", methods=["GET"])
@login_required
def next_quote_number():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            return jsonify({"quote_number": _generate_next_quote_number(cur, uid)})
    finally:
        conn.close()


@app.route("/api/quotes", methods=["GET"])
@login_required
def list_quotes():
    uid = session["user_id"]
    search = (request.args.get("search") or "").strip()
    status = (request.args.get("status") or "").strip()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT q.*, c.name AS customer_name, c.business_name AS customer_business
                FROM quotes q
                JOIN customers c ON c.id = q.customer_id
                WHERE q.user_id = %s
            """
            params = [uid]
            if status in ("Draft", "Sent", "Accepted", "Declined", "Invoiced"):
                sql += " AND q.status = %s"
                params.append(status)
            if search:
                like = f"%{search}%"
                sql += " AND (q.quote_number LIKE %s OR c.name LIKE %s OR c.business_name LIKE %s)"
                params.extend([like, like, like])
            sql += " ORDER BY q.quote_date DESC, q.id DESC"
            cur.execute(sql, params)
            return jsonify({"quotes": _serialize(cur.fetchall())})
    finally:
        conn.close()


def _auto_send_quote_email_async(qid, uid):
    def _worker():
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT q.*, c.name AS customer_name, c.business_name AS customer_business,
                           c.email AS customer_email, c.phone AS customer_phone,
                           c.billing_address AS customer_address, c.gst_number AS customer_gst
                    FROM quotes q
                    JOIN customers c ON c.id = q.customer_id
                    WHERE q.id = %s AND q.user_id = %s
                    """,
                    (qid, uid),
                )
                q = cur.fetchone()
                if not q or not (q.get("customer_email") or "").strip():
                    return
                cur.execute("SELECT * FROM quote_items WHERE quote_id = %s ORDER BY id ASC", (qid,))
                items = cur.fetchall()
                cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
                user = cur.fetchone()

            sym = user.get("currency_symbol") or "₹"
            subject = f"Quote #{q['quote_number']} from {user['business_name']}"
            body = (
                f"Dear {q['customer_name']},\n\n"
                f"Please find attached quote #{q['quote_number']} for {sym}{float(q['total_amount']):,.2f} "
                f"(Valid Until: {q['expiry_date']}).\n\n"
                f"Thank you,\n{user['business_name']}"
            )
            pdf_buf = generate_invoice_pdf(_serialize(q), _serialize(items), _serialize(user), doc_type="QUOTE")
            _send_smtp_email(
                q["customer_email"].strip(),
                subject,
                body,
                pdf_buf.getvalue(),
                f"{q['quote_number']}.pdf",
            )
        except Exception as exc:
            print(f"Auto-email skipped/failed for quote {qid}: {exc}")
        finally:
            conn.close()

    threading.Thread(target=_worker, daemon=True).start()


@app.route("/api/quotes", methods=["POST"])
@login_required
def create_quote():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    customer_id = data.get("customer_id")
    quote_number = (data.get("quote_number") or "").strip()
    quote_date = data.get("quote_date") or date.today().isoformat()
    expiry_date = data.get("expiry_date") or (date.today() + timedelta(days=30)).isoformat()
    status = data.get("status") if data.get("status") in ("Draft", "Sent", "Accepted", "Declined") else "Sent"
    clean_items, subtotal, discount, tax_amount, total = _compute_invoice_totals(
        data.get("items") or [], data.get("discount_amount", 0)
    )
    if not customer_id or not quote_number or not clean_items:
        return jsonify({"error": "Customer, quote number, and at least one item are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO quotes (user_id, customer_id, quote_number, quote_date, expiry_date,
                    subtotal, discount_amount, tax_amount, total_amount, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (uid, customer_id, quote_number, quote_date, expiry_date, subtotal, discount, tax_amount, total, status, (data.get("notes") or "").strip()),
            )
            qid = cur.fetchone()["id"]
            for it in clean_items:
                cur.execute(
                    """
                    INSERT INTO quote_items (quote_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (qid, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
        conn.commit()
        if status == "Sent" and _is_email_configured():
            _auto_send_quote_email_async(qid, uid)
        return jsonify({"id": qid, "message": "Quote created."}), 201
    finally:
        conn.close()


@app.route("/api/quotes/<int:qid>/status", methods=["PATCH"])
@login_required
def update_quote_status(qid):
    uid = session["user_id"]
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("Draft", "Sent", "Accepted", "Declined"):
        return jsonify({"error": "Invalid quote status."}), 400
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE quotes SET status = %s WHERE id = %s AND user_id = %s", (status, qid, uid))
        conn.commit()
        return jsonify({"message": "Quote status updated."})
    finally:
        conn.close()


@app.route("/api/quotes/<int:qid>/convert", methods=["POST"])
@login_required
def convert_quote_to_invoice(qid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM quotes WHERE id = %s AND user_id = %s", (qid, uid))
            q = cur.fetchone()
            if not q:
                return jsonify({"error": "Quote not found."}), 404
            if q["status"] == "Invoiced":
                return jsonify({"error": "Quote already converted to an invoice."}), 400

            cur.execute("SELECT * FROM quote_items WHERE quote_id = %s", (qid,))
            items = cur.fetchall()

            cur.execute("SELECT default_payment_terms FROM users WHERE id = %s", (uid,))
            u = cur.fetchone() or {}
            terms = u.get("default_payment_terms") or "Net 15"
            inv_num = _generate_next_invoice_number(cur, uid)

            today = date.today()
            cur.execute(
                """
                INSERT INTO invoices (
                    user_id, customer_id, invoice_number, invoice_date, due_date,
                    payment_terms, subtotal, discount_amount, tax_amount, total_amount,
                    paid_amount, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0.00, 'Sent', %s)
                RETURNING id
                """,
                (uid, q["customer_id"], inv_num, today, today + timedelta(days=15), terms, q["subtotal"], q["discount_amount"], q["tax_amount"], q["total_amount"], q["notes"]),
            )
            inv_id = cur.fetchone()["id"]
            for it in items:
                cur.execute(
                    """
                    INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (inv_id, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
            cur.execute("UPDATE quotes SET status = 'Invoiced', converted_invoice_id = %s WHERE id = %s", (inv_id, qid))
        conn.commit()
        if _is_email_configured():
            _auto_send_invoice_email_async(inv_id, uid, request.host_url.rstrip("/"))
        return jsonify({"invoice_id": inv_id, "invoice_number": inv_num, "message": f"Converted to {inv_num}."})
    finally:
        conn.close()


@app.route("/api/quotes/<int:qid>/pdf", methods=["GET"])
@login_required
def download_quote_pdf(qid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT q.*, c.name AS customer_name, c.business_name AS customer_business,
                       c.email AS customer_email, c.phone AS customer_phone,
                       c.billing_address AS customer_address, c.gst_number AS customer_gst
                FROM quotes q
                JOIN customers c ON c.id = q.customer_id
                WHERE q.id = %s AND q.user_id = %s
                """,
                (qid, uid),
            )
            q = cur.fetchone()
            if not q:
                return jsonify({"error": "Quote not found."}), 404
            cur.execute("SELECT * FROM quote_items WHERE quote_id = %s ORDER BY id ASC", (qid,))
            items = cur.fetchall()
            cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
            user = cur.fetchone()
        pdf_buf = generate_invoice_pdf(_serialize(q), _serialize(items), _serialize(user), doc_type="QUOTE")
        return send_file(pdf_buf, mimetype="application/pdf", as_attachment=True, download_name=f"{q['quote_number']}.pdf")
    finally:
        conn.close()


@app.route("/api/quotes/<int:qid>", methods=["DELETE"])
@login_required
def delete_quote(qid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM quotes WHERE id = %s AND user_id = %s", (qid, uid))
        conn.commit()
        return jsonify({"message": "Quote deleted."})
    finally:
        conn.close()


# -------------------- Recurring Invoices --------------------


def _advance_date(d, freq):
    if freq == "Weekly":
        return d + timedelta(days=7)
    if freq == "Quarterly":
        return d + timedelta(days=90)
    if freq == "Yearly":
        return d + timedelta(days=365)
    return d + timedelta(days=30)


@app.route("/api/recurring", methods=["GET"])
@login_required
def list_recurring():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.*, c.name AS customer_name, c.business_name AS customer_business
                FROM recurring_invoices r
                JOIN customers c ON c.id = r.customer_id
                WHERE r.user_id = %s
                ORDER BY r.next_invoice_date ASC
                """,
                (uid,),
            )
            return jsonify({"recurring": _serialize(cur.fetchall())})
    finally:
        conn.close()


@app.route("/api/recurring", methods=["POST"])
@login_required
def create_recurring():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    customer_id = data.get("customer_id")
    profile_name = (data.get("profile_name") or "").strip()
    frequency = data.get("frequency") if data.get("frequency") in ("Weekly", "Monthly", "Quarterly", "Yearly") else "Monthly"
    start_date = data.get("start_date") or date.today().isoformat()
    clean_items, subtotal, discount, tax_amount, total = _compute_invoice_totals(
        data.get("items") or [], data.get("discount_amount", 0)
    )
    if not customer_id or not profile_name or not clean_items:
        return jsonify({"error": "Profile name, customer, and at least one item are required."}), 400

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO recurring_invoices (
                    user_id, customer_id, profile_name, frequency, start_date, next_invoice_date,
                    payment_terms, subtotal, discount_amount, tax_amount, total_amount, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Active', %s)
                RETURNING id
                """,
                (uid, customer_id, profile_name, frequency, start_date, start_date, (data.get("payment_terms") or "Net 15").strip(), subtotal, discount, tax_amount, total, (data.get("notes") or "").strip()),
            )
            rid = cur.fetchone()["id"]
            for it in clean_items:
                cur.execute(
                    """
                    INSERT INTO recurring_invoice_items (recurring_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (rid, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
        conn.commit()
        return jsonify({"id": rid, "message": "Recurring profile created."}), 201
    finally:
        conn.close()


@app.route("/api/recurring/<int:rid>/toggle", methods=["PATCH"])
@login_required
def toggle_recurring(rid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM recurring_invoices WHERE id = %s AND user_id = %s", (rid, uid))
            row = cur.fetchone()
            if not row:
                return jsonify({"error": "Recurring profile not found."}), 404
            new_status = "Paused" if row["status"] == "Active" else "Active"
            cur.execute("UPDATE recurring_invoices SET status = %s WHERE id = %s", (new_status, rid))
        conn.commit()
        return jsonify({"status": new_status})
    finally:
        conn.close()


@app.route("/api/recurring/<int:rid>/generate", methods=["POST"])
@login_required
def generate_from_recurring(rid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM recurring_invoices WHERE id = %s AND user_id = %s", (rid, uid))
            r = cur.fetchone()
            if not r:
                return jsonify({"error": "Recurring profile not found."}), 404
            cur.execute("SELECT * FROM recurring_invoice_items WHERE recurring_id = %s", (rid,))
            items = cur.fetchall()

            inv_num = _generate_next_invoice_number(cur, uid)

            inv_date = date.today()
            cur.execute(
                """
                INSERT INTO invoices (
                    user_id, customer_id, invoice_number, invoice_date, due_date,
                    payment_terms, subtotal, discount_amount, tax_amount, total_amount,
                    paid_amount, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0.00, 'Sent', %s)
                RETURNING id
                """,
                (uid, r["customer_id"], inv_num, inv_date, inv_date + timedelta(days=15), r["payment_terms"], r["subtotal"], r["discount_amount"], r["tax_amount"], r["total_amount"], r["notes"]),
            )
            inv_id = cur.fetchone()["id"]
            for it in items:
                cur.execute(
                    """
                    INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (inv_id, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
            next_dt = _advance_date(r["next_invoice_date"], r["frequency"])
            cur.execute("UPDATE recurring_invoices SET next_invoice_date = %s WHERE id = %s", (next_dt, rid))
        conn.commit()
        if _is_email_configured():
            _auto_send_invoice_email_async(inv_id, uid, request.host_url.rstrip("/"))
        return jsonify({"invoice_id": inv_id, "invoice_number": inv_num, "message": f"Generated {inv_num}."})
    finally:
        conn.close()


@app.route("/api/recurring/<int:rid>", methods=["DELETE"])
@login_required
def delete_recurring(rid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM recurring_invoices WHERE id = %s AND user_id = %s", (rid, uid))
        conn.commit()
        return jsonify({"message": "Recurring profile deleted."})
    finally:
        conn.close()


# -------------------- Expenses --------------------


@app.route("/api/expenses", methods=["GET"])
@login_required
def list_expenses():
    uid = session["user_id"]
    category = (request.args.get("category") or "").strip()
    search = (request.args.get("search") or "").strip()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT e.*, c.name AS customer_name, c.business_name AS customer_business
                FROM expenses e
                LEFT JOIN customers c ON c.id = e.customer_id
                WHERE e.user_id = %s
            """
            params = [uid]
            if category:
                sql += " AND e.category = %s"
                params.append(category)
            if search:
                like = f"%{search}%"
                sql += " AND (e.vendor_name LIKE %s OR e.notes LIKE %s OR e.category LIKE %s)"
                params.extend([like, like, like])
            sql += " ORDER BY e.expense_date DESC, e.id DESC"
            cur.execute(sql, params)
            return jsonify({"expenses": _serialize(cur.fetchall())})
    finally:
        conn.close()


@app.route("/api/expenses", methods=["POST"])
@login_required
def create_expense():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    category = (data.get("category") or "").strip()
    amount = float(data.get("amount") or 0)
    if not category or amount <= 0:
        return jsonify({"error": "Category and positive amount are required."}), 400
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO expenses (user_id, customer_id, expense_date, category, vendor_name, amount, tax_amount, payment_method, reference_number, is_billable, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    uid,
                    data.get("customer_id") or None,
                    data.get("expense_date") or date.today().isoformat(),
                    category,
                    (data.get("vendor_name") or "").strip(),
                    round(amount, 2),
                    round(float(data.get("tax_amount") or 0), 2),
                    data.get("payment_method") or "Bank Transfer",
                    (data.get("reference_number") or "").strip(),
                    1 if data.get("is_billable") else 0,
                    (data.get("notes") or "").strip(),
                ),
            )
            eid = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"id": eid, "message": "Expense recorded."}), 201
    finally:
        conn.close()


@app.route("/api/expenses/<int:eid>", methods=["DELETE"])
@login_required
def delete_expense(eid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM expenses WHERE id = %s AND user_id = %s", (eid, uid))
        conn.commit()
        return jsonify({"message": "Expense deleted."})
    finally:
        conn.close()


# -------------------- Time Tracking --------------------


@app.route("/api/time-logs", methods=["GET"])
@login_required
def list_time_logs():
    uid = session["user_id"]
    status = (request.args.get("status") or "").strip()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT t.*, c.name AS customer_name, c.business_name AS customer_business
                FROM time_logs t
                JOIN customers c ON c.id = t.customer_id
                WHERE t.user_id = %s
            """
            params = [uid]
            if status in ("Unbilled", "Billed"):
                sql += " AND t.status = %s"
                params.append(status)
            sql += " ORDER BY t.log_date DESC, t.id DESC"
            cur.execute(sql, params)
            return jsonify({"time_logs": _serialize(cur.fetchall())})
    finally:
        conn.close()


@app.route("/api/time-logs", methods=["POST"])
@login_required
def create_time_log():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    customer_id = data.get("customer_id")
    project_name = (data.get("project_name") or "").strip()
    task_name = (data.get("task_name") or "").strip()
    hours = float(data.get("hours") or 0)
    rate = float(data.get("hourly_rate") or 0)
    if not customer_id or not project_name or not task_name or hours <= 0:
        return jsonify({"error": "Customer, project, task, and positive hours are required."}), 400
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO time_logs (user_id, customer_id, project_name, task_name, log_date, hours, hourly_rate, is_billable, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Unbilled', %s)
                RETURNING id
                """,
                (
                    uid,
                    customer_id,
                    project_name,
                    task_name,
                    data.get("log_date") or date.today().isoformat(),
                    round(hours, 2),
                    round(rate, 2),
                    1 if data.get("is_billable", True) else 0,
                    (data.get("notes") or "").strip(),
                ),
            )
            tid = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"id": tid, "message": "Time log saved."}), 201
    finally:
        conn.close()


@app.route("/api/time-logs/invoice", methods=["POST"])
@login_required
def invoice_time_logs():
    uid = session["user_id"]
    ids = (request.get_json(silent=True) or {}).get("time_log_ids") or []
    if not ids:
        return jsonify({"error": "Select at least one unbilled time log."}), 400
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            placeholders = ",".join(["%s"] * len(ids))
            cur.execute(
                f"SELECT * FROM time_logs WHERE user_id = %s AND status = 'Unbilled' AND id IN ({placeholders})",
                [uid, *ids],
            )
            logs = cur.fetchall()
            if not logs:
                return jsonify({"error": "No unbilled logs found."}), 400
            cust_id = logs[0]["customer_id"]
            if any(l["customer_id"] != cust_id for l in logs):
                return jsonify({"error": "Please select time logs for a single customer at a time."}), 400

            items = [
                {
                    "product_id": None,
                    "description": f"{l['project_name']} — {l['task_name']} ({l['log_date']})",
                    "quantity": float(l["hours"]),
                    "unit_price": float(l["hourly_rate"]),
                    "tax_rate": 18.0,
                }
                for l in logs
            ]
            clean_items, subtotal, discount, tax_amount, total = _compute_invoice_totals(items, 0)

            cur.execute("SELECT default_payment_terms FROM users WHERE id = %s", (uid,))
            u = cur.fetchone() or {}
            terms = u.get("default_payment_terms") or "Net 15"
            inv_num = _generate_next_invoice_number(cur, uid)
            today = date.today()

            cur.execute(
                """
                INSERT INTO invoices (
                    user_id, customer_id, invoice_number, invoice_date, due_date,
                    payment_terms, subtotal, discount_amount, tax_amount, total_amount,
                    paid_amount, status, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0.00, 'Sent', 'Billed from Timesheet')
                RETURNING id
                """,
                (uid, cust_id, inv_num, today, today + timedelta(days=15), terms, subtotal, discount, tax_amount, total),
            )
            inv_id = cur.fetchone()["id"]
            for it in clean_items:
                cur.execute(
                    """
                    INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (inv_id, it["product_id"], it["description"], it["quantity"], it["unit_price"], it["tax_rate"], it["line_total"]),
                )
            cur.execute(
                f"UPDATE time_logs SET status = 'Billed', invoice_id = %s WHERE id IN ({placeholders})",
                [inv_id, *ids],
            )
        conn.commit()
        return jsonify({"invoice_id": inv_id, "invoice_number": inv_num, "message": f"Created {inv_num} from timesheet."})
    finally:
        conn.close()


@app.route("/api/time-logs/<int:tid>", methods=["DELETE"])
@login_required
def delete_time_log(tid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM time_logs WHERE id = %s AND user_id = %s", (tid, uid))
        conn.commit()
        return jsonify({"message": "Time log deleted."})
    finally:
        conn.close()


# -------------------- Reports & Analytics + CSV Export --------------------


@app.route("/api/reports", methods=["GET"])
@login_required
def get_reports():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(SUM(total_amount), 0) AS total_invoiced,
                       COALESCE(SUM(paid_amount), 0) AS total_collected,
                       COALESCE(SUM(tax_amount), 0) AS total_tax_billed
                FROM invoices WHERE user_id = %s AND status != 'Draft'
                """,
                (uid,),
            )
            rev_summary = cur.fetchone()

            cur.execute(
                """
                SELECT COALESCE(SUM(amount), 0) AS total_expenses,
                       COALESCE(SUM(tax_amount), 0) AS total_expense_tax
                FROM expenses WHERE user_id = %s
                """,
                (uid,),
            )
            exp_summary = cur.fetchone()

            cur.execute(
                """
                SELECT c.name, c.business_name,
                       COUNT(i.id) AS invoice_count,
                       COALESCE(SUM(i.total_amount), 0) AS billed,
                       COALESCE(SUM(i.paid_amount), 0) AS paid,
                       COALESCE(SUM(i.total_amount - i.paid_amount), 0) AS outstanding
                FROM customers c
                LEFT JOIN invoices i ON i.customer_id = c.id AND i.status != 'Draft'
                WHERE c.user_id = %s
                GROUP BY c.id
                ORDER BY billed DESC
                """,
                (uid,),
            )
            customer_summary = cur.fetchall()

            cur.execute(
                """
                SELECT category, COUNT(*) AS count, COALESCE(SUM(amount), 0) AS total
                FROM expenses WHERE user_id = %s
                GROUP BY category
                ORDER BY total DESC
                """,
                (uid,),
            )
            expense_by_category = cur.fetchall()

            cur.execute(
                """
                SELECT TO_CHAR(invoice_date, 'YYYY-MM') AS month_key,
                       TO_CHAR(invoice_date, 'Mon YYYY') AS month_label,
                       COUNT(*) AS invoice_count,
                       COALESCE(SUM(subtotal - discount_amount), 0) AS taxable_amount,
                       COALESCE(SUM(tax_amount), 0) AS output_gst
                FROM invoices
                WHERE user_id = %s AND status != 'Draft'
                GROUP BY month_key, month_label
                ORDER BY month_key DESC
                """,
                (uid,),
            )
            tax_months = cur.fetchall()

            cur.execute(
                """
                SELECT TO_CHAR(expense_date, 'YYYY-MM') AS month_key,
                       COALESCE(SUM(tax_amount), 0) AS input_gst
                FROM expenses
                WHERE user_id = %s
                GROUP BY month_key
                """,
                (uid,),
            )
            input_map = {r["month_key"]: float(r["input_gst"]) for r in cur.fetchall()}
            tax_summary = []
            for row in tax_months:
                out_gst = float(row["output_gst"])
                in_gst = input_map.get(row["month_key"], 0.0)
                tax_summary.append({
                    "month_label": row["month_label"],
                    "invoice_count": row["invoice_count"],
                    "taxable_amount": row["taxable_amount"],
                    "output_gst": round(out_gst, 2),
                    "cgst": round(out_gst / 2.0, 2),
                    "sgst": round(out_gst / 2.0, 2),
                    "input_gst": round(in_gst, 2),
                    "net_gst": round(out_gst - in_gst, 2),
                })

            return jsonify(
                _serialize(
                    {
                        "revenue": rev_summary,
                        "expenses": exp_summary,
                        "customer_summary": customer_summary,
                        "expense_by_category": expense_by_category,
                        "tax_summary": tax_summary,
                    }
                )
            )
    finally:
        conn.close()


@app.route("/api/reports/export", methods=["GET"])
@login_required
def export_report_csv():
    uid = session["user_id"]
    kind = request.args.get("type", "invoices")
    conn = get_connection()
    try:
        output = io.StringIO()
        writer = csv.writer(output)
        with conn.cursor() as cur:
            if kind == "expenses":
                writer.writerow(["Date", "Category", "Vendor", "Amount", "Tax", "Method", "Reference", "Notes"])
                cur.execute("SELECT * FROM expenses WHERE user_id = %s ORDER BY expense_date DESC", (uid,))
                for r in cur.fetchall():
                    writer.writerow([r["expense_date"], r["category"], r["vendor_name"], r["amount"], r["tax_amount"], r["payment_method"], r["reference_number"], r["notes"]])
                filename = "zyra-expenses-report.csv"
            else:
                writer.writerow(["Invoice #", "Customer", "Invoice Date", "Due Date", "Subtotal", "Tax", "Total", "Paid", "Status"])
                cur.execute(
                    """
                    SELECT i.*, c.name AS customer_name, c.business_name AS customer_business
                    FROM invoices i JOIN customers c ON c.id = i.customer_id
                    WHERE i.user_id = %s ORDER BY i.invoice_date DESC
                    """,
                    (uid,),
                )
                for r in cur.fetchall():
                    writer.writerow([r["invoice_number"], r["customer_business"] or r["customer_name"], r["invoice_date"], r["due_date"], r["subtotal"], r["tax_amount"], r["total_amount"], r["paid_amount"], r["status"]])
                filename = "zyra-invoices-report.csv"

        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    finally:
        conn.close()


# -------------------- Proof of Work & Negotiation Room --------------------


@app.route("/api/invoices/<int:inv_id>/collaboration", methods=["GET"])
@login_required
def get_invoice_collaboration(inv_id):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, invoice_number, due_date, total_amount, paid_amount, status, share_token FROM invoices WHERE id = %s AND user_id = %s", (inv_id, uid))
            inv = cur.fetchone()
            if not inv:
                return jsonify({"error": "Invoice not found."}), 404
            token = inv.get("share_token") or _ensure_invoice_share_token(cur, inv_id)
            cur.execute("SELECT * FROM invoice_proofs WHERE invoice_id = %s ORDER BY id ASC", (inv_id,))
            proofs = cur.fetchall()
            cur.execute("SELECT * FROM invoice_negotiations WHERE invoice_id = %s ORDER BY id DESC", (inv_id,))
            negotiations = cur.fetchall()
        conn.commit()
        return jsonify(_serialize({
            "invoice": inv,
            "share_url": f"{request.host_url.rstrip('/')}/invoice/{token}",
            "proofs": proofs,
            "negotiations": negotiations,
        }))
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/proofs", methods=["POST"])
@login_required
def add_invoice_proof(inv_id):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Milestone / deliverable title is required."}), 400
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM invoices WHERE id = %s AND user_id = %s", (inv_id, uid))
            if not cur.fetchone():
                return jsonify({"error": "Invoice not found."}), 404
            cur.execute(
                """
                INSERT INTO invoice_proofs (invoice_id, user_id, title, proof_url, completed_by, completion_date, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    inv_id,
                    uid,
                    title,
                    (data.get("proof_url") or "").strip(),
                    (data.get("completed_by") or "").strip(),
                    (data.get("completion_date") or "").strip() or None,
                    (data.get("notes") or "").strip(),
                ),
            )
            pid = cur.fetchone()["id"]
        conn.commit()
        return jsonify({"id": pid, "message": "Proof of work attached."}), 201
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/proofs/<int:pid>", methods=["DELETE"])
@login_required
def delete_invoice_proof(inv_id, pid):
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM invoice_proofs WHERE id = %s AND invoice_id = %s AND user_id = %s", (pid, inv_id, uid))
        conn.commit()
        return jsonify({"message": "Proof removed."})
    finally:
        conn.close()


@app.route("/api/invoices/<int:inv_id>/negotiations/<int:nid>/respond", methods=["POST"])
@login_required
def respond_invoice_negotiation(inv_id, nid):
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    decision = data.get("status")
    if decision not in ("Accepted", "Rejected"):
        return jsonify({"error": "Decision must be Accepted or Rejected."}), 400
    owner_reply = (data.get("owner_reply") or "").strip()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM invoice_negotiations WHERE id = %s AND invoice_id = %s AND user_id = %s",
                (nid, inv_id, uid),
            )
            neg = cur.fetchone()
            if not neg:
                return jsonify({"error": "Proposal not found."}), 404
            cur.execute(
                """
                UPDATE invoice_negotiations
                SET status = %s, owner_reply = %s, resolved_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (decision, owner_reply, nid),
            )
            if decision == "Accepted" and neg.get("proposed_due_date"):
                cur.execute(
                    "UPDATE invoices SET due_date = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s AND user_id = %s",
                    (neg["proposed_due_date"], inv_id, uid),
                )
        conn.commit()
        return jsonify({"message": f"Proposal {decision.lower()}."})
    finally:
        conn.close()


# -------------------- Revenue Leak Detector --------------------


@app.route("/api/revenue-leaks", methods=["GET"])
@login_required
def get_revenue_leaks():
    uid = session["user_id"]
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # 1. Unbilled Time Logs
            cur.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(hours), 0) AS total_hours,
                       COALESCE(SUM(hours * hourly_rate), 0) AS unbilled_amount
                FROM time_logs
                WHERE user_id = %s AND is_billable = 1 AND status = 'Unbilled'
                """,
                (uid,),
            )
            tl = cur.fetchone()

            # 2. Due / Unbilled Recurring Profiles
            cur.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(total_amount), 0) AS due_amount
                FROM recurring_invoices
                WHERE user_id = %s AND status = 'Active' AND next_invoice_date <= CURRENT_DATE
                """,
                (uid,),
            )
            rec = cur.fetchone()

            # 3. Overdue Invoices
            cur.execute(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(total_amount - paid_amount), 0) AS overdue_amount
                FROM invoices
                WHERE user_id = %s AND status = 'Overdue'
                """,
                (uid,),
            )
            ov = cur.fetchone()

            # 4. Rising Expenses (this month vs previous month)
            cur.execute(
                """
                SELECT category,
                       COALESCE(SUM(CASE WHEN DATE_TRUNC('month', expense_date) = DATE_TRUNC('month', CURRENT_DATE) THEN amount ELSE 0 END), 0) AS curr_amt,
                       COALESCE(SUM(CASE WHEN DATE_TRUNC('month', expense_date) = DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month') THEN amount ELSE 0 END), 0) AS prev_amt
                FROM expenses
                WHERE user_id = %s
                GROUP BY category
                HAVING COALESCE(SUM(CASE WHEN DATE_TRUNC('month', expense_date) = DATE_TRUNC('month', CURRENT_DATE) THEN amount ELSE 0 END), 0)
                     > COALESCE(SUM(CASE WHEN DATE_TRUNC('month', expense_date) = DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month') THEN amount ELSE 0 END), 0) * 1.15
                   AND COALESCE(SUM(CASE WHEN DATE_TRUNC('month', expense_date) = DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month') THEN amount ELSE 0 END), 0) > 0
                ORDER BY curr_amt DESC
                LIMIT 3
                """,
                (uid,),
            )
            rising_exp = cur.fetchall()

            # 5. Pending Client Negotiations
            cur.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM invoice_negotiations
                WHERE user_id = %s AND status = 'Pending'
                """,
                (uid,),
            )
            pending_neg = cur.fetchone()["cnt"]

        total_recoverable = float(tl["unbilled_amount"]) + float(rec["due_amount"]) + float(ov["overdue_amount"])
        return jsonify(_serialize({
            "total_recoverable": round(total_recoverable, 2),
            "unbilled_time": tl,
            "due_recurring": rec,
            "overdue_invoices": ov,
            "rising_expenses": rising_exp,
            "pending_negotiations": pending_neg,
        }))
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        init_db()
        warm_pool(2)
        print("Database initialized successfully.")
    except Exception as e:
        print(f"Warning: Could not initialize PostgreSQL/Supabase database on startup: {e}")
    app.run(host="127.0.0.1", port=5000, debug=True)
