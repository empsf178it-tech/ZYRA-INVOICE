import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCAL_CONFIG_PATH = os.path.join(BASE_DIR, "config.local.json")


def _load_local_config():
    if os.path.exists(LOCAL_CONFIG_PATH):
        try:
            with open(LOCAL_CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


_local = _load_local_config()


class Config:
    SECRET_KEY = os.environ.get(
        "INVOICELY_SECRET_KEY",
        _local.get("SECRET_KEY", "invoicely-dev-secret-change-in-production"),
    )
    DATABASE_URL = os.environ.get(
        "DATABASE_URL",
        _local.get("DATABASE_URL", ""),
    )
    SMTP_HOST = os.environ.get("SMTP_HOST", _local.get("SMTP_HOST", ""))
    SMTP_PORT = int(os.environ.get("SMTP_PORT", _local.get("SMTP_PORT", 587) or 587))
    SMTP_USER = os.environ.get("SMTP_USER", _local.get("SMTP_USER", ""))
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", _local.get("SMTP_PASSWORD", ""))
    SMTP_FROM = os.environ.get("SMTP_FROM", _local.get("SMTP_FROM", ""))
    EMAIL_FROM = os.environ.get("EMAIL_FROM", _local.get("EMAIL_FROM", ""))
    BREVO_API_KEY = os.environ.get("BREVO_API_KEY", _local.get("BREVO_API_KEY", ""))
    RESEND_API_KEY = os.environ.get("RESEND_API_KEY", _local.get("RESEND_API_KEY", ""))
