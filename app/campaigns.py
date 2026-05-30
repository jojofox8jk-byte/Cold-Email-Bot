import csv
import hashlib
import html
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Union

from .config import DB_PATH, MAX_RECIPIENTS


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER_RE = re.compile(r"{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}")
FOOTER_RE = re.compile(r"\b(unsubscribe|opt[- ]?out|reply stop|mailing address|physical address|contact us|contact|phone|email)\b", re.I)


@dataclass
class RecipientPreview:
    index: int
    row: dict[str, str]
    email: str
    subject: str = ""
    body_html: str = ""
    missing_placeholders: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped: bool = False


@dataclass
class CampaignPreview:
    campaign_hash: str
    headers: list[str]
    placeholders: list[str]
    recipients: list[RecipientPreview]
    errors: list[str]
    warnings: list[str]
    footer_ok: bool

    @property
    def valid_recipients(self) -> list[RecipientPreview]:
        return [recipient for recipient in self.recipients if not recipient.errors and not recipient.missing_placeholders and not recipient.skipped]

    @property
    def is_ready(self) -> bool:
        row_blockers = any(recipient.errors or recipient.missing_placeholders for recipient in self.recipients)
        return not self.errors and not row_blockers and self.footer_ok and bool(self.valid_recipients)


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS campaign_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_hash TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                recipient_count INTEGER NOT NULL,
                draft_count INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS draft_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_hash TEXT NOT NULL,
                recipient_email TEXT NOT NULL,
                draft_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )


def campaign_already_created(campaign_hash: str, db_path: Path = DB_PATH) -> bool:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM campaign_runs WHERE campaign_hash = ? LIMIT 1",
            (campaign_hash,),
        ).fetchone()
    return row is not None


def log_campaign_run(campaign_hash: str, draft_entries: Iterable[tuple[str, str]], recipient_count: int, db_path: Path = DB_PATH) -> None:
    init_db(db_path)
    entries = list(draft_entries)
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO campaign_runs (campaign_hash, created_at, recipient_count, draft_count)
            VALUES (?, ?, ?, ?)
            """,
            (campaign_hash, now, recipient_count, len(entries)),
        )
        conn.executemany(
            """
            INSERT INTO draft_logs (campaign_hash, recipient_email, draft_id, created_at)
            VALUES (?, ?, ?, ?)
            """,
            [(campaign_hash, email, draft_id, now) for email, draft_id in entries],
        )


def list_campaign_runs(db_path: Path = DB_PATH) -> list[dict[str, Union[str, int]]]:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT campaign_hash, created_at, recipient_count, draft_count
            FROM campaign_runs
            ORDER BY created_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def parse_csv_text(csv_text: str) -> tuple[list[str], list[dict[str, str]], list[str]]:
    errors: list[str] = []
    sample = csv_text.lstrip("\ufeff")
    try:
        reader = csv.DictReader(sample.splitlines())
        headers = [header.strip() for header in (reader.fieldnames or []) if header and header.strip()]
        if not headers:
            return [], [], ["CSV must include a header row."]
        if "email" not in headers:
            errors.append("CSV must include an email column.")

        rows: list[dict[str, str]] = []
        for row in reader:
            normalized = {header: (row.get(header) or "").strip() for header in headers}
            if any(normalized.values()):
                rows.append(normalized)
    except csv.Error as exc:
        return [], [], [f"CSV could not be parsed: {exc}"]

    if len(rows) > MAX_RECIPIENTS:
        errors.append(f"CSV has {len(rows)} rows. The maximum for v1 is {MAX_RECIPIENTS}.")
    if not rows:
        errors.append("CSV must include at least one recipient row.")
    return headers, rows, errors


def extract_placeholders(*templates: str) -> list[str]:
    found: set[str] = set()
    for template in templates:
        found.update(PLACEHOLDER_RE.findall(template or ""))
    return sorted(found)


def render_template(template: str, row: dict[str, str]) -> tuple[str, list[str]]:
    missing: list[str] = []

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = row.get(key, "")
        if value == "":
            missing.append(key)
        return html.escape(value)

    rendered = PLACEHOLDER_RE.sub(replace, template or "")
    return rendered, sorted(set(missing))


def body_template_to_html(body: str) -> str:
    html_body = (body or "").replace("\n", "<br>")
    return f"<div>{html_body}</div>"


def footer_is_present(body_template: str) -> bool:
    return bool(FOOTER_RE.search(body_template or ""))


def build_campaign_preview(csv_text: str, subject_template: str, body_template: str, allow_blank_values: bool = False) -> CampaignPreview:
    headers, rows, errors = parse_csv_text(csv_text)
    placeholders = extract_placeholders(subject_template, body_template)
    footer_ok = footer_is_present(body_template)
    warnings: list[str] = []
    recipients: list[RecipientPreview] = []
    seen_emails: set[str] = set()

    if not footer_ok:
        errors.append("Email body must include an unsubscribe, opt-out, physical address, or contact footer.")

    missing_headers = [placeholder for placeholder in placeholders if placeholder not in headers]
    if missing_headers:
        errors.append(f"Template uses placeholders that are not CSV columns: {', '.join(missing_headers)}.")

    for index, row in enumerate(rows, start=1):
        email_value = row.get("email", "").strip().lower()
        preview = RecipientPreview(index=index, row=row, email=email_value)

        if not email_value:
            preview.errors.append("Missing email address.")
        elif not EMAIL_RE.match(email_value):
            preview.errors.append("Invalid email address.")
        elif email_value in seen_emails:
            preview.errors.append("Duplicate email address.")
        else:
            seen_emails.add(email_value)

        subject, subject_missing = render_template(subject_template, row)
        body, body_missing = render_template(body_template, row)
        preview.subject = subject
        preview.body_html = body_template_to_html(body)
        missing = sorted(set(subject_missing + body_missing))
        if missing and not allow_blank_values:
            preview.missing_placeholders = missing
        elif missing:
            warnings.append(f"Row {index} has blank values for: {', '.join(missing)}.")

        recipients.append(preview)

    hash_source = "\n".join(
        [
            subject_template or "",
            body_template or "",
            *[recipient.email for recipient in recipients if recipient.email],
        ]
    )
    campaign_hash = hashlib.sha256(hash_source.encode("utf-8")).hexdigest()
    return CampaignPreview(campaign_hash, headers, placeholders, recipients, errors, warnings, footer_ok)
