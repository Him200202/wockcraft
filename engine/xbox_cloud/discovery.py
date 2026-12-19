# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
"""Find Minecraft in the title history of the account the native Xbox broker verified.

1.0.9: a title counts as Minecraft when ANY strong identifier matches
(title ID, SCID suffix, or Microsoft.Minecraft PFN) — TitleHub does not
reliably return every decoration for Minecraft, and requiring all three
rejected real accounts. Every title seen is kept as a name/ID-only
diagnostic so a no-match error can say what the account actually has.
No tokens or credentials are ever included.

1.0.54: one confident Minecraft match auto-selects and the game
picker (the rest of the account's games) is never shown. The list is
only a fallback when no title matches confidently or several distinct
Minecraft candidates make the choice ambiguous, labelled with why.
"""
import base64
import json
import re
from urllib.parse import urlencode
from .common import (MINECRAFT_PFN, MINECRAFT_SCID_SUFFIX, MINECRAFT_TITLE_ID,
                     ToolError, is_minecraft_target, require_minecraft,
                     target_metadata)


def _nested(raw, *keys):
    """First scalar value for any of keys, searching nested dicts."""
    stack = [raw]
    seen = 0
    while stack and seen < 200:
        item = stack.pop(0)
        seen += 1
        if not isinstance(item, dict):
            continue
        for key in keys:
            value = item.get(key)
            if value is not None and not isinstance(value, (dict, list)):
                return str(value)
        stack.extend(v for v in item.values() if isinstance(v, dict))
    return ''


def _summary(raw):
    """Name/IDs only — safe for logs and the UI error detail."""
    name = re.sub(r'[^A-Za-z0-9 .:_()+\-/]', '',
                  str(raw.get('name') or ''))[:60].strip()
    return {'name': name or 'unknown',
            'title_id': _nested(raw, 'title_id', 'titleId'),
            'scid': _nested(raw, 'scid', 'service_config_id', 'serviceConfigId'),
            'pfn': _nested(raw, 'pfn', 'packageFamilyName')}


def _is_candidate(summary):
    return is_minecraft_target(summary)


def match_fields(summary):
    """Which strong identifiers actually matched, for the UI/log:
    title_id == 1828326430, SCID ending 6cfa0c1e, PFN starting
    Microsoft.Minecraft. Name alone never decides it."""
    fields = []
    if str(summary.get('title_id', '')) == MINECRAFT_TITLE_ID:
        fields.append('title_id')
    if str(summary.get('scid', '')).lower().endswith(MINECRAFT_SCID_SUFFIX):
        fields.append('scid')
    if str(summary.get('pfn', '')).startswith('Microsoft.Minecraft'):
        fields.append('pfn')
    return fields


def auto_select(games):
    """(index, reason) -- index of the one confident Minecraft
    entry, or None with the plain fallback reason. Duplicate rows
    for the same normalized target count as one; distinct targets
    are ambiguous and keep the picker."""
    candidates = [(i, g) for i, g in enumerate(games)
                  if g.get('minecraft') and g.get('ready')]
    if not candidates:
        return None, ('No title matched Minecraft confidently '
                      '(TitleId %s, SCID ending %s, or a '
                      'Microsoft.Minecraft package name), so every '
                      'title is shown. Choose Minecraft if it is '
                      'listed.' % (MINECRAFT_TITLE_ID,
                                   MINECRAFT_SCID_SUFFIX))
    targets = {}
    for i, g in candidates:
        t = g.get('target') or {}
        key = (str(t.get('title_id', '')), str(t.get('scid', '')).lower(),
               str(t.get('pfn', '')))
        targets.setdefault(key, (i, g))
    if len(targets) > 1:
        return None, ('%d different Minecraft candidates matched, so '
                      'nothing was picked for you. Choose the '
                      'Minecraft entry.' % len(targets))
    i, g = next(iter(targets.values()))
    matched = ', '.join(g.get('match') or ['identifier'])
    return i, 'Minecraft matched by %s; loading its worlds.' % matched


def _icon_url(raw):
    """TitleHub image decoration URL, if present (https only)."""
    stack = [raw]
    seen = 0
    while stack and seen < 200:
        item = stack.pop(0)
        seen += 1
        if not isinstance(item, dict):
            continue
        for key in ('displayImage', 'imageUrl', 'iconUrl', 'image', 'url'):
            value = item.get(key)
            if isinstance(value, str) and value.startswith('https://'):
                return value[:500]
        stack.extend(v for v in item.values() if isinstance(v, dict))
    return None


def discover_with_diagnostics(broker):
    """(games, titles_seen). games: ALL titles found, Minecraft first,
    each with minecraft/ready/match flags. auto_select() decides
    whether the picker can be skipped entirely."""
    xuid = broker.state['xuid']
    url = f'https://titlehub.xboxlive.com/users/xuid({xuid})/titles/titlehistory/decoration/scid,image,detail'
    games = {}
    titles_seen = []
    seen_tokens = set()
    continuation = None
    for _ in range(1000):
        query = {'maxItems': 100}
        if continuation:
            query['continuationToken'] = continuation
        reply = broker.exchange({'command': 'http', 'method': 'GET',
                                 'url': url + '?' + urlencode(query),
                                 'headers': {'x-xbl-contract-version': '2',
                                             'accept-language': 'en-US',
                                             'accept': 'application/json'},
                                 'body_base64': ''})
        if reply['status'] != 200:
            raise ToolError('Game discovery returned HTTP ' + str(reply['status']))
        payload = json.loads(base64.b64decode(reply['body_base64']))
        if not isinstance(payload.get('titles'), list):
            raise ToolError('Game discovery did not return a titles list')
        for raw in payload['titles']:
            if not isinstance(raw, dict):
                continue
            summary = _summary(raw)
            titles_seen.append(summary)
            candidate = _is_candidate(summary)
            item = {'id': summary['title_id'] or (MINECRAFT_TITLE_ID if candidate else ''),
                    'name': summary['name'] if summary['name'] != 'unknown'
                            else ('Minecraft' if candidate else 'Unknown title'),
                    'icon': _icon_url(raw),
                    'minecraft': candidate,
                    'match': match_fields(summary),
                    'devices': raw.get('devices') if isinstance(raw.get('devices'), list) else [],
                    'ready': False}
            if candidate:
                try:
                    target = require_minecraft(target_metadata(raw))
                    target['xuid'] = xuid
                    item.update(ready=True, target=target)
                except ToolError:
                    item['reason'] = 'missing_metadata'
            games[(item['id'], summary['scid'], summary['pfn'], item['name'])] = item
        continuation = (payload.get('pagingInfo') or {}).get('continuationToken') or payload.get('continuationToken')
        if not continuation:
            return (sorted(games.values(),
                           key=lambda g: (not g['minecraft'], g['name'].casefold())),
                    titles_seen)
        if continuation in seen_tokens:
            raise ToolError('Repeated game-list continuation token')
        seen_tokens.add(continuation)
    raise ToolError('Game history exceeded the pagination limit')


def discover(broker):
    return discover_with_diagnostics(broker)[0]


def diagnostics_detail(titles_seen, limit=12):
    """Short 'Titles found: Name (id), ...' line for the UI/log."""
    if not titles_seen:
        return 'Title history was empty for this account.'
    parts = []
    for t in titles_seen[:limit]:
        label = t['name']
        if t['title_id']:
            label += ' (' + t['title_id'] + ')'
        parts.append(label)
    if len(titles_seen) > limit:
        parts.append('+%d more' % (len(titles_seen) - limit))
    return 'Titles found: ' + ', '.join(parts)
