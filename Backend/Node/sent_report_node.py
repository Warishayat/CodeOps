import asyncio
import json
import os
import re
import smtplib
import traceback
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from typing import Any
from State.state import CodeOpsState
from dotenv import load_dotenv

load_dotenv()


# ==================================================
# 1. PR URL EXTRACTOR & ERROR COLLECTOR
# ==================================================


def _extract_pr_url(pr_result: Any) -> str | None:
    if pr_result is None:
        return None

    if isinstance(pr_result, dict):
        for key in ("html_url", "url", "pr_url", "pull_request_url"):
            val = pr_result.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val.strip()
        for v in pr_result.values():
            found = _extract_pr_url(v)
            if found:
                return found
        return None

    if isinstance(pr_result, list):
        for item in pr_result:
            found = _extract_pr_url(item)
            if found:
                return found
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                try:
                    found = _extract_pr_url(json.loads(item["text"]))
                    if found:
                        return found
                except json.JSONDecodeError:
                    match = re.search(
                        r"https://github\.com/[^\s\"'<>)]+/pull/\d+",
                        item["text"],
                    )
                    if match:
                        return match.group(0)
        return None

    if isinstance(pr_result, str):
        stripped = pr_result.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
            found = _extract_pr_url(parsed)
            if found:
                return found
        except json.JSONDecodeError:
            pass

        match = re.search(
            r"https://github\.com/[^\s\"'<>)]+/pull/\d+",
            stripped,
        )
        if match:
            return match.group(0)

        if stripped.startswith("http"):
            return stripped

    if hasattr(pr_result, "content"):
        return _extract_pr_url(pr_result.content)

    return None


def _collect_errors(state: dict[str, Any]) -> list[str]:
    collected: list[str] = []
    for key in ("errors", "pr_errors", "fix_errors", "error"):
        val = state.get(key)
        if not val:
            continue
        if isinstance(val, str):
            collected.append(val)
        elif isinstance(val, list):
            for item in val:
                if item:
                    collected.append(
                        json.dumps(item, default=str)
                        if isinstance(item, dict)
                        else str(item)
                    )
        elif isinstance(val, dict):
            collected.append(json.dumps(val, default=str))

    return list(dict.fromkeys(collected))


def _build_report_summary(state: dict[str, Any]) -> str:
    """Create a deterministic human-readable summary from the pipeline state."""
    owner = str(state.get("repo_owner") or "").strip()
    name = str(state.get("repo_name") or "").strip()
    repo = f"{owner}/{name}".strip("/") or "the target repository"

    bugs = state.get("classified_bugs") or state.get("bugs") or []
    fixed = state.get("validated_files") or state.get("fixed_files") or {}
    tests = state.get("test_files") or {}
    status = str(state.get("current_status") or "unknown").replace("_", " ")
    approval = str(state.get("approval_status") or "").lower()
    pr_url = str(state.get("pr_url") or "").strip()

    parts = [f'CodeOps finished the {repo} run with status "{status}".']

    if bugs:
        counts: dict[str, int] = {}
        for bug in bugs:
            if isinstance(bug, dict):
                severity = str(bug.get("severity") or "unrated").lower()
                counts[severity] = counts.get(severity, 0) + 1
        breakdown = ", ".join(f"{count} {severity}" for severity, count in sorted(counts.items()))
        parts.append(
            f"Detected {len(bugs)} bug(s)"
            + (f" ({breakdown})" if breakdown else "")
            + "."
        )
    else:
        parts.append("No qualifying bugs were detected.")

    if isinstance(fixed, dict) and fixed:
        names = [str(path) for path in fixed.keys()]
        shown = ", ".join(names[:4]) + ("..." if len(names) > 4 else "")
        parts.append(f"Applied validated fixes to {len(names)} file(s): {shown}.")

    if isinstance(tests, dict) and tests:
        parts.append(
            f"Generated {len(tests)} test file(s). "
            + ("Tests passed." if state.get("tests_passed") else "Tests did not pass.")
        )

    if pr_url:
        parts.append(f"Pull request: {pr_url}")
    elif approval in {"rejected", "reject"} or "skip" in status:
        parts.append("Pull request creation was skipped because the change was rejected.")
    elif "create pr failed" in status:
        parts.append("Pull request creation failed; see the run errors for details.")

    errors = _collect_errors(state)
    if errors and any(word in status for word in ("fail", "error")):
        parts.append(
            "Notes: " + "; ".join(errors[:3]) + ("..." if len(errors) > 3 else "")
        )

    return " ".join(parts)


