# -*- coding: utf-8 -*-
"""The MLS search the public sees.

This is an IDX feed, so the licence rules travel with every record and are enforced here,
not in a document: only Active listings that participate in IDX are shown, the listing
office is always named, and an address the MLS asks us to withhold is never printed.

Nothing is written down. An answer is kept in memory for ten minutes, so the same page does
not ask the MLS the same question for every visitor, and then it is thrown away.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get('MLS_BASE_URL', 'https://api.bridgedataoutput.com/api/v2/OData/miamire')
TOKEN = os.environ.get('MLS_TOKEN', '')
PAGE = 12
TIMEOUT = 25

SELECT = ','.join([
    'ListingKey', 'ListingId', 'StandardStatus', 'ListPrice', 'UnparsedAddress', 'City',
    'StateOrProvince', 'PostalCode', 'PropertyType', 'PropertySubType', 'BedroomsTotal',
    'BathroomsTotalInteger', 'LivingArea', 'YearBuilt', 'PublicRemarks', 'SubdivisionName',
    'PhotosCount', 'ListOfficeName', 'ListAOR', 'DaysOnMarket',
    'IDXParticipationYN', 'InternetEntireListingDisplayYN', 'InternetAddressDisplayYN',
])


def configured():
    return bool(TOKEN and BASE)


def _quote(v):
    return "'" + str(v).replace("'", "''") + "'"


CACHE_SECONDS = 600
_cache, _lock = {}, threading.Lock()


def _get(params, select=SELECT):
    """One question to the MLS. The same question within ten minutes gets the same answer."""
    key = (select, tuple(sorted((k, str(v)) for k, v in params.items())))
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = _fetch(params, select)
    with _lock:
        for k in [k for k, v in _cache.items() if now - v[0] >= CACHE_SECONDS]:
            del _cache[k]
        if len(_cache) >= 300:
            _cache.clear()
        _cache[key] = (now, data)
    return data


def _fetch(params, select):
    url = BASE.rstrip('/') + '/Property?' + urllib.parse.urlencode(dict(params, **{'$select': select}))
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + TOKEN,
                                               'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode())


# What the Miami feed actually carries, in the order people look for it.
SUBTYPES = [
    ('Condominium', 'Condominio', 'Condo'),
    ('Single Family Residence', 'Casa', 'Single family'),
    ('Townhouse', 'Townhouse', 'Townhouse'),
    ('Apartment', 'Apartamento', 'Apartment'),
    ('Villa', 'Villa', 'Villa'),
    ('Multi Family', 'Multifamiliar', 'Multi family'),
    ('Duplex', 'Dúplex', 'Duplex'),
]
ZIP = re.compile(r'^\d{5}$')
MLSNO = re.compile(r'^[A-Za-z]{1,2}\d{6,9}$')


def read_query(q):
    """What one box of free text means: a ZIP, an MLS number, or a place."""
    q = (q or '').strip()
    if not q:
        return {}
    if MLSNO.match(q):
        return {'mls_no': q.upper()}
    if ZIP.match(q):
        return {'zip': q}
    return {'place': q}


def build_filter(c):
    """Active, IDX-participating listings only — the rest never leaves the MLS."""
    parts = ["StandardStatus eq 'Active'"]
    kind = (c.get('kind') or '').strip()
    if kind == 'lease':
        parts.append("PropertyType eq 'Residential Lease'")
    elif kind == 'sale':
        parts.append("PropertyType eq 'Residential'")
    # One box: a place can be the city or the subdivision, and people type either.
    place = (c.get('place') or '').strip()
    if place:
        parts.append(f'(contains(City,{_quote(place)}) or contains(SubdivisionName,{_quote(place)}))')
    if c.get('city'):
        parts.append(f"contains(City,{_quote(c['city'].strip())})")
    if c.get('zip'):
        parts.append(f"PostalCode eq {_quote(c['zip'].strip())}")
    sub = (c.get('subtype') or '').strip()
    if sub in {t[0] for t in SUBTYPES}:
        parts.append(f'PropertySubType eq {_quote(sub)}')
    for field, key, op in (('ListPrice', 'min_price', 'ge'), ('ListPrice', 'max_price', 'le'),
                           ('BedroomsTotal', 'beds', 'ge'), ('BathroomsTotalInteger', 'baths', 'ge'),
                           ('LivingArea', 'min_sqft', 'ge'), ('YearBuilt', 'year_from', 'ge')):
        v = (c.get(key) or '').strip() if isinstance(c.get(key), str) else c.get(key)
        if v not in (None, ''):
            try:
                parts.append(f'{field} {op} {float(v):g}')
            except ValueError:
                pass
    return ' and '.join(parts)


def _publishable(r):
    def flag(name):
        v = r.get(name)
        return True if v is None else bool(v)
    return flag('IDXParticipationYN') and flag('InternetEntireListingDisplayYN')


def _shape(r):
    show_address = r.get('InternetAddressDisplayYN')
    show_address = True if show_address is None else bool(show_address)
    city = r.get('City') or ''
    return {
        'mls_no': r.get('ListingId') or r.get('ListingKey'),
        'key': r.get('ListingKey'),
        'price': r.get('ListPrice') or 0,
        # 61J2 is not what governs this — the MIAMI IDX licence is. An address the feed
        # marks as withheld is replaced by the area, never printed and never guessed at.
        'address': (r.get('UnparsedAddress') or '') if show_address else '',
        'area': r.get('SubdivisionName') or city,
        'city': city,
        'zip': r.get('PostalCode') or '',
        'kind': 'lease' if 'lease' in (r.get('PropertyType') or '').lower() else 'sale',
        'type': r.get('PropertySubType') or r.get('PropertyType') or '',
        'beds': r.get('BedroomsTotal'), 'baths': r.get('BathroomsTotalInteger'),
        'sqft': r.get('LivingArea'), 'year': r.get('YearBuilt'),
        'dom': r.get('DaysOnMarket'), 'photos': r.get('PhotosCount') or 0,
        'remarks': (r.get('PublicRemarks') or '')[:400],
        # Attribution is not optional under the licence.
        'office': r.get('ListOfficeName') or '',
        'aor': r.get('ListAOR') or '',
    }


def _first_photo(r):
    media = sorted(r.get('Media') or [], key=lambda m: m.get('Order') or 0)
    for m in media:
        if m.get('MediaURL'):
            return m['MediaURL']
    return ''


def search(criteria, page=1):
    """(rows, total). Rows the licence does not let us publish are dropped, not hidden.

    The cover photo rides along in the same request — one call per page, not one per card.
    """
    if not configured():
        raise RuntimeError('The MLS feed is not connected on this site yet.')
    params = {'$top': PAGE, '$skip': max(0, int(page) - 1) * PAGE, '$count': 'true',
              '$filter': build_filter(criteria),
              '$orderby': criteria.get('sort') or 'ModificationTimestamp desc'}
    data = _get(params, select=SELECT + ',Media')
    rows = []
    for r in data.get('value', []):
        if not _publishable(r):
            continue
        row = _shape(r)
        row['cover'] = _first_photo(r)
        rows.append(row)
    return rows, data.get('@odata.count')


def one(mls_no):
    if not configured():
        return None
    for field in ('ListingId', 'ListingKey'):
        try:
            data = _get({'$filter': f'{field} eq {_quote(mls_no)}', '$top': 1})
        except Exception:
            continue
        for r in data.get('value', []):
            if _publishable(r):
                return _shape(r)
    return None


def photos(listing, limit=100):
    """Pictures for an MLS number or a listing key — the feed is asked by both names."""
    listing = (str(listing or '')).strip()
    if not configured() or not listing:
        return []
    for field in ('ListingId', 'ListingKey'):
        try:
            data = _get({'$filter': f'{field} eq {_quote(listing)}', '$top': 1}, select='Media')
        except Exception:
            continue
        rows = data.get('value', [])
        if not rows:
            continue
        media = sorted(rows[0].get('Media') or [], key=lambda m: m.get('Order') or 0)
        urls = [m.get('MediaURL') for m in media if m.get('MediaURL')]
        if urls:
            return urls[:limit]
    return []


# What the office calls a luxury home. Change the number here and every page follows.
LUXURY_MIN = 2000000
LUXURY_TYPE = 'Single Family Residence'


def luxury(limit=6):
    """Luxury houses for sale in Miami-Dade right now: Active and cleared for IDX display."""
    return _shelf(["StandardStatus eq 'Active'", 'PhotosCount gt 9',
                   "CountyOrParish eq 'Miami-Dade County'", "PropertyType eq 'Residential'",
                   f'PropertySubType eq {_quote(LUXURY_TYPE)}', f'ListPrice ge {LUXURY_MIN}'], limit)


def featured(limit=6, kind=''):
    """What has just come on the market. For the front page, so it is never empty.

    Only listings with a photograph: a card with a grey box on the front page looks
    broken, and there are ninety thousand to choose from.
    """
    if not configured():
        return []
    # The office works Miami-Dade. Without this the newest listings come from Broward,
    # which is true but useless on the front page of a Miami brokerage.
    parts = ["StandardStatus eq 'Active'", 'PhotosCount gt 4',
             "CountyOrParish eq 'Miami-Dade County'"]
    if kind == 'lease':
        parts.append("PropertyType eq 'Residential Lease'")
    elif kind == 'sale':
        parts.append("PropertyType eq 'Residential'")
    else:
        parts.append("(PropertyType eq 'Residential' or PropertyType eq 'Residential Lease')")
    return _shelf(parts, limit)


def _shelf(parts, limit):
    if not configured():
        return []
    try:
        data = _get({'$top': limit * 2, '$filter': ' and '.join(parts),
                     '$orderby': 'ModificationTimestamp desc'}, select=SELECT + ',Media')
    except Exception:
        return []
    out = []
    for r in data.get('value', []):
        if not _publishable(r):
            continue
        row = _shape(r)
        row['cover'] = _first_photo(r)
        if not row['cover']:
            continue
        out.append(row)
        if len(out) >= limit:
            break
    return out


# ── The areas the office works ───────────────────────────────────────────────
# A page per place, because "casas en Doral" is what people type into Google —
# not "search". Each one is the same live feed with the city already chosen.
AREAS = [
    ('doral', 'Doral', 'Doral'),
    ('brickell', 'Brickell', 'Brickell'),
    ('aventura', 'Aventura', 'Aventura'),
    ('miami-beach', 'Miami Beach', 'Miami Beach'),
    ('coral-gables', 'Coral Gables', 'Coral Gables'),
    ('hialeah', 'Hialeah', 'Hialeah'),
    ('edgewater', 'Edgewater', 'Edgewater'),
    ('hialeah-gardens', 'Hialeah Gardens', 'Hialeah Gardens'),
    ('kendall', 'Kendall', 'Kendall'),
    # Left last on purpose: it is the whole city, not a neighbourhood.
    ('miami', 'Miami', 'Miami'),
]
AREA_BY_SLUG = {a[0]: a for a in AREAS}


def area_counts(slug_city):
    """How many are for sale and how many for lease right now, for the page's own header."""
    out = {}
    for kind, ptype in (('sale', 'Residential'), ('lease', 'Residential Lease')):
        # Brickell and Downtown are not cities, they are places inside Miami, so a page
        # for one has to look at the subdivision too or it comes back empty.
        flt = (f"StandardStatus eq 'Active' and PropertyType eq '{ptype}' "
               f"and (contains(City,{_quote(slug_city)}) "
               f"or contains(SubdivisionName,{_quote(slug_city)}))")
        try:
            out[kind] = _get({'$filter': flt, '$count': 'true', '$top': 1},
                             select='ListingId').get('@odata.count')
        except Exception:
            out[kind] = None
    return out
