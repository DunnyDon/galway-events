"""Films now showing at Eye Cinema, Galway, used for rainy-day suggestions.

The site's showtimes load in the browser, so only the "Now playing" list (title, age rating,
runtime, link) is read; the link goes to times and tickets. Other Galway cinemas block
automated clients and are not read.
"""
import logging
import re

CINEMA_URL = 'https://www.eyecinema.ie/'
CINEMA_NAME = 'Eye Cinema, Eyre Square'


def parse_now_playing(entries):
    """entries: [{'title','href','text'}]. Only cards that show a runtime are films showing now;
    "coming soon" and special-event cards carry no runtime."""
    films, seen = [], set()
    for entry in entries:
        title = (entry.get('title') or '').strip()
        if not title or title.lower() in seen or '/movies/' not in (entry.get('href') or ''):
            continue
        seen.add(title.lower())
        text = entry.get('text') or ''
        rating = re.search(r'\b(G|PG|12A|15A|16|18)\b', text)
        runtime = re.search(r'(\d+\s*hr(?:\s*\d+\s*min)?|\d+\s*min)', text)
        if not runtime:
            continue
        films.append({'title': title, 'rating': rating.group(1) if rating else '', 'runtime': runtime.group(1) if runtime else '',
                      'url': 'https://www.eyecinema.ie' + entry['href'].split('?')[0], 'new': bool(re.search(r'\bNEW\b', text))})
    return films


def fetch_now_playing(timeout_ms=45000):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(CINEMA_URL, wait_until='networkidle', timeout=timeout_ms)
            page.wait_for_timeout(2500)
            entries = page.evaluate("""() => {
                return [...document.querySelectorAll('a[href^="/movies/"][title]')]
                    .map(a => ({title: a.getAttribute('title'), href: a.getAttribute('href'),
                                text: (a.closest('div[class]')?.parentElement?.innerText || a.innerText || '').replace(/\\n/g, ' ')}));
            }""")
        finally:
            browser.close()
    films = parse_now_playing(entries)
    logging.info('Eye Cinema now playing: %d films', len(films))
    return films
