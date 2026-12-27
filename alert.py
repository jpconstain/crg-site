# -*- coding: utf-8 -*-
"""Tells the agent and the broker that somebody wrote, the moment they write.

The site sends it itself, so it arrives with the office computer off. Without RESEND_API_KEY nothing
is sent and the lead is still kept for the office to collect.
"""
import json
import os
import re
import threading
import time
import urllib.request
from collections import deque
from html import escape

import store

KEY = lambda: os.environ.get('RESEND_API_KEY', '').strip()
FROM = os.environ.get('ALERT_FROM', 'Constain Realty Group <leads@constainrealty.com>')
WHEN = {'now': 'Ya mismo', '3m': 'En los próximos tres meses', '6m': 'De tres a seis meses', 'look': 'Solo mirando'}
sent = deque(maxlen=30)                          # if robots get past the filter, the mailbox does not drown


def post(payload):
    req = urllib.request.Request('https://api.resend.com/emails', data=json.dumps(payload).encode(), method='POST',
                                 headers={'Authorization': 'Bearer ' + KEY(), 'Content-Type': 'application/json', 'User-Agent': 'crg-site/1.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status


def deliver(payload):
    for wait in (0, 5, 30):
        time.sleep(wait)
        try:
            return post(payload)
        except Exception as e:                   # never the key, never the client: only what failed
            print('alert not sent:', type(e).__name__, getattr(e, 'code', ''), flush=True)
            if getattr(e, 'code', 0) in (400, 401, 403, 422):
                return None


def one_line(s, n=120):
    return re.sub(r'\s+', ' ', str(s or '')).strip()[:n]


def letter(lead, agent, broker):
    phone = one_line(lead.get('phone'), 40)
    digits = re.sub(r'\D', '', phone)
    wa = '1' + digits if len(digits) == 10 else digits
    row = lambda k, v: f'<tr><td style="padding:6px 14px 6px 0;color:#7B7366;vertical-align:top">{k}</td><td style="padding:6px 0">{v}</td></tr>' if v else ''
    mail = one_line(lead.get('email'), 160)
    rows = (row('Nombre', f"<b>{escape(one_line(lead['name']))}</b>")
            + row('Teléfono', f'<a href="tel:{"+" if phone.startswith("+") else ""}{digits}">{escape(phone)}</a>' if digits else escape(phone))
            + row('Correo', escape(mail)) + row('Viene de', escape(one_line(lead.get('source'), 200)))
            + row('Cuándo', WHEN.get(lead.get('timeframe') or '', ''))
            + row('Mensaje', escape((lead.get('message') or '').strip()).replace('\n', '<br>'))
            + row('Preguntó', escape((lead.get('asked') or '').strip()).replace('\n', '<br>'))
            + row('Agente', escape(agent['name']) if agent else ''))
    button = (f'<p style="margin:20px 0"><a href="https://wa.me/{wa}" style="background:#151413;color:#fff;padding:12px 20px;text-decoration:none">'
              f'Escribirle por WhatsApp</a></p>') if 10 <= len(wa) <= 15 else ''
    return (f'<div style="font-family:Helvetica,Arial,sans-serif;font-size:15px;color:#151413;line-height:1.5"><h2 style="font-weight:500;margin:0 0 12px">'
            f'Nuevo lead</h2><table style="border-collapse:collapse">{rows}</table>{button}'
            f'<p style="color:#7B7366;font-size:12px">{escape(broker.get("name") or "")} · constainrealty.com</p></div>')


def new_lead(lead):
    if not KEY():
        return False
    if len(sent) == sent.maxlen and time.time() - sent[0] < 3600:
        print('alert held: more than 30 in an hour', flush=True)
        return False
    sent.append(time.time())
    office = store.brand()
    agent = store.q('SELECT * FROM agents WHERE slug=?', (lead.get('agent_slug') or '',), one=True)
    broker = (office.get('email') or '').strip()
    to = (agent['email'] or '').strip() if agent else ''
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.\w+', to):
        to = broker
    if not to:
        return False
    payload = {'from': FROM, 'to': [to], 'subject': f"Nuevo lead: {one_line(lead['name'], 60)} — {one_line(lead.get('source'), 70)}",
               'html': letter(lead, agent, office)}
    if broker and broker.lower() != to.lower():
        payload['cc'] = [broker]
    if re.fullmatch(r'[^@\s<>,;"]+@[^@\s<>,;"]+\.\w+', (lead.get('email') or '').strip()):
        payload['reply_to'] = lead['email'].strip()
    threading.Thread(target=deliver, args=(payload,), daemon=True).start()
    return True


def spam_digest():
    """Once a day, what was put aside, so a real client stuck there is seen. Links are shown broken on purpose."""
    today = time.strftime('%Y-%m-%d')
    if not KEY() or store.office('spam_told') == today:
        return
    c = store.conn()
    c.execute("INSERT OR REPLACE INTO office (key, value) VALUES ('spam_told', ?)", (today,))
    rows = [dict(r) for r in c.execute("SELECT * FROM leads WHERE COALESCE(spam,'')!='' AND told=0 ORDER BY id LIMIT 100")]
    c.execute("UPDATE leads SET told=1 WHERE COALESCE(spam,'')!=''")
    c.commit(); c.close()
    broker = (store.brand().get('email') or '').strip()
    if not rows or not broker:
        return
    dull = lambda s, n: escape(one_line(s, n)).replace('http', 'hxxp').replace('.', '.&#8203;')
    body = ''.join(f"<tr><td style='padding:6px 12px 6px 0'>{dull(r['name'], 40)}</td><td style='padding:6px 12px 6px 0'>{dull(r['phone'], 24)}</td>"
                   f"<td style='padding:6px 12px 6px 0'>{escape(r['spam'])}</td><td style='padding:6px 0;color:#7B7366'>{dull(r['message'], 110)}</td></tr>" for r in rows)
    payload = {'from': FROM, 'to': [broker], 'subject': f'Spam apartado: {len(rows)}',
               'html': f"<div style='font-family:Helvetica,Arial,sans-serif;font-size:13px'><p>No te avisé de estos porque parecen robots. Si ves un cliente real, llámalo.</p><table>{body}</table></div>"}
    threading.Thread(target=deliver, args=(payload,), daemon=True).start()