# ==================================================
# 2. BUILD EMAIL REPORT
# ==================================================


def _build_report_payloads(state: dict[str, Any]) -> tuple[str, str, str]:
    repo_owner = (state.get("repo_owner") or "").strip()
    repo_name = (state.get("repo_name") or "").strip()
    repo_full = f"{repo_owner}/{repo_name}".strip("/") or "Repository"

    fork_owner = (state.get("fork_owner") or "Unknown").strip()
    branch_name = (state.get("fix_branch") or "Unknown").strip()
    status = (state.get("current_status") or "completed").strip()
    summary_note = (state.get("report_summary") or "").strip()

    pr_url = (state.get("pr_url") or "").strip()
    if not pr_url:
        pr_url = _extract_pr_url(state.get("pr_result")) or "Not available"

    report_url = (state.get("report_url") or "Not available").strip()

    fixed_files = (
        state.get("validated_files")
        or state.get("fixed_files")
        or {}
    )
    if isinstance(fixed_files, dict):
        fixed_file_names = list(fixed_files.keys())
    elif isinstance(fixed_files, list):
        fixed_file_names = fixed_files
    else:
        fixed_file_names = []

    test_files = state.get("test_files") or {}
    if isinstance(test_files, dict):
        test_file_names = list(test_files.keys())
    elif isinstance(test_files, list):
        test_file_names = test_files
    else:
        test_file_names = []

    fix_summaries = state.get("fix_summaries") or []
    errors = _collect_errors(state)

    subject = f"[CodeOps Report] {repo_full} - Status: {status}"

    fixed_txt = "\n".join(f"  - {f}" for f in fixed_file_names) or "  - None"
    tests_txt = "\n".join(f"  - {t}" for t in test_file_names) or "  - None"

    if fix_summaries:
        notes_txt = "\n".join(
            f"  - {item.get('file_path', 'File')}: {item.get('summary', 'Updated')}"
            for item in fix_summaries
            if isinstance(item, dict)
        )
    elif fixed_file_names:
        notes_txt = "\n".join(f"  - {f}: Fixed and validated" for f in fixed_file_names)
    else:
        notes_txt = "  - No fix summaries available."

    errors_txt = "\n".join(f"  - {e}" for e in errors) or "  - None"
    note_line = f"\nSummary Note:\n  {summary_note}\n" if summary_note else ""

    text_body = f"""
CodeOps Pipeline Execution Report
=================================

Repository  : {repo_full}
Fork Owner  : {fork_owner}
Branch      : {branch_name}
Status      : {status}
{note_line}
Pull Request:
{pr_url}

Report Link:
{report_url}

Fixed Files ({len(fixed_file_names)}):
{fixed_txt}

Test Files ({len(test_file_names)}):
{tests_txt}

Fix Summaries:
{notes_txt}

Warnings / Errors ({len(errors)}):
{errors_txt}

---------------------------------
Generated automatically by CodeOps.
"""

    fixed_li = (
        "".join(f"<li><code>{escape(str(f))}</code></li>" for f in fixed_file_names)
        or "<li>None</li>"
    )
    tests_li = (
        "".join(f"<li><code>{escape(str(t))}</code></li>" for t in test_file_names)
        or "<li>None</li>"
    )

    if fix_summaries:
        notes_li = "".join(
            f"<li><strong>{escape(str(item.get('file_path', 'File')))}</strong>: "
            f"{escape(str(item.get('summary', 'Updated')))}</li>"
            for item in fix_summaries
            if isinstance(item, dict)
        )
    elif fixed_file_names:
        notes_li = "".join(
            f"<li><code>{escape(str(f))}</code>: Fixed and validated</li>"
            for f in fixed_file_names
        )
    else:
        notes_li = "<li>No fix summaries available.</li>"

    errors_li = (
        "".join(f"<li>{escape(str(e))}</li>" for e in errors)
        or "<li>None</li>"
    )

    pr_link = (
        f'<a href="{escape(pr_url, quote=True)}">View Pull Request</a>'
        if pr_url.startswith("http")
        else escape(pr_url)
    )
    report_link = (
        f'<a href="{escape(report_url, quote=True)}">View Report</a>'
        if report_url.startswith("http")
        else escape(report_url)
    )
    summary_block = (
        f"<p><strong>Summary:</strong> {escape(summary_note)}</p>"
        if summary_note
        else ""
    )

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">

        <h2>CodeOps Pipeline Execution Report</h2>
        {summary_block}

        <table cellpadding="8" cellspacing="0" border="1"
               style="border-collapse: collapse;">

            <tr>
                <td><strong>Repository</strong></td>
                <td>{escape(repo_full)}</td>
            </tr>

            <tr>
                <td><strong>Fork Owner</strong></td>
                <td>{escape(fork_owner)}</td>
            </tr>

            <tr>
                <td><strong>Branch</strong></td>
                <td>{escape(branch_name)}</td>
            </tr>

            <tr>
                <td><strong>Status</strong></td>
                <td>{escape(str(status))}</td>
            </tr>

            <tr>
                <td><strong>Pull Request</strong></td>
                <td>{pr_link}</td>
            </tr>

            <tr>
                <td><strong>Report</strong></td>
                <td>{report_link}</td>
            </tr>

        </table>

        <h3>Fixed Files ({len(fixed_file_names)})</h3>
        <ul>{fixed_li}</ul>

        <h3>Test Files ({len(test_file_names)})</h3>
        <ul>{tests_li}</ul>

        <h3>Fix Summaries</h3>
        <ul>{notes_li}</ul>

        <h3>Warnings / Errors ({len(errors)})</h3>
        <ul>{errors_li}</ul>

        <hr>

        <p>
            <small>Generated automatically by CodeOps.</small>
        </p>

    </body>
    </html>
    """

    return subject, text_body, html_body


# ==================================================
# 3. SMTP SENDER HELPER
# ==================================================


def _send_smtp_message(
    msg: MIMEMultipart,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    use_ssl: bool,
) -> None:
    if use_ssl:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
            server.login(smtp_user, smtp_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)


# ==================================================
# 4. SENT REPORT NODE
# ==================================================


async def sent_report_node(state: dict[str, Any]) -> dict[str, Any]:
    print("\n========== SENT REPORT NODE STARTED ==========")

    errors = _collect_errors(state)
    extracted_url = _extract_pr_url(state.get("pr_result")) or state.get("pr_url", "")

    existing_summary = str(state.get("report_summary") or "").strip()
    if not existing_summary or existing_summary.startswith(
        "Pull request creation was skipped because"
    ):
        report_summary = _build_report_summary({
            **state,
            "pr_url": extracted_url,
        })
    else:
        report_summary = existing_summary

    state_with_summary = {
        **state,
        "pr_url": extracted_url,
        "report_summary": report_summary,
    }

    recipient_email = (
        state.get("user_email")
        or state.get("recipient_email")
        or os.environ.get("REPORT_TO_EMAIL", "")
    ).strip()

    smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    raw_port = os.environ.get("SMTP_PORT", "587").strip()
    try:
        smtp_port = int(raw_port)
    except ValueError:
        smtp_port = 587

    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_password = os.environ.get("SMTP_PASSWORD", "").strip()
    sender_email = (os.environ.get("SMTP_FROM") or smtp_user).strip()
    use_ssl = os.environ.get("SMTP_USE_SSL", "false").strip().lower() == "true"

    try:
        if not recipient_email:
            raise ValueError("Recipient email is missing.")

        if not smtp_user or not smtp_password:
            raise ValueError("SMTP credentials are missing.")

        if not sender_email:
            raise ValueError("Sender email is missing.")

        subject, text_body, html_body = _build_report_payloads(state_with_summary)

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = sender_email
        msg["To"] = recipient_email

        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        await asyncio.to_thread(
            _send_smtp_message,
            msg,
            smtp_host,
            smtp_port,
            smtp_user,
            smtp_password,
            use_ssl,
        )

        print(f"Report email sent successfully to {recipient_email}")

        return {
            **state_with_summary,
            "pr_url": extracted_url,
            "report_email_sent": True,
            "report_recipient": recipient_email,
            "current_status": "report_sent",
            "errors": errors,
        }

    except Exception as exc:
        err_msg = f"Failed to send report email: {exc}"
        errors.append(err_msg)

        print("\n========== SENT REPORT NODE ERROR ==========")
        print(err_msg)
        print(traceback.format_exc())

        return {
            **state_with_summary,
            "pr_url": extracted_url,
            "report_email_sent": False,
            "report_recipient": recipient_email,
            "current_status": "report_failed",
            "errors": errors,
        }