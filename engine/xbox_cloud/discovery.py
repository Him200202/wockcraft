# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
"""Find Minecraft in the title history of the account the native Xbox broker verified. Other games in the history are
skipped as they are read: none is kept, shown or stored."""
import base64
import json
from urllib.parse import urlencode
from .common import MINECRAFT_TITLE_ID, ToolError, require_minecraft, target_metadata


def discover(broker):
    xuid=broker.state['xuid']
    url=f'https://titlehub.xboxlive.com/users/xuid({xuid})/titles/titlehistory/decoration/scid,image,detail'
    games={};seen=set();continuation=None
    for _ in range(1000):
        query={'maxItems':100}
        if continuation:query['continuationToken']=continuation
        reply=broker.exchange({'command':'http','method':'GET','url':url+'?'+urlencode(query),
            'headers':{'x-xbl-contract-version':'2','accept-language':'en-US','accept':'application/json'},'body_base64':''})
        if reply['status']!=200:raise ToolError('Game discovery returned HTTP '+str(reply['status']))
        payload=json.loads(base64.b64decode(reply['body_base64']))
        if not isinstance(payload.get('titles'),list):raise ToolError('Game discovery did not return a titles list')
        for raw in payload['titles']:
            if not isinstance(raw,dict) or str(raw.get('titleId',''))!=MINECRAFT_TITLE_ID:continue
            item={'id':str(raw['titleId']),'name':str(raw.get('name') or raw['titleId']),
                  'devices':raw.get('devices') if isinstance(raw.get('devices'),list) else [],'ready':False}
            try:
                target=require_minecraft(target_metadata(raw));target['xuid']=xuid
                item.update(ready=True,target=target)
            except ToolError:
                item['reason']='missing_metadata'
            games[item['id']]=item
        continuation=(payload.get('pagingInfo') or {}).get('continuationToken') or payload.get('continuationToken')
        if not continuation:return sorted(games.values(),key=lambda g:g['name'].casefold())
        if continuation in seen:raise ToolError('Repeated game-list continuation token')
        seen.add(continuation)
    raise ToolError('Game history exceeded the pagination limit')
