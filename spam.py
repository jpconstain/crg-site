# -*- coding: utf-8 -*-
"""Tells a robot from a person who wants a house. It never throws anything away: it only says why it doubts.

One hard sign is enough. The soft ones need company, because each of them alone could be a real client:
someone abroad, someone who left the message empty, someone who typed their phone without the area code.
"""
import re

LINK = re.compile(r'https?://|www\.|\[/?url|<\s*a\s|t\.me/|\b[a-z0-9-]{2,}\.(?:ru|top|xyz|shop|site|online|click|info|beer|fun|casino|bet|win|biz)\b', re.I)
OURS = re.compile(r'(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)*(?:constainrealty\.com|zillow\.com|realtor\.com|redfin\.com|trulia\.com|homes\.com|'
                  r'apartments\.com|compass\.com|miamirealtors\.com|onekeymls\.com|google\.com/maps|maps\.app\.goo\.gl)[^\s<>\]]*', re.I)
ROBOT_MAIL = re.compile(r'@(?:zapovedniki\.com|karamelka-mail\.\w+|sleezechic\.com|popnewmail\.com|prettymailhost\.com|\w*smtp\w*\.\w+|[\w.-]*leadgen\w*\.com|[\w.-]*leadgeneration\w*\.com)$', re.I)
SELLING = re.compile(r'(?:your|the) contact form|if i were a (?:real )?customer|free trial|your website.{0,40}(?:rank|traffic|seo)|'
                     r'\bseo\b|backlinks?|guest post|proof of payment|casino|1xbet|porn|viagra|крипт|казино', re.I)


def reason(name='', email='', phone='', message='', touched=True):
    """'' when it looks like a person; otherwise a short why."""
    words = ' '.join((name or '', message or ''))
    rest = OURS.sub(' ', words)
    if LINK.search(rest):
        return 'trae enlaces'
    letters = [c for c in words if c.isalpha()]
    cyr = sum('\u0400' <= c <= '\u04ff' for c in letters)
    if letters and cyr / len(letters) > .3:
        return 'alfabeto ruso'
    phone = (phone or '').strip()
    digits = re.sub(r'\D', '', phone)
    if phone and (re.search(r'[A-Za-z\[\]#]{3,}', re.sub(r'(?i)\b(?:ext|cell?|whatsapp|tel|mobile|casa|home|work)\b', '', phone)) or not 7 <= len(digits) <= 15):
        return 'teléfono imposible'
    if ROBOT_MAIL.search((email or '').strip()):
        return 'correo de robots'
    if SELLING.search(rest):
        return 'publicidad'
    soft = []
    if len(digits) == 11 and digits[0] == '8' and not phone.startswith('+'):
        soft.append('teléfono raro')
    if len(digits) in (7, 8, 9) and not phone.startswith('+'):
        soft.append('teléfono incompleto')
    if re.search(r'@(?:rambler|mail|yandex|bk|inbox|list)\.ru\s*', email or '', re.I):
        soft.append('correo raro')
    if any(re.search(r'[a-z][A-Z]\w*[a-z][A-Z]|[bcdfghjklmnpqrstvwxz]{6,}', w) for w in words.split()):
        soft.append('letras sin sentido')
    if not (message or '').strip():
        soft.append('sin mensaje')
    if re.fullmatch(r'\S*[a-z][A-Z]?[a-z]*(?:[A-Z][a-z]+)\d*|\S*\d{1,3}', (name or '').strip()) and ' ' not in (name or '').strip():
        soft.append('nombre raro')
    if not touched:
        soft.append('nadie tocó el formulario')
    return ', '.join(soft) if len(soft) >= 2 else ''
