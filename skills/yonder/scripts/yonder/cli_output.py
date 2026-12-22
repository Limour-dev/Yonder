"""CLI presentation of authorized responses. No transport, terminal or cache access."""
from .common import ID_CURSORS, WRITES, encode, page_cursor


def output(action, result, view, scene):
    text = scene(action, result, detail=view == 'detail') if scene and action not in ('relay', 'read', 'batch') and view in ('scene', 'detail') else None
    return (text.encode() if text is not None else encode(result)) + b'\n'


def transport_error(action, connection, reason):
    hints = {'direct': 'check direct access, DNS and HTTPS_PROXY',
             'proxy': 'check HTTPS_PROXY (HTTP CONNECT), proxy access and NO_PROXY',
             'tls': 'check the guild hostname, certificate and trusted CAs'}
    retry = '; retry same key/input' if action in WRITES else f'; retry {action} with the same arguments'
    return {'error': 'client_error', 'connection': connection, 'reason': reason, 'hint': hints[connection] + retry}


def page(result, limit, action):
    items = result['items']
    if action == 'messages' and 'quotes' in result:
        # A quoted original may itself be a match just beyond the compact page.
        shown = items[:limit]
        targets = {item.get('reply_to_id') for item in shown} - {item['message_id'] for item in shown}
        result['quotes'] = [item for item in result['quotes'] + items[limit:] if item['message_id'] in targets]
        for item in result['quotes']:
            item.pop('match_offset', None)
    # An explicit board sample is a single draw, not a resumable prefix.
    if len(items) > limit and 'sample_pool' not in result:
        if action in ('unread', 'discussion-unread'):  # Acknowledging a reviewed prefix advances this queue, not --before.
            result['more'] = True
        elif action in ID_CURSORS:
            last = items[limit - 1]
            cursor = 'review_id' if action == 'experiments' and 'review_id' in last else ID_CURSORS[action]
            result['next_before'] = last[cursor]
        elif 'seq' in items[limit - 1]:
            result['next_before'] = page_cursor(items[limit - 1], result.get('sort'))
        else:
            return
        del items[limit:]
    for item in items + result.get('quotes', []):
        item.pop('seq', None)
        if action in ('list', 'archive', 'court'):
            for key in ('eligible', 'priority_declined_at'):
                item.pop(key, None)
            for key in ('can_cancel', 'can_decline_priority'):
                if not item.get(key):
                    item.pop(key, None)
        for key in ('body', 'bio', 'criteria', 'reason', 'appeal', 'lift_reason'):
            preview(item, key)
        for key in list(item):
            if item[key] is None:
                del item[key]


def preview(item, key):
    if isinstance(item.get(key), str) and len(item[key]) > 160:
        if key == 'body' and 'message_id' in item:
            item.update(body_chars=len(item[key]), body_lines=len(item[key].splitlines()))
        start = max(0, item.get('match_offset', 0) - 48) if key == 'body' else 0
        item[key + '_preview'] = item.pop(key)[start:start + 160]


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


def summary(action, result):
    """Reduce an already authorized reply; preserve clock, money, pagination and receipt fields."""
    if action == 'wake':
        action = 'lobby'
    if action not in ('lobby', 'join', 'me'):
        for key in ('guild_id', 'node_id', 'currency', 'policy'):
            result.pop(key, None)
    if action == 'lobby':
        for key in ('tasks', 'joined_at', 'invited_by', 'has_accepted_task', 'policy', 'currency'):
            result.pop(key, None)
        if not (result.get('name_lease') or {}).get('reminder'):
            result.pop('name_lease', None)
        for key in ('request_counts', 'review_counts', 'delivery_counts', 'dispute_counts', 'review_windows', 'questions'):
            result[key] = {k: v for k, v in result[key].items() if v}
            if not result[key]:
                del result[key]
        for key in ('jury_count', 'pending_poll_count', 'pending_handoff_count', 'pending_space_count'):
            if not result[key]:
                del result[key]
        if not result['chat']['public']:
            del result['chat']['public']
    elif action == 'show':
        # Discovery only. Never imply a preview is the full contract or a reviewed delivery.
        result['preview'] = True
        terms = result['terms']
        for key in ('abandon', 'cancellation', 'extension', 'acceptance', 'release', 'timer_stops'):
            terms.pop(key, None)
        terms['dispute'] = {k: v for k, v in terms['dispute'].items() if k.endswith(('_g', '_seconds'))}
        preview(result, 'criteria')
        omit_evidence(result)
    elif action == 'discussion':
        preview(result['opening'], 'body')  # Like the replies; discussion-post reads the full text.
    if isinstance(result.get('items'), list) and not result.get('auto_read'):
        page(result, 5, action)
    elif action == 'situation' and 'reviews' in result:
        page(result['reviews'], 5, 'reviews')
    return {k: v for k, v in result.items() if v is not None}
