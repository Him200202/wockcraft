# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""Proof card: downloadable SVG (stdlib only, no PIL in app runtime).
Blue-on-black Wockcraft branding, world name, cached thumbnail embedded
as a data URI when present, changes list, date."""
import base64
import html
from datetime import datetime

def proof_card_svg(world_name, changes, thumbnail=None, thumbnail_type=None,
                   when=None, version=''):
    when = when or datetime.now().astimezone()
    date = when.strftime('%Y-%m-%d %H:%M %Z').strip()
    changes = [str(c) for c in (changes or [])] or ['No changes previewed yet']
    shown = changes[:14]
    extra = len(changes) - len(shown)
    height = 300 + 28 * len(shown) + (28 if extra else 0)
    esc = lambda t: html.escape(str(t), quote=True)
    img = ''
    if thumbnail and thumbnail_type in ('image/jpeg', 'image/png'):
        uri = 'data:%s;base64,%s' % (thumbnail_type,
                                     base64.b64encode(thumbnail).decode())
        img = ('<image x="40" y="120" width="320" height="180" '
               'preserveAspectRatio="xMidYMid slice" href="%s"/>' % uri)
    lines = ''.join(
        '<text x="40" y="%d" fill="#dbeafe" font-size="17" '
        'font-family="Segoe UI, Arial, sans-serif">• %s</text>'
        % (340 + 28 * i, esc(c[:110])) for i, c in enumerate(shown))
    if extra:
        lines += ('<text x="40" y="%d" fill="#93c5fd" font-size="17" '
                  'font-family="Segoe UI, Arial, sans-serif">• +%d more changes</text>'
                  % (340 + 28 * len(shown), extra))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="%d" '
        'viewBox="0 0 900 %d">'
        '<rect width="900" height="%d" fill="#000000"/>'
        '<rect x="12" y="12" width="876" height="%d" fill="none" '
        'stroke="#2563eb" stroke-width="3" rx="18"/>'
        '<text x="40" y="64" fill="#3b82f6" font-size="40" font-weight="700" '
        'font-family="Segoe UI, Arial, sans-serif">WOCKCRAFT</text>'
        '<text x="40" y="94" fill="#93c5fd" font-size="18" '
        'font-family="Segoe UI, Arial, sans-serif">Minecraft Xbox World '
        'Modification%s</text>'
        '%s'
        '<text x="%d" y="150" fill="#ffffff" font-size="30" font-weight="600" '
        'font-family="Segoe UI, Arial, sans-serif">%s</text>'
        '<text x="%d" y="182" fill="#93c5fd" font-size="18" '
        'font-family="Segoe UI, Arial, sans-serif">%s</text>'
        '<text x="40" y="318" fill="#3b82f6" font-size="20" font-weight="600" '
        'font-family="Segoe UI, Arial, sans-serif">Changes</text>'
        '%s</svg>') % (
        height, height, height, height - 24,
        (' · v' + esc(version)) if version else '', img,
        390 if img else 40, esc(str(world_name or 'Minecraft world')[:48]),
        390 if img else 40, esc(date), lines)
