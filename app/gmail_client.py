import base64
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from .config import CREDENTIALS_PATH, REQUIRED_SENDER_EMAIL, SMTP_APP_PASSWORD, SMTP_HOST, SMTP_PORT, SMTP_USERNAME, TOKEN_PATH


SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
]
REDIRECT_URI = "http://127.0.0.1:8000/oauth2callback"
USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


def credentials_file_exists(credentials_path: Path = CREDENTIALS_PATH) -> bool:
    return credentials_path.exists()


def load_credentials(token_path: Path = TOKEN_PATH) -> Optional[Credentials]:
    if not token_path.exists():
        return None
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds.has_scopes(SCOPES):
        return None
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        save_credentials(creds, token_path)
    return creds if creds.valid else None


def save_credentials(creds: Credentials, token_path: Path = TOKEN_PATH) -> None:
    token_path.write_text(creds.to_json(), encoding="utf-8")


def is_authorized() -> bool:
    return authorized_email() == REQUIRED_SENDER_EMAIL


def smtp_configured() -> bool:
    return SMTP_USERNAME.lower() == REQUIRED_SENDER_EMAIL and bool(SMTP_APP_PASSWORD)


def can_send_email() -> bool:
    return smtp_configured() or is_authorized()


def authorized_email() -> Optional[str]:
    creds = load_credentials()
    if not creds:
        return None

    response = requests.get(
        USERINFO_URL,
        headers={"Authorization": f"Bearer {creds.token}"},
        timeout=10,
    )
    if response.status_code != 200:
        return None
    email = response.json().get("email")
    return email.lower() if isinstance(email, str) else None


def build_auth_flow(state: Optional[str] = None) -> Flow:
    flow = Flow.from_client_secrets_file(
        str(CREDENTIALS_PATH),
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        state=state,
    )
    return flow


def authorization_url() -> str:
    flow = build_auth_flow()
    url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    return url


def fetch_token(authorization_response: str) -> None:
    flow = build_auth_flow()
    flow.fetch_token(authorization_response=authorization_response)
    save_credentials(flow.credentials)


def gmail_service():
    creds = load_credentials()
    if not creds:
        raise RuntimeError("Gmail is not authorized. Sign in first.")
    return build("gmail", "v1", credentials=creds)


def build_message(to_email: str, subject: str, html_body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = REQUIRED_SENDER_EMAIL
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content("This email contains an HTML body. Open it in an HTML-capable email client.")
    message.add_alternative(html_body, subtype="html")
    return message


def create_draft(to_email: str, subject: str, html_body: str) -> str:
    sender = authorized_email()
    if sender != REQUIRED_SENDER_EMAIL:
        raise RuntimeError(f"Sign in as {REQUIRED_SENDER_EMAIL} before creating drafts.")

    message = build_message(to_email, subject, html_body)

    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    draft = gmail_service().users().drafts().create(userId="me", body={"message": {"raw": encoded}}).execute()
    return draft["id"]


def send_email(to_email: str, subject: str, html_body: str) -> str:
    message = build_message(to_email, subject, html_body)

    if smtp_configured():
        app_password = SMTP_APP_PASSWORD.replace(" ", "")
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(SMTP_USERNAME, app_password)
            smtp.send_message(message)
        return f"smtp:{to_email}"

    sender = authorized_email()
    if sender != REQUIRED_SENDER_EMAIL:
        raise RuntimeError(f"Configure SMTP or sign in as {REQUIRED_SENDER_EMAIL} before sending email.")

    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    sent = gmail_service().users().messages().send(userId="me", body={"raw": encoded}).execute()
    return sent["id"]
