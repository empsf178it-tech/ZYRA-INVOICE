import os
import queue
from datetime import date, timedelta
import psycopg
from psycopg.rows import dict_row
from werkzeug.security import generate_password_hash
from backend.config import Config, BASE_DIR

_POOL = queue.Queue(maxsize=8)


class _PooledConnection:
    """Wraps a psycopg connection so .close() returns it to the pool."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        conn = self._conn
        if conn is None:
            return
        self._conn = None
        try:
            if conn.closed:
                return
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            _POOL.put_nowait(conn)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass


def get_connection():
    if not Config.DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set DATABASE_URL in environment or config.local.json."
        )
    while not _POOL.empty():
        try:
            conn = _POOL.get_nowait()
            if not conn.closed:
                return _PooledConnection(conn)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
    conn = psycopg.connect(Config.DATABASE_URL, row_factory=dict_row)
    return _PooledConnection(conn)


def warm_pool(count=2):
    """Pre-open a few pooled connections in the background at startup."""
    conns = []
    try:
        for _ in range(count):
            conns.append(get_connection())
    except Exception:
        pass
    finally:
        for c in conns:
            c.close()


def init_db():
    """Create the tables from database/schema.sql if they do not exist."""
    schema_path = os.path.join(BASE_DIR, "database", "schema.sql")
    with open(schema_path, "r", encoding="utf-8") as f:
        sql_script = f.read()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for statement in sql_script.split(";"):
                stmt = statement.strip()
                if stmt:
                    cur.execute(stmt)
            # Incremental column migrations for existing databases
            cur.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS item_type TEXT NOT NULL DEFAULT 'Service'")
            cur.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS hsn_sac VARCHAR(30) DEFAULT ''")
            cur.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS stock_qty DECIMAL(10, 2) NULL")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS logo_data TEXT DEFAULT ''")
            cur.execute("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS share_token VARCHAR(64) UNIQUE")
        conn.commit()
    finally:
        conn.close()


def ensure_demo_user():
    """Ensure a demo user with realistic sample data exists for the View Demo flow."""
    demo_email = "demo@invoicely.com"
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %s", (demo_email,))
            row = cur.fetchone()
            if row:
                _ensure_zoho_demo_data(cur, row["id"])
                conn.commit()
                return row["id"]

            cur.execute(
                """
                INSERT INTO users (
                    full_name, business_name, email, phone, password_hash,
                    business_address, gst_number, invoice_prefix,
                    default_payment_terms, currency, currency_symbol
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    "Arjun Kumar",
                    "ZYRA Studio Pvt Ltd",
                    demo_email,
                    "+91 98765 43210",
                    generate_password_hash("Demo@1234"),
                    "42 Tech Park Road, Karaikudi, Tamil Nadu 630001",
                    "33AABCI1234F1Z5",
                    "INV-",
                    "Net 15",
                    "INR",
                    "₹",
                ),
            )
            user_id = cur.fetchone()["id"]

            # Seed customers
            customers = [
                ("Ramesh Nair", "ABC Technologies", "abc@tech.com", "9876543210", "14 MG Road, Bengaluru, KA", "29AABCA1111B1Z2"),
                ("Priya Sharma", "Bright Solutions", "info@bright.com", "9123456780", "88 Anna Salai, Chennai, TN", "33AAACB2222C1Z9"),
                ("Vikram Patel", "WebCore Pvt Ltd", "contact@webcore.com", "9801234567", "210 SG Highway, Ahmedabad, GJ", "24AAWCW3333D1Z4"),
                ("Meera Iyer", "Crest Consulting", "meera@crestconsult.in", "9845011223", "5 Jubilee Hills, Hyderabad, TS", "36AACCC4444E1Z1"),
            ]
            cust_ids = []
            for c in customers:
                cur.execute(
                    """
                    INSERT INTO customers (user_id, name, business_name, email, phone, billing_address, gst_number, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'Active')
                    RETURNING id
                    """,
                    (user_id, *c),
                )
                cust_ids.append(cur.fetchone()["id"])

            # Seed products & services
            products = [
                ("Website Development", "SRV-WEB-01", "Custom responsive business website design and development", 25000.00, "Project", 18.00),
                ("UI/UX Design Package", "SRV-UIX-02", "Wireframes, high-fidelity Figma prototypes, and design system", 18000.00, "Package", 18.00),
                ("Monthly Maintenance & Support", "SRV-MNT-03", "Server monitoring, backups, and security updates", 6000.00, "Month", 18.00),
                ("Cloud Hosting Setup", "SRV-CLD-04", "Production deployment, SSL, and CI/CD pipeline", 12000.00, "Setup", 18.00),
            ]
            prod_ids = []
            for p in products:
                cur.execute(
                    """
                    INSERT INTO products (user_id, name, item_code, description, unit_price, unit_of_measure, tax_rate, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'Active')
                    RETURNING id
                    """,
                    (user_id, *p),
                )
                prod_ids.append(cur.fetchone()["id"])

            today = date.today()
            # Seed invoices
            sample_invoices = [
                {
                    "number": "INV-1001",
                    "customer_idx": 0,
                    "inv_date": today - timedelta(days=45),
                    "due_date": today - timedelta(days=30),
                    "status": "Paid",
                    "paid": 29500.00,
                    "items": [(0, "Website Development", 1, 25000.00, 18.00)],
                    "notes": "Thank you for your business!",
                },
                {
                    "number": "INV-1002",
                    "customer_idx": 1,
                    "inv_date": today - timedelta(days=25),
                    "due_date": today - timedelta(days=10),
                    "status": "Overdue",
                    "paid": 0.00,
                    "items": [(1, "UI/UX Design Package", 1, 18000.00, 18.00)],
                    "notes": "Payment due within 15 days.",
                },
                {
                    "number": "INV-1003",
                    "customer_idx": 2,
                    "inv_date": today - timedelta(days=12),
                    "due_date": today + timedelta(days=3),
                    "status": "Partially Paid",
                    "paid": 15000.00,
                    "items": [
                        (0, "Website Development", 1, 25000.00, 18.00),
                        (3, "Cloud Hosting Setup", 1, 12000.00, 18.00),
                    ],
                    "notes": "50% advance received.",
                },
                {
                    "number": "INV-1004",
                    "customer_idx": 3,
                    "inv_date": today - timedelta(days=4),
                    "due_date": today + timedelta(days=11),
                    "status": "Sent",
                    "paid": 0.00,
                    "items": [(2, "Monthly Maintenance & Support", 2, 6000.00, 18.00)],
                    "notes": "Quarterly maintenance retainer.",
                },
                {
                    "number": "INV-1005",
                    "customer_idx": 0,
                    "inv_date": today,
                    "due_date": today + timedelta(days=15),
                    "status": "Draft",
                    "paid": 0.00,
                    "items": [(3, "Cloud Hosting Setup", 1, 12000.00, 18.00)],
                    "notes": "Draft for upcoming deployment.",
                },
            ]

            for inv in sample_invoices:
                subtotal = sum(q * price for _, _, q, price, _ in inv["items"])
                tax_amt = sum(round((q * price) * (tr / 100.0), 2) for _, _, q, price, tr in inv["items"])
                total = round(subtotal + tax_amt, 2)
                cur.execute(
                    """
                    INSERT INTO invoices (
                        user_id, customer_id, invoice_number, invoice_date, due_date,
                        payment_terms, subtotal, discount_amount, tax_amount, total_amount,
                        paid_amount, status, notes
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        user_id,
                        cust_ids[inv["customer_idx"]],
                        inv["number"],
                        inv["inv_date"],
                        inv["due_date"],
                        "Net 15",
                        subtotal,
                        0.00,
                        tax_amt,
                        total,
                        inv["paid"],
                        inv["status"],
                        inv["notes"],
                    ),
                )
                inv_id = cur.fetchone()["id"]
                for p_idx, desc, qty, price, tr in inv["items"]:
                    line_total = round(qty * price * (1 + tr / 100.0), 2)
                    cur.execute(
                        """
                        INSERT INTO invoice_items (invoice_id, product_id, description, quantity, unit_price, tax_rate, line_total)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (inv_id, prod_ids[p_idx], desc, qty, price, tr, line_total),
                    )
                if inv["paid"] > 0:
                    cur.execute(
                        """
                        INSERT INTO payments (user_id, invoice_id, payment_date, amount, payment_method, reference_number, notes)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            user_id,
                            inv_id,
                            inv["inv_date"] + timedelta(days=2),
                            inv["paid"],
                            "Bank Transfer",
                            f"NEFT-{inv['number']}",
                            "Recorded payment",
                        ),
                    )

            _ensure_zoho_demo_data(cur, user_id)
            conn.commit()
            return user_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_zoho_demo_data(cur, user_id):
    """Seed sample Quotes, Recurring Invoices, Expenses, and Time Logs if empty."""
    cur.execute("SELECT COUNT(*) AS cnt FROM quotes WHERE user_id = %s", (user_id,))
    if cur.fetchone()["cnt"] > 0:
        return

    cur.execute("SELECT id FROM customers WHERE user_id = %s ORDER BY id ASC LIMIT 3", (user_id,))
    custs = [r["id"] for r in cur.fetchall()]
    if not custs:
        return

    today = date.today()

    # Sample Quotes
    cur.execute(
        """
        INSERT INTO quotes (user_id, customer_id, quote_number, quote_date, expiry_date, subtotal, discount_amount, tax_amount, total_amount, status, notes)
        VALUES (%s, %s, 'QT-1001', %s, %s, 25000.00, 0.00, 4500.00, 29500.00, 'Sent', %s)
        RETURNING id
        """,
        (user_id, custs[0], today - timedelta(days=3), today + timedelta(days=27), "Valid for 30 days. 50% advance on approval."),
    )
    qid = cur.fetchone()["id"]
    cur.execute(
        """
        INSERT INTO quote_items (quote_id, description, quantity, unit_price, tax_rate, line_total)
        VALUES (%s, 'E-Commerce Website Redesign', 1, 25000.00, 18.00, 29500.00)
        """,
        (qid,),
    )

    # Sample Recurring Invoice
    cur.execute(
        """
        INSERT INTO recurring_invoices (user_id, customer_id, profile_name, frequency, start_date, next_invoice_date, payment_terms, subtotal, discount_amount, tax_amount, total_amount, status, notes)
        VALUES (%s, %s, 'Monthly Cloud & Maintenance Retainer', 'Monthly', %s, %s, 'Net 15', 6000.00, 0.00, 1080.00, 7080.00, 'Active', 'Auto-billed monthly retainer.')
        RETURNING id
        """,
        (user_id, custs[-1], today - timedelta(days=30), today),
    )
    rid = cur.fetchone()["id"]
    cur.execute(
        """
        INSERT INTO recurring_invoice_items (recurring_id, description, quantity, unit_price, tax_rate, line_total)
        VALUES (%s, 'Monthly Maintenance & Support', 1, 6000.00, 18.00, 7080.00)
        """,
        (rid,),
    )

    # Sample Expenses
    expenses = [
        (custs[0], today - timedelta(days=10), "Cloud & Hosting", "AWS India", 3200.00, 576.00, "Card", "AWS-8821", 1, "Production server hosting"),
        (None, today - timedelta(days=6), "Software & SaaS", "Figma / Adobe", 1800.00, 324.00, "UPI", "UPI-9910", 0, "Design tools subscription"),
        (None, today - timedelta(days=2), "Office Supplies", "Staples India", 1250.00, 225.00, "Cash", "BILL-441", 0, "Printer paper & stationery"),
    ]
    for ex in expenses:
        cur.execute(
            """
            INSERT INTO expenses (user_id, customer_id, expense_date, category, vendor_name, amount, tax_amount, payment_method, reference_number, is_billable, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, *ex),
        )

    # Sample Time Logs
    logs = [
        (custs[0], "ZYRA Portal Revamp", "Frontend Dashboard UI", today - timedelta(days=4), 6.50, 1500.00, 1, "Unbilled", "Built responsive dashboard cards"),
        (custs[0], "ZYRA Portal Revamp", "API Integration & Testing", today - timedelta(days=2), 4.00, 1500.00, 1, "Unbilled", "Connected MySQL endpoints"),
    ]
    for tl in logs:
        cur.execute(
            """
            INSERT INTO time_logs (user_id, customer_id, project_name, task_name, log_date, hours, hourly_rate, is_billable, status, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, *tl),
        )
