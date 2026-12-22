# Invoicely — Invoice Management System

Web-based Invoice Management and Billing System built with **HTML, CSS, JavaScript**, **Python (Flask)**, and **MySQL (XAMPP)**.

## Features Implemented (Phase 1 & Phase 2)

### Public Website (`/`)
- **Home**: Hero section, live dashboard preview, feature highlights, How It Works, FAQs, and instant Live Demo launch.
- **About Us**: Platform overview, problem solved, mission, vision, and core values.
- **Services / Features**: Categorized feature cards.
- **Pricing**: Free, Professional, and Business plans with Monthly/Annual toggle.
- **Contact Us**: Contact details and working message form saved to MySQL.
- **Login & Registration**: Session-based authentication with password hashing and show/hide password toggle.

### Application Workspace (`/app`)
- **Dashboard**: Total revenue received, total invoices, paid invoices, unpaid/overdue count, monthly revenue bar chart, status breakdown, recent invoices, and recent payments.
- **Invoice Management**: Create, edit, search, filter by status (`Draft`, `Sent`, `Partially Paid`, `Paid`, `Overdue`), automatic subtotal/discount/GST calculations, and **PDF download** (`/api/invoices/<id>/pdf`).
- **Customer Management**: Add, edit, search, archive/restore customers, and view customer invoice history & outstanding balances.
- **Products & Services**: Reusable catalog with item codes, unit prices, units of measure, tax rates, and archive/restore.
- **Payment Management**: Record full or partial payments (Bank Transfer, UPI, Card, Cash, Cheque) with automatic invoice balance & status recalculation.
- **Business Profile & Settings**: Configure business name, address, GSTIN, invoice prefix, default payment terms, and currency.

## Setup Instructions (XAMPP MySQL)

1. **Start MySQL in XAMPP Control Panel**.
2. **Import or auto-initialize the database**:
   - The app automatically runs `database/schema.sql` on startup if `MYSQL_USER` (default `root`) has access.
   - Alternatively, open phpMyAdmin (`http://localhost/phpmyadmin`) and import `database/schema.sql`.
3. **Configure MySQL credentials (if `root` has a password)**:
   Create `config.local.json` in the project root:
   ```json
   {
     "MYSQL_HOST": "127.0.0.1",
     "MYSQL_PORT": 3306,
     "MYSQL_USER": "root",
     "MYSQL_PASSWORD": "your_mysql_password",
     "MYSQL_DB": "invoicely_db"
   }
   ```
4. **Run the application**:
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```
5. Open `http://127.0.0.1:5000` in your browser.
