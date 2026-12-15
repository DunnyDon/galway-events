"""HTML email rendering and sending for the Galway Briefing."""
from galway_events.mail.render import render_email
from galway_events.mail.send import send_alert, send_email

__all__ = ['render_email', 'send_alert', 'send_email']
