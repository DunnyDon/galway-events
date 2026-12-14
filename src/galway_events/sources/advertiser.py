"""Galway Advertiser section pages, read directly.

advertiser.ie's robots.txt allows ordinary access to /galway, so the news, entertainment and lifestyle
section fronts are read (a handful of requests, one second apart) instead of only headlines through
Google News. The page's own summary (og:description) becomes the lead's description. Articles carry
no event date, so these are announcements, never placed on a day.
"""
import hashlib
import html
import logging
import re
import time
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

from galway_events.sources.rss import category_for, clean_html

SOURCE = 'Galway Advertiser news'
ROOT = 'https://www.advertiser.ie'
SECTIONS = ('/galway/entertainment', '/galway/news', '/galway/lifestyle')
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'}
ARTICLE = re.compile(r'^/galway/article/(\d+)/')
MAX_ARTICLES = 24


def parse_section(markup):
    """[(article_id, url, title)] for article links in a section page, newest ids first."""
    found = {}
    for anchor in BeautifulSoup(markup, 'html.parser').find_all('a', href=True):
        match = ARTICLE.match(anchor['href'])
        title = clean_html(anchor.get_text(' '))
        if match and len(title) >= 8:
            found.setdefault(int(match.group(1)), (ROOT + anchor['href'], title))
    return [(i, *found[i]) for i in sorted(found, reverse=True)]


def parse_article_summary(markup):
    tag = BeautifulSoup(markup, 'html.parser').find('meta', attrs={'property': 'og:description'})
    return clean_html(html.unescape(tag.get('content', ''))) if tag else ''


def build_item(title, url, summary, now_iso):
    return {
        'fingerprint': hashlib.sha256((title.lower() + '|advertiser.ie').encode()).hexdigest(),
        'title': html.unescape(title), 'description': summary[:1200], 'url': url, 'source': SOURCE,
        'location': 'Galway search result (venue unverified)', 'category': category_for(title + ' ' + summary),
        'event_date': None, 'sale_date': None, 'published_at': now_iso, 'first_seen': now_iso,
        'last_seen': now_iso, 'raw_date_text': None,
    }


def fetch_advertiser(pause=1.0):
    now_iso = datetime.now(timezone.utc).isoformat()
    articles = {}
    for path in SECTIONS:
        response = requests.get(ROOT + path, timeout=25, headers=HEADERS)
        response.raise_for_status()
        for article_id, url, title in parse_section(response.text):
            articles.setdefault(article_id, (url, title))
        time.sleep(pause)
    items = []
    for article_id in sorted(articles, reverse=True)[:MAX_ARTICLES]:
        url, title = articles[article_id]
        try:
            page = requests.get(url, timeout=25, headers=HEADERS)
            page.raise_for_status()
            items.append(build_item(title, url, parse_article_summary(page.text), now_iso))
        except requests.RequestException:
            logging.warning('Advertiser article skipped: %s', url)
        time.sleep(pause)
    return items
