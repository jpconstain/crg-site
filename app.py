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
import os
from datetime import datetime

from flask import (Flask, abort, redirect, render_template, request, send_file, url_for)

import cards
import charts
import store

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024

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
    return store.q('SELECT * FROM agents WHERE slug=?', (parts[0],), one=True)


def market_for_home():
    """The area with the longest run of months is the one the front page talks about."""
    areas = store.q('SELECT area, COUNT(*) n FROM market GROUP BY area ORDER BY n DESC LIMIT 1')
    if not areas:
        return None
    area = areas[0]['area']
    rows = [dict(r) for r in store.q('SELECT * FROM market WHERE area=? ORDER BY period', (area,))]
    rows = rows[-13:]
    es = lang() == 'es'
    return {'area': area, 'rows': rows, 'snapshot': charts.snapshot(rows),
            'price': charts.series(rows, 'median_price'),
            'sales': charts.bars(rows, 'closed_sales'),
            'labels': [charts.label(r['period'], es) for r in rows]}


@app.route('/lang/<code>')
def set_lang(code):
    """Each visitor chooses; the choice rides in a cookie, not in the address."""
    back = request.referrer or url_for('home')
    r = redirect(back)
    r.set_cookie('lang', 'en' if code == 'en' else 'es', max_age=60 * 60 * 24 * 365,
                 samesite='Lax')
    return r


@app.route('/', methods=['GET', 'POST'])
def home():
    a = agent_by_host()
    if a:
        return agent_page(a['slug'])
    if request.method == 'POST':
        take_lead(kind='office', source='La página de la oficina' if lang() == 'es' else 'The office page')
        return redirect(url_for('home', thanks=1))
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
    return render_template('home.html', agents=agents, listings=listings, places=places,
                           market=market_for_home(), timeframes=timeframes(),
                           thanks=request.args.get('thanks'),
                           closed=store.office('closed_year'), volume=store.office('volume_year'))


# ── A realtor's page ─────────────────────────────────────────────────────────

def get_agent(slug):
    a = store.q('SELECT * FROM agents WHERE slug=?', (slug,), one=True)
    if not a:
        abort(404)
    return a


@app.route('/p/a/<slug>', methods=['GET', 'POST'])
def agent_page(slug):
    a = get_agent(slug)
    if request.method == 'POST':
        take_lead(kind='agent', agent_slug=a['slug'],
                  source=(f"La página de {a['name']}" if lang() == 'es' else f"{a['name']}'s page"))
        return redirect(url_for('agent_page', slug=slug, thanks=1))
    store.seen('a/' + slug)
    return render_template('public_agent.html', a=a,
                           listings=store.q('SELECT * FROM listings WHERE agent_slug=? ORDER BY price DESC', (slug,)),
                           pages=store.q('SELECT slug, title, headline, kind FROM pages WHERE agent_slug=? LIMIT 4', (slug,)),
                           timeframes=timeframes(), thanks=request.args.get('thanks'),
                           card_url=url_for('agent_card_public', slug=slug))


@app.route('/p/a/<slug>/card')
def agent_card_public(slug):
    a = dict(get_agent(slug))
    a.setdefault('is_broker', 0)
    return cards.render(a, store.brand(), a.get('photo') or None)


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
    store.add_lead(kind=kind, source=source, agent_slug=agent_slug,
                   name=f.get('name', '')[:120], email=f.get('email', '')[:160],
                   phone=f.get('phone', '')[:40], message=(f.get('message') or f.get('notes') or '')[:1200],
                   timeframe=f.get('timeframe', '')[:12],
                   working_with_agent=f.get('working_with_agent', '')[:12],
                   asked=(f.get('asked') or '')[:2000])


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
