# Gmail Draft Automation Bot

A local FastAPI app for turning a CSV and an email blueprint into personalized Gmail drafts or directly sent Gmail messages.

## Setup

1. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Choose one sending method:

   SMTP: copy `.env.example` to `.env`, then set `SMTP_APP_PASSWORD` to a Google App Password for `daniolevi2006@gmail.com`. Google says App Passwords require 2-Step Verification.

   OAuth drafts: create a Google Cloud OAuth desktop/client credential for the Gmail API and download it as `credentials.json` in this folder. `credentials.example.json` shows the expected file shape, but it is not a real credential.

3. Run the app:

   ```bash
   uvicorn app.main:app --reload
   ```

4. Open `http://127.0.0.1:8000`, upload a CSV, preview the emails, then create Gmail drafts or send the approved emails. Draft creation requires OAuth; direct sending can use SMTP.

## CSV Format

The only required column is `email`. Common optional columns include `first_name`, `last_name`, `name`, `phone`, `company`, `title`, and `website`. Any CSV header can be used as a template placeholder with `{{field_name}}`.

## Guardrails

- Maximum 100 rows per campaign.
- Invalid and duplicate emails are blocked.
- Missing required placeholder values block affected rows.
- Draft creation requires an opt-out/unsubscribe/contact footer.
- Campaigns are logged locally in SQLite to prevent accidental duplicate draft runs.
