# -*- coding: utf-8 -*-
"""The realtor's digital card — the office's own card, with the realtor's details in it.

The design is not rebuilt here. `cardkit/crg-card.html` is the office's real card, exactly as it
is published, and that page draws itself from a single `const CARD = {…}` object. So a card for
another realtor is the same file with that object swapped. Nothing about the layout, the QR, the
vCard or the wording changes — only whose card it is.
"""
import json
import os
import re

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cardkit', 'crg-card.html')
CARD_BLOCK = re.compile(r'const CARD = \{.*?\n\};', re.S)
TITLE_TAG = re.compile(r'<title>.*?</title>', re.S)


ACCENTS = str.maketrans('áàäâãéèëêíìïîóòöôõúùüûñçÁÀÄÂÃÉÈËÊÍÌÏÎÓÒÖÔÕÚÙÜÛÑÇ',
                        'aaaaaeeeeiiiiooooouuuuncAAAAAEEEEIIIIOOOOOUUUUNC')


def slugify(name):
    """Peña becomes pena, not pe-a: the accent goes, the letter stays."""
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').translate(ACCENTS).lower()).strip('-')
    return s or 'agent'


def template_card():
    """The data the published card carries today — used for anything the office does not override."""
    try:
        raw = CARD_BLOCK.search(open(TEMPLATE, encoding='utf-8').read()).group(0)
    except (OSError, AttributeError):
        return {}
    out = {}
    for key, value in re.findall(r'(\w+):\s*"([^"]*)"', raw):
        out[key] = value
    areas = re.search(r'areas:\s*\[(.*?)\]', raw, re.S)
    if areas:
        out['areas'] = re.findall(r'"([^"]*)"', areas.group(1))
    return out


def card_data(agent, brand, photo=None):
    """Fill the office card's own fields with this realtor's details."""
    base = template_card()
    digits = lambda v: re.sub(r'\D', '', v or '')
    parts = (agent['name'] or '').split()
    first, last = (' '.join(parts[:-1]), parts[-1]) if len(parts) > 1 else ((parts[0] if parts else ''), '')
    phone = digits(agent['phone'])
    areas = [a.strip() for a in (agent['areas'] or '').split(',') if a.strip()]
    data = dict(base)
    data.update({
        'first': first,
        'last': last,
        'company': brand.get('name') or base.get('company', ''),
        'license': agent['license_no'] or '',
        'phone': ('+1' + phone[-10:]) if phone else '',
        'phoneDisplay': agent['phone'] or '',
        'whatsapp': digits(agent['whatsapp']) or (('1' + phone[-10:]) if phone else ''),
        'email': agent['email'] or '',
        'website': brand.get('website') and _url(brand['website']) or base.get('website', ''),
        'instagram': (agent['instagram'] or '').lstrip('@') or base.get('instagram', ''),
        'address': brand.get('address') or base.get('address', ''),
        'url': f"{_url(brand.get('website', ''))}/{agent['slug'] or slugify(agent['name'])}"
               if brand.get('website') else base.get('url', ''),
        'areas': areas or base.get('areas', []),
    })
    # The card's "search properties" button goes to this realtor's own MLS search, so a
    # client who scans the card lands on their page and their leads come back to them.
    # Where the public actually reaches the site. Until the domain is moved across this is
    # not the same as the brand's website, and every card has to carry the one that works.
    site = _url(brand.get('public_site') or brand.get('website', '')) or base.get('website', '')
    slug = agent['slug'] or slugify(agent['name'])
    if site:
        data['search'] = f'{site}/buscar/{slug}' if not agent['is_broker'] else f'{site}/buscar'
        data['valuation'] = base.get('valuation') or f'{site}/p/a/{slug}'
    # A sales associate is not a broker. The card's own wording says "Broker & Founder",
    # "Real Estate Broker · FL" and "Licensed Real Estate Broker" — true of the broker and
    # a misstatement of licence status on anybody else's card, which is a DBPR matter and
    # not a matter of taste. Their cards carry their own role instead.
    if not agent['is_broker']:
        title = (agent['title'] or '').strip()
        data['roles'] = {
            'es': {'role': title or 'Asesor inmobiliario',
                   'specH': 'FICHA DEL AGENTE',
                   'sTypeV': 'Asociado de ventas · FL',
                   'badge': 'Asociado licenciado',
                   'legal': 'Licensed Real Estate Sales Associate'},
            'en': {'role': title or 'Realtor®',
                   'specH': 'AGENT SPEC SHEET',
                   'sTypeV': 'Sales Associate · FL',
                   'badge': 'Licensed Sales Associate',
                   'legal': 'Licensed Real Estate Sales Associate'},
        }
        # And nothing of the broker's own bleeds onto their card: no areas they never
        # claimed, no Instagram that is not theirs.
        data['areas'] = areas
        data['instagram'] = (agent['instagram'] or '').lstrip('@')
    if photo:
        data['photo'] = photo
    elif not agent['is_broker']:
        data['photo'] = ''                       # never another realtor's face on their card
    return data


def _url(site):
    site = (site or '').strip().rstrip('/')
    if site and not site.startswith('http'):
        site = 'https://' + site
    return site


def render(agent, brand, photo=None):
    page = open(TEMPLATE, encoding='utf-8').read()
    data = card_data(agent, brand, photo)
    block = 'const CARD = ' + json.dumps(data, ensure_ascii=False, indent=2) + ';'
    page = CARD_BLOCK.sub(lambda _: block, page, count=1)
    name = f"{data['first']} {data['last']}".strip()
    page = TITLE_TAG.sub(f"<title>{name} | {data.get('company', '')}</title>", page, count=1)
    return page
