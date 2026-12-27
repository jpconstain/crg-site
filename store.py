# -*- coding: utf-8 -*-
"""What the public site knows.

The office system on the mini is the only place anything is written by hand. This keeps a copy
of what the office chose to publish, and the leads that arrive here until the office collects
them. Nothing else lives here: no transactions, no trust, no documents, no other agent's book.
"""
import json
import os
import sqlite3
import time

DB_PATH = os.environ.get('SITE_DB', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'site.db'))
PHOTO_DIR = os.environ.get('SITE_PHOTOS', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'photos'))

SCHEMA = """
CREATE TABLE IF NOT EXISTS office (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS agents (
  slug TEXT PRIMARY KEY, name TEXT, title TEXT, email TEXT, phone TEXT, whatsapp TEXT,
  license_no TEXT, photo TEXT, bio TEXT, areas TEXT, instagram TEXT, is_broker INTEGER DEFAULT 0,
  position INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS listings (
  id INTEGER PRIMARY KEY, agent_slug TEXT, category TEXT, status TEXT, title TEXT, address TEXT,
  city TEXT, neighborhood TEXT, property_type TEXT, year_built INTEGER,
  price REAL, beds REAL, baths REAL, sqft REAL, description TEXT, photo TEXT, mls_no TEXT
);
CREATE TABLE IF NOT EXISTS market (
  period TEXT, area TEXT, median_price REAL, closed_sales INTEGER, days_on_market REAL,
  months_inventory REAL, ppsf REAL, PRIMARY KEY (period, area)
);
CREATE TABLE IF NOT EXISTS pages (
  slug TEXT PRIMARY KEY, kind TEXT, title TEXT, agent_slug TEXT, headline TEXT, subhead TEXT,
  body TEXT, photo TEXT, photos TEXT, address TEXT, city TEXT, price REAL, beds REAL, baths REAL,
  sqft REAL, cta TEXT, ask_timeframe INTEGER, ask_agent INTEGER, ask_message INTEGER, concierge INTEGER
);
CREATE TABLE IF NOT EXISTS open_houses (
  token TEXT PRIMARY KEY, agent_slug TEXT, title TEXT, address TEXT, city TEXT, price REAL,
  starts TEXT, ends TEXT, photo TEXT
);
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY, kind TEXT, source TEXT, agent_slug TEXT, name TEXT, email TEXT,
  phone TEXT, message TEXT, timeframe TEXT, working_with_agent TEXT, asked TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, collected INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS hits (day TEXT, slug TEXT, n INTEGER DEFAULT 0, PRIMARY KEY (day, slug));
"""


def conn():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    return c


HERE = os.path.dirname(os.path.abspath(__file__))


# Columns added after the first sites were already running
MIGRATIONS = {
    'listings': [('neighborhood', 'TEXT'), ('property_type', 'TEXT'), ('year_built', 'INTEGER'),
                 ('mls_no', 'TEXT')],
    'agents': [('position', 'INTEGER DEFAULT 0')],
    'leads': [('asked', 'TEXT'), ('spam', 'TEXT'), ('told', 'INTEGER DEFAULT 0')],
}


def init():
    os.makedirs(PHOTO_DIR, exist_ok=True)
    c = conn()
    c.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
        for col, ddl in cols:
            if col not in have:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {col} {ddl}')
    c.commit()
    empty = not c.execute('SELECT 1 FROM agents LIMIT 1').fetchone()
    c.close()
    if empty:
        load_seed()


def load_seed():
    """A snapshot the office left in the repository, so a brand new site is never blank.

    It only runs when there is nothing published yet — the first push from the office
    replaces all of it. This is what keeps the pages standing when the office is asleep
    and the host has wiped the disk under us.
    """
    path = os.path.join(HERE, 'seed.json')
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding='utf-8') as f:
            publish(json.load(f))
    except Exception as e:
        print('seed not loaded:', e)
        return
    src = os.path.join(HERE, 'seed_photos')
    if os.path.isdir(src):
        for name in os.listdir(src):
            with open(os.path.join(src, name), 'rb') as f:
                save_photo(name, f.read())
    print('seed loaded')


