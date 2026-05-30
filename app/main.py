import csv
import io
from typing import Optional, Union

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .campaigns import build_campaign_preview, campaign_already_created, init_db, list_campaign_runs, log_campaign_run
from .config import BASE_DIR, REQUIRED_SENDER_EMAIL, UPLOAD_DIR
from .gmail_client import authorization_url, authorized_email, can_send_email, create_draft, credentials_file_exists, fetch_token, is_authorized, send_email, smtp_configured


app = FastAPI(title="Gmail Draft Automation Bot")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.on_event("startup")
def startup() -> None:
    UPLOAD_DIR.mkdir(exist_ok=True)
    init_db()


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "authorized": is_authorized(),
            "authorized_email": authorized_email(),
            "can_send": can_send_email(),
            "required_sender_email": REQUIRED_SENDER_EMAIL,
            "credentials_ready": credentials_file_exists(),
            "smtp_ready": smtp_configured(),
            "preview": None,
            "form": default_form(),
            "recipient_pairs": "",
            "created": None,
            "sent": None,
            "duplicate_campaign": False,
        },
    )


@app.get("/auth")
def auth():
    if not credentials_file_exists():
        raise HTTPException(status_code=400, detail="Missing credentials.json in project root.")
    return RedirectResponse(authorization_url())


@app.get("/logs", response_class=HTMLResponse)
def logs(request: Request):
    return templates.TemplateResponse(
        "logs.html",
        {
            "request": request,
            "runs": list_campaign_runs(),
        },
    )


@app.get("/oauth2callback")
def oauth2callback(request: Request):
    fetch_token(str(request.url))
    return RedirectResponse("/")


@app.post("/preview", response_class=HTMLResponse)
async def preview(
    request: Request,
    csv_file: UploadFile = File(...),
    subject_template: str = Form(...),
    body_template: str = Form(...),
    allow_blank_values: Optional[str] = Form(None),
):
    csv_text = (await csv_file.read()).decode("utf-8-sig")
    allow_blanks = allow_blank_values == "on"
    campaign_preview = build_campaign_preview(csv_text, subject_template, body_template, allow_blanks)
    duplicate_campaign = campaign_already_created(campaign_preview.campaign_hash)

    if duplicate_campaign:
        campaign_preview.errors.append("This exact campaign has already created drafts. Change the template/list or inspect the log before retrying.")

    form = {
        "subject_template": subject_template,
        "body_template": body_template,
        "allow_blank_values": allow_blanks,
        "csv_text": csv_text,
    }
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "authorized": is_authorized(),
            "authorized_email": authorized_email(),
            "can_send": can_send_email(),
            "required_sender_email": REQUIRED_SENDER_EMAIL,
            "credentials_ready": credentials_file_exists(),
            "smtp_ready": smtp_configured(),
            "preview": campaign_preview,
            "form": form,
            "recipient_pairs": "",
            "created": None,
            "sent": None,
            "duplicate_campaign": duplicate_campaign,
        },
    )


@app.post("/pairs-preview", response_class=HTMLResponse)
async def pairs_preview(
    request: Request,
    recipient_pairs: str = Form(...),
    subject_template: str = Form(...),
    body_template: str = Form(...),
):
    csv_text, pair_errors = recipient_pairs_to_csv_text(recipient_pairs)
    campaign_preview = build_campaign_preview(csv_text, subject_template, body_template)
    campaign_preview.errors.extend(pair_errors)

    form = {
        "subject_template": subject_template,
        "body_template": body_template,
        "allow_blank_values": False,
        "csv_text": csv_text,
    }
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "authorized": is_authorized(),
            "authorized_email": authorized_email(),
            "can_send": can_send_email(),
            "required_sender_email": REQUIRED_SENDER_EMAIL,
            "credentials_ready": credentials_file_exists(),
            "smtp_ready": smtp_configured(),
            "preview": campaign_preview,
            "form": form,
            "recipient_pairs": recipient_pairs,
            "created": None,
            "sent": None,
            "duplicate_campaign": False,
        },
    )


