import os
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = Path(os.getenv("DRAFT_BOT_DB", BASE_DIR / "gmail_drafts.db"))
CREDENTIALS_PATH = Path(os.getenv("GOOGLE_CREDENTIALS_FILE", BASE_DIR / "credentials.json"))
TOKEN_PATH = Path(os.getenv("GOOGLE_TOKEN_FILE", BASE_DIR / "token.json"))
MAX_RECIPIENTS = int(os.getenv("MAX_RECIPIENTS", "100"))
REQUIRED_SENDER_EMAIL = os.getenv("REQUIRED_SENDER_EMAIL", "daniolevi2006@gmail.com").strip().lower()
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", REQUIRED_SENDER_EMAIL).strip()
SMTP_APP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "").strip()
