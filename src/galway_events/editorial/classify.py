"""Event classification, local/national relevance and scoring."""

import re
from datetime import datetime
from urllib.parse import urlparse

from galway_events.config import TZ


TRUSTED_LOCAL_SOURCES = (
    'this is galway events', 'galway tourism events calendar',
    'discover ireland galway events', 'visit galway events',
    'visit galway live shows', 'flirt fm galway events',
    'marrow galway gigs', 'celtic tales at the crane bar', 'dangan house whats on',
    'dangan house tearooms', 'town hall theatre monthly listings', 'university of galway events',
    'fever candlelight galway', 'local recurring events', "st nicholas' collegiate church events", 'sheridans cheesemongers events',
)


def _is_bad_event(event):
    title = str(event.get('title') or '').lower()
    desc = str(event.get('description') or '').lower()
    url = str(event.get('url') or '')
    host = urlparse(url).netloc.lower()
    text = f'{title} {desc}'

    # Keep potentially genuine Galway Eventbrite listings; reject only clearly
    # foreign domains or online-only listings. Locality is checked separately.
    if host.endswith(('.de', '.at', '.ch')):
        return True
    path = urlparse(url).path.lower()
    taxonomy_titles = {'youth events', 'christmas', 'festival', 'outdoors', 'music', 'film', 'family', 'food', 'sport', 'events', 'culture', 'theatre', 'comedy', 'arts', 'exhibition', 'exhibitions', 'view detail', 'view details', 'read more', 'more info', 'find out more'}
    if title.strip(' -|') in taxonomy_titles:
        return True
    if any(part in path for part in ('/events-type/', '/events-category/', '/category/', '/tag/')):
        return True
    if any(x in host for x in ('thisisgalway.ie', 'galwaytourism.ie')) and path.rstrip('/').lower() in ('/events', '/events-galway', '/events-type', '/events-category'):
        return True
    if any(term in text for term in (
        'webinar', 'online workshop', 'online seminar', 'online course',
        'online event', 'online-zirkel', 'fortbildung', 'veranstaltung',
        'single-session-interventionen',
    )):
        return True
    german_markers = (' mit ', ' und ', ' für ', ' der ', ' die ', ' das ',
                      'veranstaltung', 'fortbildung', 'zirkel')
    if sum(1 for marker in german_markers if marker in f' {text} ') >= 2:
        return True
    placeholder_titles = {'culture', 'family', 'events', 'festival', 'christmas', 'outdoors', 'music', 'film', 'what’s on', "what's on", 'things to do',
                          'read more', 'add to my calendar', 'read more add to my calendar'}
    if title.strip() in placeholder_titles or 'read more add to my calendar' in title:
        return True
    if any(term in title for term in ('survey', 'evaluation', 'consultation', 'annual report', 'research report')):
        return True
    low_value = ('sound bath', 'generic yoga', 'community yoga', 'professional development',
                 'networking workshop', 'business networking', 'online course')
    distinctive = ('festival', 'concert', 'gig', 'film', 'cinema', 'theatre', 'comedy',
                   'storytelling', 'exhibition', 'named artist', 'live music')
    if any(term in text for term in low_value) and not any(term in text for term in distinctive):
        return True
    return False


def _is_local_event(event):
    if _is_bad_event(event):
        return False
    source = str(event.get('source') or '').lower()
    location = str(event.get('location') or '').lower()
    if 'eventbrite galway' in source:
        # Eventbrite is accepted only when the record has a Galway locality and
        # a specific dated event; generic search pages are filtered by URL/title.
        return bool(event.get('event_date') and any(place in location for place in ('galway', 'connemara', 'loughrea', 'oranmore', 'barna', 'bearna', 'oughterard', 'athenry', 'tuam', 'clifden', 'kinvara', 'spiddal', 'inverin', 'portumna', 'ballinasloe', 'gort')))
    if any(name in source for name in TRUSTED_LOCAL_SOURCES):
        return True
    if 'ticketmaster' in source and any(place in location for place in ('galway', 'connemara', 'loughrea')):
        return True
    return any(place in location for place in (
        'galway', 'connemara', 'loughrea', 'oranmore', 'barna', 'bearna',
        'oughterard', 'athenry', 'tuam', 'clifden', 'kinvara', 'spiddal',
        'inverin', 'portumna', 'ballinasloe', 'gort',
    ))


def _candidate_score(event):
    source = str(event.get('source') or '').lower()
    title = str(event.get('title') or '').lower()
    desc = str(event.get('description') or '').lower()
    location = str(event.get('location') or '').lower()
    score = 0
    if any(x in source for x in ('visit galway', 'flirt fm', 'marrow', 'town hall theatre', 'dangan house', 'crane bar', 'fever candlelight', 'collegiate church')):
        score += 12
    elif 'galway tourism' in source:
        score += 10
    elif 'this is galway' in source:
        score += 8
    if any(x in location for x in ('galway', 'connemara', 'loughrea', 'oranmore', 'barna', 'bearna')):
        score += 5
    if any(x in title + ' ' + desc for x in (
        'gig', 'live music', 'concert', 'comedy', 'theatre', 'storytelling',
        'film', 'cinema', 'festival', 'exhibition', 'food', 'tasting',
        'market', 'trad', 'sport', 'match', 'show', 'dance',
    )):
        score += 5
    if any(x in title + ' ' + desc for x in (
        'sound bath', 'professional development', 'networking', 'webinar',
        'generic yoga', 'single-session', 'online course',
    )):
        score -= 10
    if not event.get('url'):
        score -= 5
    if event.get('recently_featured'):
        score -= 20  # a recurring event shown in a recent briefing must earn its place again
    return score


