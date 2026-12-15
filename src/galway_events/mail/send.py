"""SMTP delivery."""

import smtplib
from email.message import EmailMessage

from galway_events.config import SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO, ALERT_TO


def _deliver(msg):
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
        server.starttls()
        server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.send_message(msg)


def send_email(subject, html):
    if not all([SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO]):
        raise RuntimeError('Email is not configured. Complete SMTP settings and EMAIL_TO in .env')
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = EMAIL_FROM
    msg['To'] = ', '.join(EMAIL_TO)
    msg.set_content('Your email client does not support HTML. Please view this message in an HTML-capable client.')
    msg.add_alternative(html, subtype='html')
    _deliver(msg)


def send_alert(problems):
    """Plain-text run-health alert to the owner only (ALERT_TO), never the recipient list."""
    if not all([SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, ALERT_TO]):
        raise RuntimeError('Alerts are not configured. Complete SMTP settings and EMAIL_FROM or ALERT_TO in .env')
    msg = EmailMessage()
    msg['Subject'] = f'Galway Briefing run health: {len(problems)} problem{"s" if len(problems) != 1 else ""}'
    msg['From'] = EMAIL_FROM
    msg['To'] = ', '.join(ALERT_TO)
    msg.set_content('The briefing ran, but:\n\n' + '\n'.join(f'- {p}' for p in problems) + '\n\nSee logs/events.log for details.')
    _deliver(msg)
