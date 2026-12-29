# -*- coding: utf-8 -*-
"""The market section, kept current by the site itself.

Every morning it asks the MLS for the closings of the last complete months and works the figures out
again, because agents keep reporting closings for weeks after a month ends. Only the totals are kept:
no listing, no address, no price of any one house.

    python market_auto.py         # do it now, and print what came out
"""
import json
import statistics
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import idx
import store

MIAMI = ZoneInfo('America/New_York')
AREA, COUNTY = 'Miami-Dade', 'Miami-Dade County'
HISTORY, AGAIN = 14, 3          # months the first time; months gone over again each day
MIN_SALES = 50                  # below this a median says more about the sample than the market
HOUR = 6
FIELDS = ('median_price', 'closed_sales', 'days_on_market', 'months_inventory', 'ppsf')

SCHEMA = '''CREATE TABLE IF NOT EXISTS market_auto (period TEXT, area TEXT, median_price REAL, closed_sales INTEGER,
  days_on_market REAL, months_inventory REAL, ppsf REAL, updated_at TEXT, PRIMARY KEY (period, area))'''


def today():
    return datetime.now(MIAMI).date()


def months(n, day):
    """[(YYYY-MM, first day, last day)] ending with the last complete month. A month waits until the 5th of
    the next one: on the 1st half its closings are still unreported and it would look like a crash."""
    out, end = [], (day - timedelta(days=4)).replace(day=1) - timedelta(days=1)
    for _ in range(n):
        first = end.replace(day=1)
        out.append((f'{first:%Y-%m}', first.isoformat(), end.isoformat()))
        end = first - timedelta(days=1)
    return out[::-1]


def ask(url, tries=4):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + idx.TOKEN, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or n == tries - 1:
                raise
        except Exception:
            if n == tries - 1:
                raise
        time.sleep(3 * 2 ** n)


def url_for(**q):
    return idx.BASE.rstrip('/') + '/Property?' + urllib.parse.urlencode({'$' + k: v for k, v in q.items()})


def median(values):
    vals = [float(v) for v in values if v not in (None, '') and float(v) > 0]
    return round(statistics.median(vals), 2) if vals else None


def month(period, first, last):
    url = url_for(filter=f"StandardStatus eq 'Closed' and CountyOrParish eq '{COUNTY}' and PropertyType eq 'Residential' "
                         f'and CloseDate ge {first} and CloseDate le {last}', select='ClosePrice,DaysOnMarket,LivingArea', top=200, count='true')
    rows, total = [], None
    while url:
        page = ask(url)
        total = page.get('@odata.count') if total is None else total
        rows += page.get('value', [])
        url = page.get('@odata.nextLink')
        if len(rows) > 12000:
            raise RuntimeError('more closings than Miami-Dade has in a month')
        time.sleep(.2)
    if total and len(rows) < total * .98:
        raise RuntimeError(f'only {len(rows)} of {total} arrived')      # half a month is worse than yesterday's
    if len(rows) < MIN_SALES:
        return None
    ppsf = [float(r['ClosePrice']) / float(r['LivingArea']) for r in rows
            if r.get('ClosePrice') and r.get('LivingArea') and float(r['LivingArea']) > 100]
    return {'period': period, 'median_price': median(r.get('ClosePrice') for r in rows), 'closed_sales': len(rows),
            'days_on_market': median(r.get('DaysOnMarket') for r in rows), 'ppsf': median(ppsf)}


def refresh():
    c = store.conn(); c.execute(SCHEMA); c.commit()
    have = {r['period']: dict(r) for r in c.execute('SELECT * FROM market_auto WHERE area=?', (AREA,))}
    c.close()
    span = months(HISTORY, today())
    done = []
    for i, m in enumerate(span):
        if m[0] in have and i < len(span) - AGAIN:
            continue
        row = month(*m)
        old = have.get(m[0])
        if not row or (old and row['closed_sales'] < old['closed_sales'] * .7):
            print('market:', m[0], 'left as it was', flush=True)         # closings do not disappear; a feed can hiccup
            continue
        done.append(row)
    for r in done:
        have[r['period']] = {**have.get(r['period'], {}), **r}
    recent = [have[p]['closed_sales'] for p, _, _ in span[-12:] if p in have]
    active = ask(url_for(filter=f"StandardStatus eq 'Active' and CountyOrParish eq '{COUNTY}' and PropertyType eq 'Residential'",
                         count='true', top=1, select='ListingId')).get('@odata.count')
    last = span[-1][0]
    c = store.conn()
    stamp = datetime.now(MIAMI).strftime('%Y-%m-%d %H:%M')
    for r in done:
        c.execute('''INSERT INTO market_auto (period,area,median_price,closed_sales,days_on_market,ppsf,updated_at) VALUES (?,?,?,?,?,?,?)
                     ON CONFLICT(period,area) DO UPDATE SET median_price=excluded.median_price, closed_sales=excluded.closed_sales,
                     days_on_market=excluded.days_on_market, ppsf=excluded.ppsf, updated_at=excluded.updated_at''',
                  (r['period'], AREA, r['median_price'], r['closed_sales'], r['days_on_market'], r['ppsf'], stamp))
    if active and recent and last in have:                              # inventory is today's, so it sits on the latest month
        c.execute('UPDATE market_auto SET months_inventory=? WHERE period=? AND area=?', (round(active / (sum(recent) / len(recent)), 1), last, AREA))
    c.execute("INSERT OR REPLACE INTO office (key, value) VALUES ('market_done', ?)", (today().isoformat(),))
    c.commit(); c.close()
    print(f'market: {len(done)} months worked out, {active} active', flush=True)
    return done


def rows():
    """What the site worked out, or nothing if it has gone stale and the office's figures should show."""
    c = store.conn(); c.execute(SCHEMA)
    out = [dict(r) for r in c.execute('SELECT * FROM market_auto WHERE area=? ORDER BY period', (AREA,))]
    c.close()
    if len(out) < 6 or out[-1]['period'] < months(2, today())[0][0]:
        return []
    return out


def loop():
    failed = 0
    while True:
        try:
            now = datetime.now(MIAMI)
            told = store.office('market_done')
            if idx.configured() and (not rows() or (told != now.date().isoformat() and now.hour >= HOUR)):
                refresh()
            failed = 0
        except Exception:
            failed += 1
            traceback.print_exc()
        time.sleep(min(600 * 2 ** failed, 4 * 3600))


def start():
    threading.Thread(target=loop, name='market', daemon=True).start()


if __name__ == '__main__':
    store.init()
    for r in refresh():
        print(r)
