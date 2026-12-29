# -*- coding: utf-8 -*-
"""Constain Realty Group — the public site.

The paths match the office's own public paths exactly (/p/..., /p/a/..., /p/oh/...), so a QR
printed before the site existed keeps working when the address in front of them changes.

What the world sees: the brokerage, a page for each realtor, the landing pages they share and
the open-house sign-in. It holds nothing else. Transactions, trust, documents and each agent's
book stay in the office system, which is private and never reachable from here.

Two doors face the office, both with a shared key in X-Sync-Key:
    POST /sync/push      the office publishes what it wants the world to see
    GET  /sync/leads     the office collects whoever wrote in, and marks them taken

The office always starts the conversation, so this site never needs to reach into the house.
"""
import json
import base64
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import zip_longest

from flask import (Flask, Response, abort, redirect, render_template, request, send_file, url_for)

import alert
import cards
import charts
import idx
import market_auto
import spam
import store

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 7 * 86400      # the film and the logo, kept by the visitor

# The MLS is asked several things for one page; asking them together costs one wait, not four.
mls_pool = ThreadPoolExecutor(max_workers=8)

SYNC_KEY = os.environ.get('SYNC_KEY', '')
SITE_LANG = (os.environ.get('SITE_LANG') or 'es').lower()

OH_TIMEFRAMES = [('now', 'Ya mismo'), ('3m', 'En los próximos tres meses'),
                 ('6m', 'De tres a seis meses'), ('look', 'Solo mirando')]
OH_TIMEFRAMES_EN = [('now', 'Ready now'), ('3m', 'In the next three months'),
                    ('6m', 'Three to six months'), ('look', 'Just looking')]
TIMEFRAME_HEAT = {'now': 'hot', '3m': 'hot', '6m': 'warm', 'look': 'cold'}


def lang():
    chosen = request.args.get('lang') or request.cookies.get('lang')
    return chosen if chosen in ('es', 'en') else SITE_LANG


def timeframes():
    return OH_TIMEFRAMES if lang() == 'es' else OH_TIMEFRAMES_EN


@app.context_processor
def inject():
    return {'brand': store.brand(), 'lang': lang(), 'today': datetime.now().strftime('%Y-%m-%d')}


@app.template_filter('money')
def money(v, cents=False):
    if v in (None, ''):
        return ''
    return f'${float(v):,.2f}' if cents else f'${float(v):,.0f}'


@app.template_filter('nice_date')
def nice_date(v):
    try:
        return datetime.strptime(str(v)[:10], '%Y-%m-%d').strftime('%-d %b %Y')
    except Exception:
        return v or ''


# ── Photos ───────────────────────────────────────────────────────────────────

@app.route('/p/img/<name>')
def public_image(name):
    if '/' in name or '\\' in name or '..' in name:
        abort(404)
    path = os.path.join(store.PHOTO_DIR, name)
    if not os.path.exists(path):
        abort(404)
    return send_file(path, max_age=86400)


@app.route('/p/prop/<int:pid>/photo')
def public_property_photo(pid):
    r = store.q('SELECT photo FROM listings WHERE id=?', (pid,), one=True)
    if not r or not r['photo']:
        abort(404)
    return public_image(r['photo'])


# ── The brokerage ────────────────────────────────────────────────────────────

def agent_by_host():
    """nora.constainrealty.com is Nora's page; the bare domain is the brokerage."""
    host = (request.host or '').split(':')[0].lower()
    parts = host.split('.')
    if len(parts) < 3 or parts[0] in ('www', 'constainrealty'):
        return None
    a = store.q('SELECT * FROM agents WHERE slug=?', (parts[0],), one=True)
    if a:
        return a
    # nora.constainrealty.com also finds nora-rondinel, as long as it is the only Nora
    rows = store.q('SELECT * FROM agents WHERE slug LIKE ?', (parts[0] + '-%',))
    return rows[0] if len(rows) == 1 else None


