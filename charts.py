# -*- coding: utf-8 -*-
"""The market, turned into something you can see in a second.

Geometry only: the numbers come from what the broker loaded in the office. If a month is
missing a figure the line simply skips it, and if nothing is loaded the page shows no chart
at all rather than a flat zero that would read as a claim.
"""
MONTHS_ES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']
MONTHS_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


LONG_ES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
LONG_EN = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']


def long_label(period, es=True):
    try:
        y, m = period.split('-')[:2]
        return f'{LONG_ES[int(m) - 1]} de {y}' if es else f'{LONG_EN[int(m) - 1]} {y}'
    except Exception:
        return period


def label(period, es=True):
    try:
        y, m = period.split('-')[:2]
        return f"{(MONTHS_ES if es else MONTHS_EN)[int(m) - 1]} {y}"
    except Exception:
        return period


def series(rows, field, w=660, h=190, pad=14):
    """A line across the months, as a path and the dots on it."""
    pts = [(r['period'], r[field]) for r in rows if r[field] is not None]
    if len(pts) < 2:
        return None
    values = [v for _, v in pts]
    lo, hi = min(values), max(values)
    span = (hi - lo) or (hi or 1)
    lo, hi = lo - span * .18, hi + span * .18
    step = (w - pad * 2) / (len(pts) - 1)
    xy = [(pad + i * step, h - pad - (v - lo) / (hi - lo) * (h - pad * 2))
          for i, (_, v) in enumerate(pts)]
    d = 'M' + ' L'.join(f'{x:.1f} {y:.1f}' for x, y in xy)
    area = d + f' L{xy[-1][0]:.1f} {h} L{xy[0][0]:.1f} {h} Z'
    return {'d': d, 'area': area, 'dots': [{'x': x, 'y': y, 'v': v, 'p': p}
                                           for (x, y), (p, v) in zip(xy, pts)],
            'first': pts[0], 'last': pts[-1], 'w': w, 'h': h,
            'change': (pts[-1][1] - pts[0][1]) / pts[0][1] * 100 if pts[0][1] else 0}


def bars(rows, field, w=660, h=190, pad=14):
    pts = [(r['period'], r[field]) for r in rows if r[field] is not None]
    if not pts:
        return None
    hi = max(v for _, v in pts) or 1
    slot = (w - pad * 2) / len(pts)
    bw = min(slot * .56, 34)
    out = []
    for i, (p, v) in enumerate(pts):
        bh = (v / hi) * (h - pad * 2)
        out.append({'x': pad + i * slot + (slot - bw) / 2, 'y': h - pad - bh,
                    'w': bw, 'h': bh, 'v': v, 'p': p})
    return {'bars': out, 'w': w, 'h': h, 'last': pts[-1], 'first': pts[0]}


def snapshot(rows):
    """The month on top, and how it compares with the same month a year before."""
    if not rows:
        return None
    rows = sorted(rows, key=lambda r: r['period'])
    now = rows[-1]
    year_ago = next((r for r in rows if r['period'][:4] == str(int(now['period'][:4]) - 1)
                     and r['period'][5:7] == now['period'][5:7]), None)
    out = {'period': now['period'], 'area': now['area']}
    for f in ('median_price', 'closed_sales', 'days_on_market', 'months_inventory', 'ppsf'):
        old = year_ago[f] if year_ago else None
        out[f] = {'now': now[f],
                  'yoy': ((now[f] - old) / old * 100) if (now[f] is not None and old) else None}
    return out
