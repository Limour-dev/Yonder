"""Business pages preserve domain order and scoped quote visibility."""

from .common import ID_CURSORS, page_cursor


def limit_page(action, result, limit):
    if action == 'situation' and 'reviews' in result:
        limit_page('reviews', result['reviews'], limit)
        return
    items = result.get('items', [])
    # A sample is one draw, not a prefix. Never lose rows on an unpaged read.
    if len(items) <= limit or 'sample_pool' in result:
        return
    last = items[limit - 1]
    if action in ('unread', 'discussion-unread'):
        result['more'] = True
    elif action in ID_CURSORS:
        result['next_before'] = last[ID_CURSORS[action]]
    elif 'next_before' in result and 'seq' in last:
        result['next_before'] = page_cursor(last, result.get('sort'))
    else:
        return
    if action == 'messages' and 'quotes' in result:
        shown = items[:limit]
        targets = {i.get('reply_to_id') for i in shown} - {i['message_id'] for i in shown}
        result['quotes'] = [i for i in result['quotes'] + items[limit:] if i['message_id'] in targets]
        for item in result['quotes']:
            item.pop('match_offset', None)
    del items[limit:]
