"""AI editorial selection for the Galway Briefing."""
from galway_events.editorial.pipeline import analyse
from galway_events.editorial.fallback import fallback_editorial
from galway_events.editorial.recurrence import featured_series_keys
from galway_events.editorial.recurrence import series_key

__all__ = ['analyse', 'fallback_editorial', 'featured_series_keys', 'series_key']
