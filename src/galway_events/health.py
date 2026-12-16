"""Run health: guard each source with a retry and collect what went wrong, so the owner is alerted instead of the email silently degrading."""

import logging
import time


class RunHealth:
    def __init__(self, retries=1, delay=5, sleep=time.sleep):
        self.retries = retries
        self.delay = delay
        self._sleep = sleep
        self.problems = []

    def guard(self, name, fetch, allow_empty=False):
        """Run `fetch()`, retrying on error. Returns its items, or [] after recording why it failed or came back empty (unless `allow_empty`, for searches that are legitimately quiet some days)."""
        for attempt in range(self.retries + 1):
            try:
                items = fetch()
            except Exception as exc:
                logging.exception('Source failed (attempt %d): %s', attempt + 1, name)
                if attempt == self.retries:
                    self.flag(f'{name} failed after {attempt + 1} attempts: {exc}')
                    return []
                self._sleep(self.delay)
                continue
            if not items and not allow_empty:
                # shortcut: an empty answer is flagged but not retried; retry it too if flaky sources keep returning [] transiently
                self.flag(f'{name} returned 0 items')
            return items

    def flag(self, text):
        logging.warning('Run health: %s', text)
        self.problems.append(text)

    def assess(self, *, week_events, ai_enabled, golf, forecasts, min_week_events):
        """Flag run-level degradation that no single source reports."""
        if not ai_enabled:
            self.flag('AI editorial unavailable: the email used the date-only fallback')
        if week_events < min_week_events:
            self.flag(f'Only {week_events} events found for the briefing week (expected at least {min_week_events})')
        if golf.get('enabled') and not golf.get('verified_slots'):
            self.flag('Golf search found no verified tee times')
        if not forecasts:
            self.flag('Weather forecast came back empty')
