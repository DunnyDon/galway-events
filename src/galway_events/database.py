import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from galway_events import config

DB_PATH = config.HOME / 'data' / 'events.db'

# Additive migrations only: the existing events table and rows are preserved.
EXTRA_COLUMNS = {
    'event_end_date': 'TEXT',
    'venue': 'TEXT',
    'organiser': 'TEXT',
    'presale_date': 'TEXT',
    'presale_name': 'TEXT',
    'general_sale_date': 'TEXT',
    'ticket_price': 'TEXT',
    'recurrence': 'TEXT',
    'occurrence_dates': 'TEXT',
    'verified_at': 'TEXT',
    'quality_status': "TEXT NOT NULL DEFAULT 'active'",
    'quarantine_reason': 'TEXT',
    'quarantined_at': 'TEXT',
}

# When each source record was first seen. events.first_seen cannot serve: official-calendar rows are deleted and re-inserted every run.
LISTING_SEEN_SQL = 'CREATE TABLE IF NOT EXISTS listing_seen (fingerprint TEXT PRIMARY KEY, source TEXT NOT NULL, first_seen TEXT NOT NULL)'
BASELINE = '1970-01-01T00:00:00+00:00'


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY,
        fingerprint TEXT UNIQUE NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        url TEXT,
        source TEXT,
        location TEXT,
        category TEXT,
        event_date TEXT,
        sale_date TEXT,
        published_at TEXT,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        raw_date_text TEXT
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS briefing_history (
        series_key TEXT NOT NULL, week_start TEXT NOT NULL, PRIMARY KEY (series_key, week_start))''')
    conn.execute(LISTING_SEEN_SQL)
    existing = {row['name'] for row in conn.execute('PRAGMA table_info(events)')}
    for name, declaration in EXTRA_COLUMNS.items():
        if name not in existing:
            conn.execute(f'ALTER TABLE events ADD COLUMN {name} {declaration}')
    # Backfill only what is unambiguous: legacy Ticketmaster sale_date is public sale.
    conn.execute("""UPDATE events SET general_sale_date=sale_date
        WHERE general_sale_date IS NULL AND sale_date IS NOT NULL AND lower(coalesce(source,'')) LIKE '%ticketmaster%'""")
    conn.commit()
    quarantine_bad_legacy_events(conn)
    return conn



def quarantine_bad_legacy_events(conn):
    """Quarantine only deterministic junk; never delete a user's historical rows."""
    rows = conn.execute("""SELECT fingerprint, title, source, url, event_date
        FROM events WHERE coalesce(quality_status, 'active') != 'quarantined'""").fetchall()
    placeholders = {
        'read more', 'add to my calendar', 'read more add to my calendar',
        'culture', 'family', 'events', "what's on", 'what’s on', 'things to do',
    }
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    changed = 0
    for row in rows:
        title = str(row['title'] or '').strip().lower()
        title_key = re.sub(r'[^a-z0-9]+', ' ', title).strip()
        source = str(row['source'] or '').lower()
        url = str(row['url'] or '').lower()
        reason = None
        if title_key in placeholders or title_key.startswith('read more add to my calendar'):
            reason = 'generic_placeholder_title'
        elif 'eventbrite galway' in source and any(x in url for x in ('.de/', '.at/', '.ch/')):
            reason = 'foreign_eventbrite_listing'
        else:
            # Obvious year mismatch: e.g. a 2027 festival page incorrectly
            # assigned to a November 2026 event date. Do not infer from first_seen.
            years = re.findall(r'\b(20\d{2})\b', str(row['title'] or ''))
            event_date = str(row['event_date'] or '')[:10]
            if years and event_date and event_date[:4].isdigit():
                if any(int(year) > int(event_date[:4]) for year in years):
                    reason = 'title_year_after_assigned_event_date'
        if reason:
            conn.execute("""UPDATE events SET quality_status='quarantined',
                quarantine_reason=?, quarantined_at=? WHERE fingerprint=?""",
                (reason, now, row['fingerprint']))
            changed += 1
    if changed:
        conn.commit()
    return changed


def upsert_event(conn, event):
    fingerprint = event['fingerprint']
    existing = conn.execute('SELECT id FROM events WHERE fingerprint=?', (fingerprint,)).fetchone()
    fields = [
        'title', 'description', 'url', 'source', 'location', 'category', 'event_date',
        'sale_date', 'published_at', 'last_seen', 'raw_date_text', 'event_end_date',
        'venue', 'organiser', 'presale_date', 'presale_name', 'general_sale_date', 'ticket_price',
        'recurrence', 'occurrence_dates', 'verified_at',
    ]
    values = [event.get(k) for k in fields]
    occurrence_index = fields.index('occurrence_dates')
    if isinstance(values[occurrence_index], (list, tuple)):
        values[occurrence_index] = json.dumps(values[occurrence_index], ensure_ascii=False)
    if existing:
        assignments = ', '.join(f'{k}=COALESCE(?, {k})' if k not in ('title', 'last_seen') else f'{k}=?' for k in fields)
        conn.execute(f'UPDATE events SET {assignments} WHERE fingerprint=?', (*values, fingerprint))
        return False
    insert_fields = ['fingerprint', *fields, 'first_seen']
    insert_values = [fingerprint, *values, event.get('first_seen') or event.get('last_seen')]
    placeholders = ','.join('?' for _ in insert_fields)
    conn.execute(f"INSERT INTO events ({','.join(insert_fields)}) VALUES ({placeholders})", insert_values)
    return True



def candidate_events(conn, days=60, dated_limit=1500, lead_limit=500, sale_limit=600):
    """Recent discovery leads plus all upcoming event and ticket-sale records.

    Dated records and undated announcement leads are fetched separately so a large
    dated feed (for example Ticketmaster Ireland) can never push the news leads
    out of a single shared LIMIT.
    """
    dated = conn.execute('''SELECT * FROM events
        WHERE quality_status != 'quarantined' AND event_date IS NOT NULL AND (
              date(substr(event_date, 1, 10)) >= date('now')
           OR (event_end_date IS NOT NULL AND date(substr(event_end_date, 1, 10)) >= date('now'))
           OR (first_seen >= datetime('now', ?)))
        ORDER BY date(substr(event_date, 1, 10)) >= date('now') DESC,
                 date(substr(event_date, 1, 10)) ASC, first_seen DESC
        LIMIT ?''', (f'-{days} days', dated_limit)).fetchall()
    # Events that began earlier but are still running (an ice rink, an exhibition) sort after every upcoming
    # event, so a long upcoming list would cut them off the LIMIT above: fetch them on their own.
    running = conn.execute('''SELECT * FROM events
        WHERE quality_status != 'quarantined' AND event_date IS NOT NULL AND event_end_date IS NOT NULL
          AND date(substr(event_date, 1, 10)) < date('now') AND date(substr(event_end_date, 1, 10)) >= date('now')
        LIMIT 200''').fetchall()
    leads = conn.execute('''SELECT * FROM events
        WHERE quality_status != 'quarantined' AND event_date IS NULL AND (
              first_seen >= datetime('now', ?)
           OR (sale_date IS NOT NULL AND date(substr(sale_date, 1, 10)) >= date('now'))
           OR (general_sale_date IS NOT NULL AND date(substr(general_sale_date, 1, 10)) >= date('now'))
           OR (presale_date IS NOT NULL AND date(substr(presale_date, 1, 10)) >= date('now')))
        ORDER BY COALESCE(published_at, first_seen) DESC
        LIMIT ?''', (f'-{days} days', lead_limit)).fetchall()
    # Records with a sale starting recently or soon feed the ticket alerts whatever their event date.
    selling = conn.execute('''SELECT * FROM events
        WHERE quality_status != 'quarantined' AND (
              date(substr(general_sale_date, 1, 10)) BETWEEN date('now', '-7 days') AND date('now', '+21 days')
           OR date(substr(presale_date, 1, 10)) BETWEEN date('now', '-7 days') AND date('now', '+21 days'))
        LIMIT ?''', (sale_limit,)).fetchall()
    seen, rows = set(), []
    for row in list(dated) + list(running) + list(leads) + list(selling):
        if row['id'] not in seen:
            seen.add(row['id'])
            rows.append(row)
    return rows


def note_listings(conn, events, now=None):
    """Record when each source record was first seen. A source met for the first time is baselined (not new), so a fresh database or a newly added source never floods the new-listing alerts."""
    now = now or datetime.now(timezone.utc).isoformat()
    known = {row[0] for row in conn.execute('SELECT DISTINCT source FROM listing_seen')}
    conn.executemany('INSERT OR IGNORE INTO listing_seen (fingerprint, source, first_seen) VALUES (?, ?, ?)',
                     [(e['fingerprint'], e.get('source') or '', now if e.get('source') in known else BASELINE)
                      for e in events if e.get('fingerprint')])
    conn.commit()


def listing_first_seen(conn):
    return {row['fingerprint']: row['first_seen'] for row in conn.execute('SELECT fingerprint, first_seen FROM listing_seen')}


def recent_featured(conn, week_start, weeks=3):
    """Series keys featured in a sent briefing during the `weeks` weeks before `week_start`."""
    cutoff = (week_start - timedelta(weeks=weeks)).isoformat()
    rows = conn.execute('SELECT DISTINCT series_key FROM briefing_history WHERE week_start >= ? AND week_start < ?',
                        (cutoff, week_start.isoformat())).fetchall()
    return {row['series_key'] for row in rows}


def record_featured(conn, keys, week_start):
    conn.executemany('INSERT OR IGNORE INTO briefing_history (series_key, week_start) VALUES (?, ?)',
                     [(key, week_start.isoformat()) for key in keys])
    conn.commit()