def day_name(v, es):
    try:
        d = datetime.strptime(str(v)[:10], '%Y-%m-%d')
    except ValueError:
        return ''
    m = (charts.MONTHS_ES if es else charts.MONTHS_EN)[d.month - 1]
    return f'{d.day} {m} {d.year}' if es else f'{m} {d.day}, {d.year}'


def market_for_home():
    """The area with the longest run of months is the one the front page talks about."""
    rows = market_auto.rows()                      # worked out here every morning; the office's table is the spare
    if rows:
        area = rows[-1]['area']
    else:
        areas = store.q('SELECT area, COUNT(*) n FROM market GROUP BY area ORDER BY n DESC LIMIT 1')
        if not areas:
            return None
        area = areas[0]['area']
        rows = [dict(r) for r in store.q('SELECT * FROM market WHERE area=? ORDER BY period', (area,))]
    rows = rows[-13:]
    es = lang() == 'es'
    return {'area': area, 'rows': rows, 'month': charts.long_label(rows[-1]['period'], es), 'updated': day_name(rows[-1].get('updated_at'), es), 'snapshot': charts.snapshot(rows),
            'price': charts.series(rows, 'median_price'),
            'sales': charts.bars(rows, 'closed_sales'),
            'dom': charts.series(rows, 'days_on_market'),
            'ppsf': charts.series(rows, 'ppsf'),
            'labels': [charts.label(r['period'], es) for r in rows]}


@app.route('/market.json')
def market_json():
    """The same totals the front page draws, for the office. Nothing here is private."""
    keep = ('period', 'area', *market_auto.FIELDS, 'updated_at')
    return {'rows': [{k: r[k] for k in keep} for r in market_auto.rows()]}


@app.route('/lang/<code>')
def set_lang(code):
    """Each visitor chooses; the choice rides in a cookie, not in the address."""
    back = request.referrer or url_for('home')
    r = redirect(back)
    r.set_cookie('lang', 'en' if code == 'en' else 'es', max_age=60 * 60 * 24 * 365,
                 samesite='Lax')
    return r


def quiet(future):
    """A shelf the MLS did not fill is left out; the page still opens."""
    try:
        return future.result() or []
    except Exception as e:
        app.logger.warning('MLS shelf failed: %s', e)
        return []


@app.route('/', methods=['GET', 'POST'])
def home():
    a = agent_by_host()
    if a:
        return agent_page(a['slug'])
    if request.method == 'POST':
        take_lead(kind='office', source='La página de la oficina' if lang() == 'es' else 'The office page')
        return redirect(url_for('home', thanks=1))
    return front_page()


def front_page(a=None):
    """The office's front page. With a realtor it is the same page, signed by her."""
    listings = store.q('SELECT * FROM listings ORDER BY price DESC')
    agents = store.q('SELECT * FROM agents ORDER BY is_broker DESC, position, name')
    places = []
    for l in listings:
        for p in (l['neighborhood'], l['city']):
            if p and p not in places:
                places.append(p)
    for ag in agents:
        for p in (ag['areas'] or '').split(','):
            p = p.strip()
            if p and p not in places:
                places.append(p)
    # What is on the market right now, so the front page is never a near-empty shelf.
    # Ours first, the market after — and the market's listings always name their office.
    # Homes for sale and for lease in turn, so the shelf is never all rentals.
    asked = [mls_pool.submit(idx.luxury, 6), mls_pool.submit(idx.featured, 3, 'sale'),
             mls_pool.submit(idx.featured, 3, 'lease')]
    lujo, sale, lease = [quiet(f) for f in asked]
    shown = {l['mls_no'] for l in lujo}
    sale = [l for l in sale if l['mls_no'] not in shown]
    fresh = [l for pair in zip_longest(sale, lease) for l in pair if l]
    broker = store.q('SELECT * FROM agents WHERE is_broker=1 ORDER BY position, name', one=True)
    # Our own homes borrow their photograph from the MLS when nobody uploaded one, so a
    # real listing never shows the drawn placeholder next to other brokerages' pictures.
    listings = [dict(l) for l in listings]
    for l in listings:
        if not l.get('photo') and l.get('mls_no'):
            shots = idx.photos(l['mls_no'], limit=1)
            l['mls_photo'] = shots[0] if shots else ''
    return render_template('home.html', agents=agents, listings=listings, places=places,
                           areas=idx.AREAS, lujo=lujo, luxury_min=idx.LUXURY_MIN,
                           luxury_type=idx.LUXURY_TYPE, me=a or broker,
                           market=market_for_home(), timeframes=timeframes(), fresh=fresh, a=a,
                           thanks=request.args.get('thanks'),
                           closed=store.office('closed_year'), volume=store.office('volume_year'))