def _published_recently(event, days=45):
    raw = event.get('published_at')
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(TZ)
        age = (datetime.now(TZ).date() - dt.date()).days
        return 0 <= age <= days
    except (ValueError, TypeError):
        return False


LOCAL_MEDIA_SOURCES = ('galway bay fm news', 'galway tribune news', 'galway advertiser news', 'galway advertiser headlines', 'galway daily news', 'galway this is galway news')


def _is_galway_announcement_lead(event):
    source = str(event.get('source') or '').lower()
    text = ' '.join(str(event.get(k) or '') for k in ('title', 'description')).lower()
    local_media = source in LOCAL_MEDIA_SOURCES
    source_signal = source.startswith('galway') and 'calendar' not in source  # RSS/news feeds; calendars are dated listings
    announcement_terms = [
        'announces', 'announced', 'announcement', 'reveals', 'unveils', 'adds dates',
        'tickets go on sale', 'on sale', 'presale', 'pre-sale', 'returns to galway',
        'coming to galway', 'set to perform', 'will perform',
    ]
    if local_media:
        # Local outlets rarely say "Galway" in a headline and phrase announcements more loosely.
        announcement_terms += ['returns', 'returning', 'coming to', 'to host', 'launch', 'line-up', 'lineup',
                               'programme', 'confirmed', 'headline', 'tickets', 'will take place', 'opens']
    announcement_signal = any(term in text for term in announcement_terms)
    galway_signal = 'galway' in text or local_media
    junk_signal = any(term in text for term in ('survey', 'evaluation', 'consultation', 'annual report', 'research report', 'call for submissions'))
    named_future_event = any(term in text for term in ('festival', 'concert', 'gig', 'tour', 'show', 'comedy', 'theatre', 'fixture', 'match', 'exhibition', 'performance'))
    return (source_signal and _published_recently(event, 45) and announcement_signal and
            galway_signal and named_future_event and not junk_signal and not _is_bad_event(event))


def _is_national_announcement_lead(event):
    source = str(event.get('source') or '').lower()
    if source not in ('ireland announced concerts and tours', 'ireland ticket on-sales', 'irish sport announcements'):
        return False
    text = ' '.join(str(event.get(k) or '') for k in ('title', 'description')).lower()
    if not _published_recently(event, 45) or _is_bad_event(event):
        return False
    if any(x in text for x in ('survey', 'evaluation', 'consultation', 'annual report', 'research report', 'call for submissions', 'job advert')):
        return False
    event_signal = any(x in text for x in ('concert', 'tour', 'festival', 'comedy', 'theatre', 'fixture', 'match', 'performance', 'show', 'tickets'))
    ireland_signal = any(x in text for x in ('ireland', 'irish', 'dublin', 'cork', 'belfast', 'limerick', 'galway', 'kilkenny', 'waterford'))
    return event_signal and ireland_signal


def _is_national_ticket_lead(event):
    source = str(event.get('source') or '').lower()
    text = ' '.join(str(event.get(k) or '') for k in ('title', 'description')).lower()
    national_source = source in ('ireland announced concerts and tours', 'ireland ticket on-sales', 'irish sport announcements', 'ticketmaster ireland')
    sale_date = event.get('presale_date') or event.get('general_sale_date') or event.get('sale_date')
    host = urlparse(str(event.get('url') or '')).netloc.lower().split(':')[0]
    official_ticket_page = source == 'ticketmaster ireland' and (host == 'ticketmaster.ie' or host.endswith('.ticketmaster.ie'))
    ireland_signal = source == 'ticketmaster ireland' or any(term in text for term in ('ireland', 'irish', 'dublin', 'cork', 'belfast', 'limerick', 'galway', 'kilkenny'))
    return bool(national_source and sale_date and official_ticket_page and ireland_signal)


def _is_national_event(event):
    source = str(event.get('source') or '').lower()
    if source not in ('ticketmaster ireland', 'ticketmaster ireland events', 'eventbrite ireland events') or _is_local_event(event) or not event.get('event_date'):
        return False
    category = str(event.get('category') or '').lower()
    text = (str(event.get('title') or '') + ' ' + str(event.get('description') or '')).lower()
    return any(term in category or term in text for term in (
        'music', 'comedy', 'sport', 'festival', 'arts', 'theatre', 'concert', 'rugby', 'gaa', 'football'
    ))


IRISH_OUTLETS = ('connacht tribune', 'galway bay fm', 'galway advertiser', 'galway daily', 'rte', 'rté', 'irish examiner',
                 'the journal', 'irish times', 'independent.ie', 'irish mirror', 'irish news', 'galway beo', 'dublin live',
                 'cork beo', 'limerick leader', 'irish independent', 'rsvp live', 'hotpress', 'nialler9', 'ticketmaster')


def _lead_relevance(event):
    """Rank announcement leads: Irish outlet, ticket/on-sale wording and Galway relevance first."""
    title = str(event.get('title') or '').lower()
    outlet = title.rsplit(' - ', 1)[-1] if ' - ' in title else ''
    score = 0
    if any(o in outlet for o in IRISH_OUTLETS):
        score += 3
    if any(t in title for t in ('on sale', 'tickets', 'presale', 'pre-sale', 'sale times', 'how to get')):
        score += 2
    if 'galway' in title or 'pearse stadium' in title:
        score += 2
    return score


_TOP_UP_NOISE_RE = re.compile(
    r"\b(workshops?|founders conference|first aid|alignment|training|courses?|classes|class|seminars?|"
    r"networking|masterclass|bootcamp|certification)\b", re.I)


def _is_noise_title(event):
    return bool(_TOP_UP_NOISE_RE.search(str(event.get('title') or '')))
