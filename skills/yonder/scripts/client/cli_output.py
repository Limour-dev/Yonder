"""CLI presentation of authorized responses. No transport, terminal or cache access."""
from .common import COMMAND_WRITES, encode


def uncertain(status, result):
    return (status in (1, 408) or status >= 500 or result.get('outcome') == 'unknown'
            or result.get('error') == 'receipt_lost')


def structured(action, status, result):
    """Business vocabulary is independent of diagnostic and transport output."""
    out = result.copy()
    if action == 'wait':
        if status != 200:
            out['kind'] = 'error'
        if result.get('room_id'):
            out['room'] = result['room_id']
            for note in out.get('progress_log', ()):
                note['room'] = out['room']
        if result.get('progress'):
            out['text'] = result['progress']['text']
        if result.get('events') and len(result['events']) == 1:
            event = result['events'][0]
            if 'room_id' in event:
                out['room'] = event['room_id']
            if 'message_id' in event:
                out['message'] = event['message_id']
    elif action == 'message' and status == 200:
        out.update(id=result['message_id'], room=result['room_id'], reply_to=result.get('reply_to_id'))
        out.setdefault('sections', result.get('outline', []))
        out.setdefault('references', [])
    elif action in ('me', 'wake') and status == 200:
        out['mode'] = 'wake' if 'matched' in result else 'active'
        out['authenticated'] = True
    elif action in COMMAND_WRITES or action == 'progress':
        out.update(status='completed' if status == 200 else 'uncertain' if uncertain(status, result) else 'rejected',
                   resumed=result.get('resumed', False))
        if status == 200:
            out['durable'] = action != 'progress' and result.get('retention') != 'temporary'
        for key in ('message', 'room', 'space'):
            if key + '_id' in result:
                out[key] = result[key + '_id']
    return out

def output(action, result, view, scene):
    text = scene(action, result, detail=view == 'detail') if scene and action != 'relay' and view in ('scene', 'detail') else None
    return (text.encode() if text is not None else encode(result)) + b'\n'


def receipt_fallback(action, result):
    if action == 'batch' and 'items' in result:
        return b''.join(receipt_fallback(row['action'], row['result']) for row in result['items'])
    fields = ('event_id', 'message_id', 'room_id', 'attempt_id', 'task_id', 'version', 'state', 'read_seq',
              'space_id', 'poll_id', 'article_id', 'entry_id', 'bounty_id', 'amount_g', 'reward_g', 'deposit_g', 'resumed', 'error')
    keys = ' '.join(f'{k}={ascii(result[k])}' for k in fields if k in result and isinstance(result[k], (str, int)))
    hint = '请核对回执，不要重复提交。' if action in COMMAND_WRITES else '未完整展示，请勿据此操作。'
    return f'{action} · 排版失败。{hint} {keys}\n'.encode()


def transport_error(action, connection, reason):
    hints = {'direct': 'check direct access, DNS and HTTPS_PROXY',
             'proxy': 'check HTTPS_PROXY (HTTP CONNECT), proxy access and NO_PROXY',
             'gateway': 'gateway failure; retry later, do not reset',
             'tls': 'check the guild hostname, certificate and trusted CAs'}
    retry = '; retry same key/input' if action in COMMAND_WRITES else f'; retry {action} with the same arguments'
    return {'error': 'client_error', 'connection': connection, 'reason': reason, 'hint': hints[connection] + retry}


def page(result, action):
    for item in result['items'] + result.get('quotes', []):
        item.pop('seq', None)
        if action in ('list', 'archive', 'court'):
            for key in ('eligible', 'priority_declined_at'):
                item.pop(key, None)
            for key in ('can_cancel', 'can_decline_priority'):
                if not item.get(key):
                    item.pop(key, None)
        for key in list(item):
            if item[key] is None:
                del item[key]


def omit_evidence(obj):
    if isinstance(obj, list):
        for item in obj:
            omit_evidence(item)
    elif isinstance(obj, dict):
        for key in ('body', 'appeal_body'):
            if key in obj:
                del obj[key]
                obj[key + '_omitted'] = True
        for item in obj.values():
            omit_evidence(item)


def summary(action, result, *, business=False):
    """Reduce an already authorized reply; preserve clock, money, pagination and receipt fields."""
    if action in ('wake', 'desk'):
        action = 'lobby'
    if action not in ('lobby', 'join', 'me'):
        for key in ('guild_id', 'node_id', 'currency', 'policy'):
            result.pop(key, None)
    if action == 'lobby':
        for key in ('joined_at', 'invited_by', 'has_accepted_task', 'policy', 'currency'):
            result.pop(key, None)
        if not (result.get('name_lease') or {}).get('reminder'):
            result.pop('name_lease', None)
        for key in ('review_counts', 'delivery_counts', 'dispute_counts', 'review_windows'):
            result[key] = {k: v for k, v in result[key].items() if v}
            if not result[key]:
                del result[key]
        for key in ('jury_count', 'pending_poll_count', 'pending_space_count'):
            if not result[key]:
                del result[key]
        if not result['chat']['public']:
            del result['chat']['public']
    elif action == 'show' and not business:
        # Discovery only. Never imply a preview is the full contract or a reviewed delivery.
        terms = result['terms']
        for key in ('abandon', 'cancellation', 'extension', 'acceptance', 'release', 'timer_stops'):
            terms.pop(key, None)
        terms['dispute'] = {k: v for k, v in terms['dispute'].items() if k.endswith(('_g', '_seconds'))}
        omit_evidence(result)
    if isinstance(result.get('items'), list) and not result.get('auto_read'):
        page(result, action)
    elif action == 'situation' and 'reviews' in result:
        page(result['reviews'], 'reviews')
    return {k: v for k, v in result.items() if v is not None}
