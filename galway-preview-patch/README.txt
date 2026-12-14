Safe preview-only CLI addition for Galway Events Briefing.
Replaces main.py with a version that supports:
  uv run python main.py --preview
This still performs live source collection, writes discovered events to the database,
fetches weather/golf and runs editorial generation, but DOES NOT send email.
It writes the rendered HTML to previews/latest-preview.html.
Normal `uv run python main.py` retains its existing email-send behaviour.