def q(sql, args=(), one=False):
    c = conn()
    rows = c.execute(sql, args).fetchall()
    c.close()
    return (rows[0] if rows else None) if one else rows


def x(sql, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    rid = cur.lastrowid
    c.close()
    return rid


def office(key, default=''):
    r = q('SELECT value FROM office WHERE key=?', (key,), one=True)
    return (r['value'] if r else '') or default


def brand():
    # public_site is where visitors actually reach us, which is not always the brand's
    # domain while the domain is still pointing somewhere else.
    keys = ['name', 'tagline', 'broker', 'dre', 'address', 'phone', 'email', 'website',
            'public_site']
    out = {k: office(k) for k in keys}
    out['name'] = out['name'] or 'Constain Realty Group'
    return out


# ── What the office publishes ────────────────────────────────────────────────

TABLES = {
    'agents': 'slug', 'listings': 'id', 'pages': 'slug', 'open_houses': 'token',
}
# market rows have a two-part key, so they are replaced wholesale instead



def publish(bundle):
    """Replace the published copy with what the office just sent. Leads are never touched."""
    # A test address left in the office is nobody's e-mail, and never goes on a public page.
    for a in bundle.get('agents') or []:
        if (a.get('email') or '').lower().endswith(('.local', '.test')):
            a['email'] = ''
    c = conn()
    for key, value in (bundle.get('office') or {}).items():
        c.execute('INSERT OR REPLACE INTO office (key, value) VALUES (?,?)', (key, str(value)))
    if bundle.get('market') is not None:
        c.execute('DELETE FROM market')
        for r in bundle['market']:
            c.execute('INSERT OR REPLACE INTO market (period, area, median_price, closed_sales, '
                      'days_on_market, months_inventory, ppsf) VALUES (?,?,?,?,?,?,?)',
                      [r.get(k) for k in ('period', 'area', 'median_price', 'closed_sales',
                                          'days_on_market', 'months_inventory', 'ppsf')])
    for table, pk in TABLES.items():
        rows = bundle.get(table)
        if rows is None:
            continue
        keep = [r[pk] for r in rows]
        marks = ','.join('?' * len(keep)) or "''"
        c.execute(f'DELETE FROM {table} WHERE {pk} NOT IN ({marks})', keep)
        # Only the columns this copy of the site actually has. The office is deployed
        # separately, so it will sometimes send a field this version has never heard of;
        # dropping it quietly beats refusing the whole publish and going blank.
        known = {row[1] for row in c.execute(f'PRAGMA table_info({table})')}
        for r in rows:
            fields = {k: v for k, v in r.items() if k in known}
            cols = ','.join(fields)
            c.execute(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({','.join('?' * len(fields))})",
                      list(fields.values()))
    c.execute('INSERT OR REPLACE INTO office (key, value) VALUES (?,?)',
              ('published_at', time.strftime('%Y-%m-%d %H:%M:%S')))
    c.commit()
    c.close()


def photo_names():
    return set(os.listdir(PHOTO_DIR)) if os.path.isdir(PHOTO_DIR) else set()


def save_photo(name, data):
    if '/' in name or '\\' in name or '..' in name:
        return False
    os.makedirs(PHOTO_DIR, exist_ok=True)
    with open(os.path.join(PHOTO_DIR, name), 'wb') as f:
        f.write(data)
    return True


# ── Leads ────────────────────────────────────────────────────────────────────

def add_lead(**kw):
    cols = ','.join(kw)
    return x(f"INSERT INTO leads ({cols}) VALUES ({','.join('?' * len(kw))})", list(kw.values()))


def uncollected(limit=200):
    return [dict(r) for r in q("SELECT * FROM leads WHERE collected=0 AND COALESCE(spam,'')='' ORDER BY id LIMIT ?", (limit,))]


def mark_collected(ids):
    if not ids:
        return 0
    c = conn()
    c.execute(f"UPDATE leads SET collected=1 WHERE id IN ({','.join('?' * len(ids))})", ids)
    c.commit()
    n = c.total_changes
    c.close()
    return n


def seen(slug):
    x('INSERT INTO hits (day, slug, n) VALUES (?,?,1) ON CONFLICT(day, slug) DO UPDATE SET n=n+1',
      (time.strftime('%Y-%m-%d'), slug))