@app.post("/create-drafts", response_class=HTMLResponse)
async def create_drafts(
    request: Request,
    csv_text: str = Form(...),
    subject_template: str = Form(...),
    body_template: str = Form(...),
    allow_blank_values: Optional[str] = Form(None),
):
    if not is_authorized():
        raise HTTPException(status_code=401, detail=f"Sign in as {REQUIRED_SENDER_EMAIL} before creating drafts.")

    allow_blanks = allow_blank_values == "on"
    campaign_preview = build_campaign_preview(csv_text, subject_template, body_template, allow_blanks)
    if campaign_already_created(campaign_preview.campaign_hash):
        campaign_preview.errors.append("This exact campaign has already created drafts.")
    if not campaign_preview.is_ready:
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "authorized": is_authorized(),
                "authorized_email": authorized_email(),
                "can_send": can_send_email(),
                "required_sender_email": REQUIRED_SENDER_EMAIL,
                "credentials_ready": credentials_file_exists(),
                "smtp_ready": smtp_configured(),
                "preview": campaign_preview,
                "form": {
                    "subject_template": subject_template,
                    "body_template": body_template,
                    "allow_blank_values": allow_blanks,
                    "csv_text": csv_text,
                },
                "recipient_pairs": "",
                "created": None,
                "sent": None,
                "duplicate_campaign": False,
            },
            status_code=400,
        )

    created: list[tuple[str, str]] = []
    for recipient in campaign_preview.valid_recipients:
        draft_id = create_draft(recipient.email, recipient.subject, recipient.body_html)
        created.append((recipient.email, draft_id))

    log_campaign_run(campaign_preview.campaign_hash, created, len(campaign_preview.valid_recipients))
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "authorized": is_authorized(),
            "authorized_email": authorized_email(),
            "can_send": can_send_email(),
            "required_sender_email": REQUIRED_SENDER_EMAIL,
            "credentials_ready": credentials_file_exists(),
            "smtp_ready": smtp_configured(),
            "preview": campaign_preview,
            "form": default_form(),
            "recipient_pairs": "",
            "created": created,
            "sent": None,
            "duplicate_campaign": False,
        },
    )


@app.post("/send-emails", response_class=HTMLResponse)
async def send_emails(
    request: Request,
    csv_text: str = Form(...),
    subject_template: str = Form(...),
    body_template: str = Form(...),
    allow_blank_values: Optional[str] = Form(None),
):
    if not can_send_email():
        raise HTTPException(status_code=401, detail=f"Configure Gmail SMTP or sign in as {REQUIRED_SENDER_EMAIL} before sending emails.")

    allow_blanks = allow_blank_values == "on"
    campaign_preview = build_campaign_preview(csv_text, subject_template, body_template, allow_blanks)
    if campaign_already_created(campaign_preview.campaign_hash):
        campaign_preview.errors.append("This exact campaign has already been processed.")
    if not campaign_preview.is_ready:
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "authorized": is_authorized(),
                "authorized_email": authorized_email(),
                "can_send": can_send_email(),
                "required_sender_email": REQUIRED_SENDER_EMAIL,
                "credentials_ready": credentials_file_exists(),
                "smtp_ready": smtp_configured(),
                "preview": campaign_preview,
                "form": {
                    "subject_template": subject_template,
                    "body_template": body_template,
                    "allow_blank_values": allow_blanks,
                    "csv_text": csv_text,
                },
                "recipient_pairs": "",
                "created": None,
                "sent": None,
                "duplicate_campaign": False,
            },
            status_code=400,
        )

    sent: list[tuple[str, str]] = []
    for recipient in campaign_preview.valid_recipients:
        message_id = send_email(recipient.email, recipient.subject, recipient.body_html)
        sent.append((recipient.email, message_id))

    log_campaign_run(campaign_preview.campaign_hash, sent, len(campaign_preview.valid_recipients))
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "authorized": is_authorized(),
            "authorized_email": authorized_email(),
            "can_send": can_send_email(),
            "required_sender_email": REQUIRED_SENDER_EMAIL,
            "credentials_ready": credentials_file_exists(),
            "smtp_ready": smtp_configured(),
            "preview": campaign_preview,
            "form": default_form(),
            "recipient_pairs": "",
            "created": None,
            "sent": sent,
            "duplicate_campaign": False,
        },
    )


def default_form() -> dict[str, Union[str, bool]]:
    return {
        "subject_template": "Quick question",
        "body_template": f"I hope this email finds you well.\n\nI’m putting together SIMPL, a new AI automation service for auto shops.\n\nIt’s being built to help save time across the whole shop workflow, from the phone and front desk to the calendar, shop software, texts, payments, customer follow-ups, and the handoffs between them. Before launch, we’re collecting direct feedback from shop owners on what systems they use and what integrations would actually matter.\n\nHere’s the short survey:\n\nhttps://6a1a3b3b6b3e5445b0366555--lucky-mermaid-cfe4c2.netlify.app/\n\nIt should only take a few minutes. If you include your shop info instead of staying anonymous, your shop will receive the early-bird discount when SIMPL launches.\n\nIf this is not relevant, reply “remove” and I will not contact you again.\n\nThanks,\n\nDaniel Levi\nSIMPL Auto\n{REQUIRED_SENDER_EMAIL}",
        "allow_blank_values": False,
        "csv_text": "",
    }


def recipient_pairs_to_csv_text(recipient_pairs: str) -> tuple[str, list[str]]:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["email", "company"])
    writer.writeheader()

    errors: list[str] = []
    for line_number, raw_line in enumerate(recipient_pairs.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        delimiter = "\t" if "\t" in line and "," not in line else ","
        parts = [part.strip() for part in line.split(delimiter, 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            errors.append(f"Line {line_number} must include an email address and company name separated by a comma.")
            continue

        writer.writerow({"email": parts[0], "company": parts[1]})

    return output.getvalue(), errors
