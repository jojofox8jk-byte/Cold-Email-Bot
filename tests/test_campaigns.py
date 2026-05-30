from pathlib import Path

import pytest

from app.campaigns import (
    build_campaign_preview,
    campaign_already_created,
    list_campaign_runs,
    log_campaign_run,
    parse_csv_text,
    render_template,
)
from app.main import default_form, recipient_pairs_to_csv_text


def test_parse_csv_accepts_custom_columns():
    headers, rows, errors = parse_csv_text("email,first_name,custom\njane@example.com,Jane,VIP\n")

    assert errors == []
    assert headers == ["email", "first_name", "custom"]
    assert rows[0]["custom"] == "VIP"


def test_invalid_and_duplicate_emails_are_blocked():
    preview = build_campaign_preview(
        "email,first_name\nbad-email,Ada\nada@example.com,Ada\nada@example.com,Ada 2\n",
        "Hi {{first_name}}",
        "Hello {{first_name}}\n\nReply unsubscribe to opt out.",
    )

    assert preview.recipients[0].errors == ["Invalid email address."]
    assert preview.recipients[2].errors == ["Duplicate email address."]
    assert not preview.is_ready


def test_template_rendering_reports_missing_values():
    rendered, missing = render_template("Hi {{first_name}} from {{company}}", {"first_name": "Sam", "company": ""})

    assert rendered == "Hi Sam from "
    assert missing == ["company"]


def test_preview_blocks_missing_placeholders_and_headers():
    preview = build_campaign_preview(
        "email,first_name\nsam@example.com,Sam\n",
        "Hi {{first_name}}",
        "I work with {{company}}.\n\nReply unsubscribe to opt out.",
    )

    assert "Template uses placeholders that are not CSV columns: company." in preview.errors
    assert preview.recipients[0].missing_placeholders == ["company"]
    assert not preview.is_ready


def test_allow_blank_values_warns_instead_of_blocking():
    preview = build_campaign_preview(
        "email,first_name,company\nsam@example.com,Sam,\n",
        "Hi {{first_name}}",
        "I work with {{company}}.\n\nReply unsubscribe to opt out.",
        allow_blank_values=True,
    )

    assert preview.recipients[0].missing_placeholders == []
    assert preview.warnings == ["Row 1 has blank values for: company."]
    assert preview.is_ready


def test_footer_requirement_blocks_campaign():
    preview = build_campaign_preview(
        "email,first_name\nsam@example.com,Sam\n",
        "Hi {{first_name}}",
        "Hello {{first_name}}",
    )

    assert "Email body must include an unsubscribe, opt-out, physical address, or contact footer." in preview.errors
    assert not preview.is_ready


def test_campaign_duplicate_log(tmp_path: Path):
    db_path = tmp_path / "drafts.db"

    assert not campaign_already_created("abc", db_path)
    log_campaign_run("abc", [("sam@example.com", "draft-1")], 1, db_path)
    assert campaign_already_created("abc", db_path)
    assert list_campaign_runs(db_path)[0]["draft_count"] == 1


def test_body_preview_allows_html_but_escapes_placeholder_values():
    preview = build_campaign_preview(
        "email,first_name\nsam@example.com,<Sam>\n",
        "Hi {{first_name}}",
        "<p>Hello <strong>{{first_name}}</strong></p>\n<p>Reply unsubscribe to opt out.</p>",
    )

    assert "<strong>&lt;Sam&gt;</strong>" in preview.recipients[0].body_html
    assert preview.is_ready


def test_recipient_pairs_convert_to_campaign_csv():
    csv_text, errors = recipient_pairs_to_csv_text("owner@example.com, Tired Tire\nboss@example.com, Balls Deep\n")
    preview = build_campaign_preview(csv_text, "{{company}}", default_form()["body_template"])

    assert errors == []
    assert preview.recipients[0].email == "owner@example.com"
    assert preview.recipients[0].subject == "Tired Tire"
    assert preview.recipients[1].subject == "Balls Deep"
    assert preview.is_ready


def test_recipient_pairs_report_bad_lines():
    csv_text, errors = recipient_pairs_to_csv_text("owner@example.com\n")
    preview = build_campaign_preview(csv_text, "{{company}}", default_form()["body_template"])

    assert errors == ["Line 1 must include an email address and company name separated by a comma."]
    assert not preview.is_ready
