from pathlib import Path
from zoneinfo import ZoneInfo
import os
from dotenv import load_dotenv

# Project root: where .env, data/, logs/, output/ and the editable JSON files live.
# GALWAY_HOME overrides it; by default it is the directory the command runs in
# (the cron line already does `cd` into the project first).
HOME = Path(os.getenv('GALWAY_HOME') or Path.cwd()).resolve()
load_dotenv(HOME / '.env')
TZ = ZoneInfo('Europe/Dublin')

SMTP_HOST = os.getenv('SMTP_HOST', 'smtp.gmail.com')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
SMTP_USERNAME = os.getenv('SMTP_USERNAME', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
EMAIL_FROM = os.getenv('EMAIL_FROM', SMTP_USERNAME)
EMAIL_TO = [x.strip() for x in os.getenv('EMAIL_TO', '').split(',') if x.strip()]
# Run-health alerts go to the owner only; default to the sending account.
ALERT_TO = [x.strip() for x in (os.getenv('ALERT_TO') or EMAIL_FROM).split(',') if x.strip()]
HEALTH_MIN_WEEK_EVENTS = int(os.getenv('HEALTH_MIN_WEEK_EVENTS', '5'))
TICKETMASTER_API_KEY = os.getenv('TICKETMASTER_API_KEY', '')

# Provider-neutral AI configuration. Provider-specific keys remain supported so
# changing provider is a .env edit, not a code change.
AI_PROVIDER = os.getenv('AI_PROVIDER', 'groq').strip().lower()
_PROVIDER_KEY_ENV = {
    'groq': 'GROQ_API_KEY',
    'openai': 'OPENAI_API_KEY',
    'gemini': 'GEMINI_API_KEY',
    'openrouter': 'OPENROUTER_API_KEY',
    'anthropic': 'ANTHROPIC_API_KEY',
    'openai_compatible': 'AI_API_KEY',
}
AI_API_KEY = os.getenv('AI_API_KEY', '').strip() or os.getenv(_PROVIDER_KEY_ENV.get(AI_PROVIDER, ''), '').strip()
_DEFAULT_MODELS = {
    'groq': 'openai/gpt-oss-20b',
    'openai': 'gpt-4o-mini',
    'gemini': 'gemini-2.5-flash',
    # OpenRouter's free router selects an available free model dynamically.
    'openrouter': 'openrouter/free',
    'anthropic': '',  # Set AI_MODEL to a currently available Claude model.
    'openai_compatible': '',
}
_LEGACY_OPENAI_MODEL = os.getenv('OPENAI_MODEL', '').strip() if AI_PROVIDER == 'openai' else ''
AI_MODEL = os.getenv('AI_MODEL', '').strip() or _LEGACY_OPENAI_MODEL or _DEFAULT_MODELS.get(AI_PROVIDER, '')
AI_BASE_URL = os.getenv('AI_BASE_URL', '').strip()
FORECAST_DAYS = max(14, min(16, int(os.getenv('FORECAST_DAYS', '10'))))
SEND_EMPTY_DIGEST = os.getenv('SEND_EMPTY_DIGEST', '1') == '1'

WEATHER_LOCATIONS = {
    'Galway City': (53.2707, -9.0568),
    'Connemara': (53.4050, -9.9250),
    'Aran Islands': (53.1150, -9.7000),
    'Clare Coast': (52.9400, -9.4700),
    'Mayo Coast': (53.8000, -9.7000),
}

RSS_FEEDS = {
    # This Is Galway's own site feed: the same announcements it posts to social media, without scraping Instagram.
    'Galway This is Galway news': 'https://thisisgalway.ie/feed/',
    # Local media. The Connacht Tribune blocks automated clients, so all three are read through Google News
    # site-restricted searches; Galway Daily has its own feed.
    'Galway Bay FM news': 'https://news.google.com/rss/search?q=site:galwaybayfm.ie+(event+OR+festival+OR+concert+OR+fixtures+OR+tickets+OR+comedy+OR+show+OR+launch)+when:14d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway Advertiser headlines': 'https://news.google.com/rss/search?q=site:advertiser.ie+Galway+(event+OR+festival+OR+concert+OR+fixtures+OR+tickets+OR+comedy+OR+show+OR+launch)+when:14d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway Tribune news': 'https://news.google.com/rss/search?q=site:connachttribune.ie+(event+OR+festival+OR+concert+OR+fixtures+OR+tickets+OR+comedy+OR+show+OR+launch)+when:14d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway Daily news': 'https://galwaydaily.com/feed/',
    # Galway-specific announcement searches: keep these separate from event listings.
    'Galway announced events': 'https://news.google.com/rss/search?q=Galway+(announces+OR+announced+OR+unveils+OR+reveals)+(concert+OR+comedy+OR+festival+OR+theatre+OR+gig)+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway ticket releases': 'https://news.google.com/rss/search?q=Galway+(tickets+OR+presale+OR+%22on+sale%22)+(concert+OR+tour+OR+comedy+OR+festival)+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway events': 'https://news.google.com/rss/search?q=Galway+events+festival+concert+comedy+when:7d&hl=en-IE&gl=IE&ceid=IE:en',
    # National announcement and ticket-sale discovery, not generic event roundups.
    'Ireland announced concerts and tours': 'https://news.google.com/rss/search?q=(Ireland+OR+Irish)+(announces+OR+announced+OR+adds+dates)+(concert+OR+tour+OR+festival)+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Ireland ticket on-sales': 'https://news.google.com/rss/search?q=(Dublin+OR+Cork+OR+Galway+OR+Belfast+OR+Limerick)+(presale+OR+%22on+sale%22+OR+%22tickets+go+on+sale%22)+(concert+OR+comedy+OR+sport)+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Irish sport announcements': 'https://news.google.com/rss/search?q=Ireland+(GAA+OR+rugby+OR+soccer)+(fixtures+OR+announces+OR+tickets)+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway food and culture': 'https://news.google.com/rss/search?q=Galway+food+drink+tasting+exhibition+theatre+event+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
    'Galway outdoor and islands': 'https://news.google.com/rss/search?q=Galway+(hiking+OR+kayaking+OR+camping+OR+Connemara+OR+%22Aran+Islands%22)+events+when:30d&hl=en-IE&gl=IE&ceid=IE:en',
}

# Keep the AI prompt small enough for low TPM provider tiers.
MAX_AI_INPUT_CANDIDATES = max(18, min(44, int(os.getenv('MAX_AI_INPUT_CANDIDATES', '28'))))

# Request-size guard for low tokens-per-minute provider tiers (characters of instructions + evidence).
AI_MAX_REQUEST_CHARS = int(os.getenv('AI_MAX_REQUEST_CHARS', '24000'))

# Split editorial mode: several small AI requests instead of one large one (needed for free tiers
# such as Groq's 8,000 tokens-per-minute cap). AI_TPM_LIMIT is the budget the pacer keeps to.
AI_SPLIT_CALLS = os.getenv('AI_SPLIT_CALLS', '1') == '1'
AI_TPM_LIMIT = int(os.getenv('AI_TPM_LIMIT', '6500'))
AI_DAY_CANDIDATES = max(4, min(30, int(os.getenv('AI_DAY_CANDIDATES', '12'))))