# ── A realtor's page ─────────────────────────────────────────────────────────

def get_agent(slug):
    a = store.q('SELECT * FROM agents WHERE slug=?', (slug,), one=True)
    if not a:
        abort(404)
    return a


@app.route('/buscar')
@app.route('/buscar/<slug>')
def idx_search(slug=None):
    """The MLS, searched by whoever lands here. With an agent's slug it is their own search,
    so a lead from it goes to that agent and nowhere else."""
    a = None
    if slug:
        a = store.q('SELECT * FROM agents WHERE slug=?', (slug,), one=True)
        if not a:
            abort(404)
    c = {k: request.args.get(k, '') for k in
         ('q', 'city', 'zip', 'kind', 'min_price', 'max_price', 'beds', 'baths',
          'subtype', 'min_sqft', 'year_from')}
    # One box, read for what it is: an MLS number goes straight to that listing.
    read = idx.read_query(c.get('q'))
    if read.get('mls_no'):
        return redirect(url_for('idx_listing', mls_no=read['mls_no'], slug=slug) if slug
                        else url_for('idx_listing', mls_no=read['mls_no']))
    c.update({k: v for k, v in read.items() if k != 'mls_no'})
    page = max(1, int(request.args.get('page') or 1))
    rows, total, problem = [], None, None
    if not idx.configured():
        problem = ('La búsqueda del MLS todavía no está conectada en este sitio.'
                   if lang() == 'es' else 'The MLS search is not connected on this site yet.')
    else:
        try:
            rows, total = idx.search(c, page)
        except Exception as e:
            problem = ('El MLS no respondió. Intente de nuevo en un momento.'
                       if lang() == 'es' else 'The MLS did not answer. Try again in a moment.')
            app.logger.warning('IDX search failed: %s', e)
    store.seen('buscar' + ('/' + slug if slug else ''))
    return render_template('idx_search.html', rows=rows, total=total, c=c, page=page,
                           per_page=idx.PAGE, problem=problem, a=a, subtypes=idx.SUBTYPES,
                           pages=((total + idx.PAGE - 1) // idx.PAGE) if total else 0)


@app.route('/zona/<slug>')
@app.route('/zona/<slug>/<agent>')
def area_page(slug, agent=None):
    """A page for a place. The same feed, with the city already chosen and its own words,
    so it can be linked, shared and found rather than reached only through a form."""
    area = idx.AREA_BY_SLUG.get(slug)
    if not area:
        abort(404)
    a = store.q('SELECT * FROM agents WHERE slug=?', (agent,), one=True) if agent else None
    if agent and not a:
        abort(404)
    _, name, city = area
    kind = request.args.get('kind') or ''
    rows, total, problem = [], None, None
    counting = mls_pool.submit(idx.area_counts, city)
    try:
        rows, total = idx.search({'place': city, 'kind': kind}, max(1, int(request.args.get('page') or 1)))
    except Exception:
        problem = ('El MLS no respondió. Intente de nuevo en un momento.'
                   if lang() == 'es' else 'The MLS did not answer. Try again in a moment.')
    store.seen('zona/' + slug)
    page = max(1, int(request.args.get('page') or 1))
    return render_template('idx_area.html', area=area, name=name, city=city, a=a,
                           rows=rows, total=total, problem=problem, kind=kind, page=page,
                           counts=counting.result(), areas=idx.AREAS,
                           pages=((total + idx.PAGE - 1) // idx.PAGE) if total else 0)


@app.route('/listing/<mls_no>')
@app.route('/listing/<mls_no>/<slug>')
def idx_listing(mls_no, slug=None):
    """One listing, with the office that holds it named on the page, as the licence requires."""
    a = store.q('SELECT * FROM agents WHERE slug=?', (slug,), one=True) if slug else None
    if slug and not a:
        abort(404)
    if not a:
        # agents is keyed by slug -- there is no id column, and ordering by one
        # made every listing opened straight from the search a 500.
        a = store.q('SELECT * FROM agents ORDER BY is_broker DESC, position, name', one=True)
    listing = idx.one(mls_no)
    if not listing:
        abort(404)
    if request.method == 'POST':
        abort(405)
    store.seen('listing/' + str(mls_no))
    return render_template('idx_listing.html', l=listing, a=a,
                           shots=idx.photos(listing['key']), timeframes=timeframes())


@app.route('/listing/<mls_no>/ask', methods=['POST'])
def idx_ask(mls_no):
    """Someone asking about a listing — it lands in that agent's book, with the MLS number on it."""
    slug = request.form.get('agent') or None
    a = store.q('SELECT * FROM agents WHERE slug=?', (slug,), one=True) if slug else None
    take_lead(kind='buyer', agent_slug=(a['slug'] if a else None),
              source=(f'MLS {mls_no}' if lang() == 'en' else f'MLS {mls_no}'))
    return redirect(url_for('idx_listing', mls_no=mls_no, slug=slug, thanks=1)
                    if slug else url_for('idx_listing', mls_no=mls_no, thanks=1))


@app.route('/p/a/<slug>', methods=['GET', 'POST'])
def agent_page(slug):
    a = get_agent(slug)
    if request.method == 'POST':
        take_lead(kind='agent', agent_slug=a['slug'],
                  source=(f"La página de {a['name']}" if lang() == 'es' else f"{a['name']}'s page"))
        return redirect(url_for('agent_page', slug=slug, thanks=1))
    store.seen('a/' + slug)
    return front_page(None if a['is_broker'] else a)


@app.route('/p/a/<slug>/card')
def agent_card_public(slug):
    a = dict(get_agent(slug))
    a.setdefault('is_broker', 0)
    # Without a phone or a licence yet, the card says less rather than somebody else's.
    return cards.render(a, store.brand(), photo_data_uri(a.get('photo')),
                        embed=lang() if request.args.get('embed') else None)


def absolute(endpoint, **values):
    """A full address for a QR or a saved contact. Render hands us http behind its own https."""
    local = (request.host or '').split(':')[0] in ('localhost', '127.0.0.1')
    return url_for(endpoint, _external=True, _scheme='http' if local else 'https', **values)


app.jinja_env.globals['absolute'] = absolute


@app.route('/p/a/<slug>/contacto.vcf')
def agent_vcard(slug):
    """Save contact: the phone opens this as a new contact, with the face already in it."""
    a, b = get_agent(slug), store.brand()

    def esc(v):
        return (str(v or '').replace('\\', '\\\\').replace(',', '\\,')
                .replace(';', '\\;').replace('\n', ' '))

    first, _, last = (a['name'] or '').rpartition(' ')
    digits = ''.join(ch for ch in (a['phone'] or '') if ch.isdigit())[-10:]
    lines = ['BEGIN:VCARD', 'VERSION:3.0', f'N:{esc(last)};{esc(first)};;;', f"FN:{esc(a['name'])}",
             f"ORG:{esc(b.get('name'))}", f"TITLE:{esc('Broker' if a['is_broker'] else (a['title'] or 'Realtor®'))}"]
    if digits:
        lines.append(f'TEL;TYPE=CELL,VOICE:+1{digits}')
    if a['email']:
        lines.append(f"EMAIL;TYPE=WORK:{a['email']}")
    lines.append('URL:' + absolute('agent_page', slug=slug))
    if b.get('address'):
        lines.append(f"ADR;TYPE=WORK:;;{esc(b['address'])};;;;")
    if a['license_no']:
        lines.append(f"NOTE:Florida Real Estate License {esc(a['license_no'])}")
    path = os.path.join(store.PHOTO_DIR, a['photo']) if a['photo'] else (
        os.path.join(app.static_folder, 'broker-jpc.jpg') if a['is_broker'] else '')
    if path.lower().endswith(('.jpg', '.jpeg')) and os.path.exists(path):
        with open(path, 'rb') as fh:
            lines.append('PHOTO;ENCODING=b;TYPE=JPEG:' + base64.b64encode(fh.read()).decode())
    out = []
    for line in lines:                       # long lines are folded, as the format asks
        out.append(line[:74])
        out += [' ' + line[i:i + 73] for i in range(74, len(line), 73)]
    return Response('\r\n'.join(out + ['END:VCARD', '']), content_type='text/vcard; charset=utf-8',
                    headers={'Content-Disposition': f'inline; filename="{a["slug"]}.vcf"'})


# ── The addresses printed on the cards ───────────────────────────────────────

@app.route('/property-search')
@app.route('/property-search/')
def old_search():
    """The address on the broker's card, from the site that was here before this one."""
    return redirect(url_for('idx_search', **request.args.to_dict()))


@app.route('/<name>')
def short_address(name):
    """constainrealty.com/nora-rondinel is what the QR on each card carries; /nora works too,
    as long as she is the only Nora."""
    name = name.lower()
    a = store.q('SELECT slug FROM agents WHERE slug=?', (name,), one=True)
    if not a and name.replace('-', '').isalnum():
        rows = store.q('SELECT slug FROM agents WHERE slug LIKE ?', (name + '-%',))
        a = rows[0] if len(rows) == 1 else None
    if not a:
        abort(404)
    return redirect(url_for('agent_page', slug=a['slug']))


def photo_data_uri(name):
    """The card travels on its own, so the face goes inside it."""
    if not name:
        return None
    if name.startswith(('http', 'data:')):
        return name
    path = os.path.join(store.PHOTO_DIR, name)
    if not os.path.exists(path):
        return None
    low = name.lower()
    kind = 'png' if low.endswith('.png') else ('webp' if low.endswith('.webp') else 'jpeg')
    with open(path, 'rb') as fh:
        return 'data:image/' + kind + ';base64,' + base64.b64encode(fh.read()).decode()


# ── The pages they share ─────────────────────────────────────────────────────

def page_row(slug):
    p = store.q("""SELECT p.*, a.name agent_name, a.phone agent_phone, a.email agent_email,
                   a.photo agent_photo, a.title agent_title, a.license_no
                   FROM pages p LEFT JOIN agents a ON a.slug=p.agent_slug WHERE p.slug=?""",
                (slug,), one=True)
    if not p:
        abort(404)
    return p


@app.route('/p/<slug>', methods=['GET', 'POST'])
def landing_page(slug):
    p = page_row(slug)
    if request.method == 'POST':
        take_lead(kind='landing', agent_slug=p['agent_slug'],
                  source=f"{p['title']} — {p['address'] or p['city'] or ''}".strip(' —'))
        return redirect(url_for('landing_page', slug=slug, thanks=1))
    store.seen('p/' + slug)
    shots = [n for n in ([p['photo']] + (p['photos'] or '').split(',')) if n]
    return render_template('public_landing.html', p=p, shots=shots, timeframes=timeframes(),
                           thanks=request.args.get('thanks'))


@app.route('/p/<slug>/ask', methods=['POST'])
def landing_ask(slug):
    p = page_row(slug)
    question = ((request.json or {}).get('q') if request.is_json else request.form.get('q')) or ''
    answer = concierge_answer(p, question[:300])
    who = (p['agent_name'] or store.brand()['name']).split(' ')[0]
    fallback = (f'Esa es para {who}. Déjeme su nombre y teléfono aquí abajo y {who} le responde hoy, '
                'con la cifra exacta y no con una suposición.' if lang() == 'es' else
                f'That one is for {who}. Leave your name and phone just below and {who} answers you '
                'today — with the exact figure, not a guess.')
    return {'answer': answer or fallback, 'handoff': not answer}


# ── The open house at the door ───────────────────────────────────────────────

@app.route('/p/oh/<token>', methods=['GET', 'POST'])
def open_house_signin(token):
    oh = store.q("""SELECT o.*, a.name agent_name, a.phone agent_phone, a.license_no
                    FROM open_houses o LEFT JOIN agents a ON a.slug=o.agent_slug WHERE o.token=?""",
                 (token,), one=True)
    if not oh:
        abort(404)
    if request.method == 'POST':
        where = oh['address'] or oh['title'] or 'open house'
        take_lead(kind='open_house', agent_slug=oh['agent_slug'],
                  source=f'Open house — {where}')
        return redirect(url_for('open_house_signin', token=token, thanks=1))
    return render_template('public_signin.html', oh=oh, timeframes=timeframes(),
                           thanks=request.args.get('thanks'))


# ── Whoever writes in ────────────────────────────────────────────────────────

def take_lead(kind, source, agent_slug=None):
    f = request.form
    if not (f.get('name') or '').strip():
        return
    # The hidden box filled in means a robot. So does a form with no way to answer it.
    if f.get('company_url') or not ((f.get('phone') or '').strip() or (f.get('email') or '').strip()):
        return
    lead = dict(kind=kind, source=source, agent_slug=agent_slug,
                name=f.get('name', '')[:120], email=f.get('email', '')[:160],
                phone=f.get('phone', '')[:40], message=(f.get('message') or f.get('notes') or '')[:1200],
                timeframe=f.get('timeframe', '')[:12],
                working_with_agent=f.get('working_with_agent', '')[:12],
                asked=(f.get('asked') or '')[:2000])
    # At an open house the person is standing there; everywhere else a robot may be writing.
    lead['spam'] = '' if kind == 'open_house' else spam.reason(lead['name'], lead['email'], lead['phone'],
                                                               lead['message'], touched=f.get('seen') == '1')
    store.add_lead(**lead)
    if not lead['spam']:
        try:
            alert.new_lead(lead)
        except Exception as e:                    # the lead is already safe; the visitor never sees this
            print('alert failed:', type(e).__name__, flush=True)


@app.before_request
def daily_spam():
    if request.endpoint not in ('static', None) and datetime.now().hour >= 12:
        try:
            alert.spam_digest()
        except Exception as e:
            print('digest failed:', type(e).__name__, flush=True)


# ── The two doors the office uses ────────────────────────────────────────────

def keyed():
    return bool(SYNC_KEY) and request.headers.get('X-Sync-Key') == SYNC_KEY


@app.route('/sync/push', methods=['POST'])
def sync_push():
    """The office publishes. Everything it sends replaces what was published before."""
    if not keyed():
        abort(403)
    bundle = json.loads(request.form['bundle']) if 'bundle' in request.form else (request.json or {})
    saved = 0
    for f in request.files.getlist('photos'):
        if f and f.filename and store.save_photo(os.path.basename(f.filename), f.read()):
            saved += 1
    store.publish(bundle)
    return {'ok': True, 'photos': saved, 'have': len(store.photo_names())}


@app.route('/sync/leads')
def sync_leads():
    """The office collects. Nothing is deleted here until the office says it has them."""
    if not keyed():
        abort(403)
    take = request.args.get('take')
    if take:
        return {'ok': True, 'marked': store.mark_collected([int(i) for i in take.split(',') if i.isdigit()])}
    return {'leads': store.uncollected()}


@app.route('/sync/photos')
def sync_photos():
    """Which photos are already here, so the office only uploads what is missing."""
    if not keyed():
        abort(403)
    return {'photos': sorted(store.photo_names())}


@app.route('/sync/report')
def sync_report():
    """What the office shows the broker: is each page up, is anyone looking, did anyone write."""
    if not keyed():
        abort(403)
    hits = {r['slug']: r['n'] for r in store.q('SELECT slug, SUM(n) n FROM hits GROUP BY slug')}
    leads, taken = {}, {}
    for r in store.q('SELECT agent_slug, COUNT(*) n, SUM(collected) c FROM leads WHERE COALESCE(spam,\'\')=\'\' GROUP BY agent_slug'):
        leads[r['agent_slug'] or ''] = r['n']
        taken[r['agent_slug'] or ''] = r['c'] or 0
    agents = []
    for a in store.q('SELECT * FROM agents ORDER BY is_broker DESC, name'):
        agents.append({
            'slug': a['slug'], 'name': a['name'],
            'has_photo': bool(a['photo']), 'has_license': bool(a['license_no']),
            'has_phone': bool(a['phone']),
            'listings': store.q('SELECT COUNT(*) n FROM listings WHERE agent_slug=?', (a['slug'],), one=True)['n'],
            'pages': store.q('SELECT COUNT(*) n FROM pages WHERE agent_slug=?', (a['slug'],), one=True)['n'],
            'visits': hits.get('a/' + a['slug'], 0),
            'leads': leads.get(a['slug'], 0), 'collected': taken.get(a['slug'], 0),
        })
    return {'published_at': store.office('published_at'),
            'office_leads': leads.get('', 0), 'office_collected': taken.get('', 0),
            'listings': store.q('SELECT COUNT(*) n FROM listings', one=True)['n'],
            'pages': store.q('SELECT COUNT(*) n FROM pages', one=True)['n'],
            'market': store.q('SELECT COUNT(*) n FROM market', one=True)['n'],
            'waiting': store.q("SELECT COUNT(*) n FROM leads WHERE collected=0 AND COALESCE(spam,'')=''", one=True)['n'],
            'spam': store.q("SELECT COUNT(*) n FROM leads WHERE COALESCE(spam,'')!=''", one=True)['n'],
            'agents': agents}


@app.route('/healthz')
def healthz():
    return {'ok': True, 'published': store.office('published_at'),
            'agents': len(store.q('SELECT slug FROM agents'))}


# ── The concierge, the same one the office wrote ─────────────────────────────

def money_text(v):
    return f'${v:,.0f}' if v else ''


CONCIERGE = [
    (('vale mi casa', 'vale mi', 'mi casa', 'mi propiedad', 'vender', 'sell my', 'valuation',
      'avaluo', 'avalúo', 'tasacion', 'tasación'), 'valuation'),
    (('cuarto', 'habitacion', 'habitación', 'recamara', 'recámara', 'dormitorio', 'bed'), 'beds'),
    (('baño', 'bano', 'bath'), 'baths'),
    (('metro', 'pies', 'tamaño', 'tamano', 'size', 'sqft', 'square feet', 'grande'), 'sqft'),
    (('donde', 'dónde', 'direccion', 'dirección', 'ubica', 'zona', 'where', 'address', 'located'), 'where'),
    (('ver', 'visita', 'cita', 'mostrar', 'showing', 'tour', 'visit', 'appointment', 'see it'), 'showing'),
    (('enganche', 'inicial', 'down', 'credito', 'crédito', 'prestamo', 'préstamo', 'mortgage',
      'financia', 'loan', 'banco', 'qualify', 'calific', 'requisito'), 'finance'),
    (('disponible', 'vendida', 'rentada', 'available', 'still'), 'available'),
    (('precio', 'cuesta', 'vale', 'cuanto', 'cuánto', 'price', 'cost', 'asking', 'how much'), 'price'),
    (('hoa', 'mantenimiento', 'condominio', 'association'), 'ask_agent'),
    (('impuesto', 'tax', 'predial'), 'ask_agent'),
    (('mascota', 'perro', 'gato', 'pet'), 'ask_agent'),
    (('parqueo', 'estacionamiento', 'garaje', 'parking', 'garage'), 'ask_agent'),
]


def concierge_answer(p, question):
    q = (question or '').lower()
    who = (p['agent_name'] or store.brand()['name']).split(' ')[0]
    es = lang() == 'es'
    price, beds, baths, sqft = p['price'], p['beds'], p['baths'], p['sqft']
    where = ', '.join(x for x in [p['address'], p['city']] if x)
    down = money_text(price * 0.2) if price else ''

    def say(topic):
        if topic == 'valuation':
            return (f'{who} lo calcula con las ventas reales de su calle, no con un estimado de internet. '
                    'Déjeme sus datos y lo tiene esta semana, sin compromiso.' if es else
                    f'{who} works it out from the real sales on your street, not an internet estimate. '
                    'Leave your details and you have it this week — no obligation.')
        if topic == 'price' and price:
            if es:
                extra = (f' Con un crédito convencional al 20% de enganche son unos {down} al cierre, '
                         'antes de impuestos y seguro.') if price > 50000 else ''
                return f'Está en {money_text(price)}.{extra}'
            extra = (f' On a conventional loan at 20% down that is about {down} at closing, '
                     'before taxes and insurance.') if price > 50000 else ''
            return f'It is listed at {money_text(price)}.{extra}'
        if topic == 'beds' and beds:
            return (f'{beds:g} recámaras' + (f' y {baths:g} baños.' if baths else '.')) if es else \
                   (f'{beds:g} bedrooms' + (f' and {baths:g} baths.' if baths else '.'))
        if topic == 'baths' and baths:
            return (f'{baths:g} baños' + (f', {beds:g} recámaras.' if beds else '.')) if es else \
                   (f'{baths:g} baths' + (f', {beds:g} bedrooms.' if beds else '.'))
        if topic == 'sqft' and sqft:
            return f'Unos {sqft:,.0f} pies cuadrados.' if es else f'About {sqft:,.0f} square feet.'
        if topic == 'where' and where:
            return (f'{where}. Dígame cuándo le queda bien y le agendo la cita con {who}.' if es else
                    f'{where}. Tell me when suits you and I will set the showing up with {who}.')
        if topic == 'available':
            return (f'Sí — hoy está en el mercado. {who} se lo confirma en un minuto.' if es else
                    f'Yes — it is on the market today. {who} confirms the latest in a minute.')
        if topic == 'showing':
            return (f'Claro. Déjeme su nombre y teléfono y {who} lo llama para acordar la hora, '
                    'hoy o mañana si quiere.' if es else
                    f'Yes. Leave your name and phone and {who} calls you to agree a time — '
                    'today or tomorrow if you want.')
        if topic == 'finance':
            if es:
                base = (f'Aquí la mayoría pone 20% de enganche, unos {down}, aunque hay programas '
                        'desde 3.5%. ') if price else ''
                return base + f'{who} le presenta a un prestamista que le cotiza en un día.'
            base = (f'Most buyers here put 20% down, about {down}, though there are programs '
                    'from 3.5%. ') if price else ''
            return base + f'{who} can introduce you to a lender who quotes you in a day.'
        if topic == 'ask_agent':
            return (f'Esa se la contesta {who} con la cifra exacta de esta propiedad — déjeme su '
                    'nombre y teléfono y la tiene hoy.' if es else
                    f'That one {who} should answer with the exact figure for this property — '
                    'leave your name and phone and you have it today.')
        return ''

    for words, topic in CONCIERGE:
        if any(w in q for w in words):
            answer = say(topic)
            if answer:
                return answer
    return ''


@app.errorhandler(404)
def not_found(_e):
    return render_template('oops.html'), 404


store.init()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 8030)), debug=True)
