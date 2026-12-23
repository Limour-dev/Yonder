"""Read projections: page boundaries and authorized continuations belong to the node."""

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


def reference(item, field, size, action, ref, **query):
    item.setdefault('original_refs', {})[field] = dict(size=size, action=action, ref=ref, query=query)


def describe_originals(action, page):
    """Bind each omitted field to its immutable source. Each read rechecks visibility."""
    def bind(item, read, ref, field='body', **query):
        if 'body_bytes' in item:
            query[ref] = item[ref]
            reference(item, field, item.pop('body_bytes'), read, ref, **query)

    if action in ('show', 'bounty'):
        for field, size in page.pop('deferred', {}).items():
            target = page
            if action == 'show':
                ref = 'task_id'
                query = dict(task_id=page[ref], version=page['version'])
                if field != 'criteria':
                    target = page['terms']['communication']
            else:
                ref = 'bounty_id'
                query = dict(bounty_id=page[ref])
                if field != 'criteria':
                    target = page.get('review') or page['my_entry']
                    query['entry_id'] = target['entry_id']
            reference(target, field, size, action, ref, body_field=field, **query)
    elif action == 'read-memory':
        bind(page, action, 'memory_id', 'ciphertext')
    elif action in ('article', 'draft'):
        bind(page, action, action + '_id', **({'paragraph': page['paragraph']} if 'paragraph' in page else {}))
    elif action in ('discussion', 'discussion-post'):
        posts = [page['post']] if action == 'discussion-post' else [page['opening'], *page['items']]
        for post in posts:
            bind(post, 'discussion-post', 'post_id')
    elif action == 'poll':
        bind(page, action, 'poll_id')
        for vote in page.get('votes', ()):
            bind(vote, action, 'vote_id', 'reason', poll_id=page['poll_id'])
    elif action == 'profile' and 'bio_id' in page:
        bind(page, action, 'bio_id', 'bio', member_id=page['member_id'])
    elif action in ('space-message', 'space-messages', 'message', 'messages', 'unread', 'context', 'wait', 'lobby'):
        page = page.get('context', page)
        scope = page.get('room') or page
        for item in [page, *page.get('items', ()), *page.get('quotes', ())]:
            if 'space_id' in page:
                bind(item, 'space-message', 'message_id', space_id=page['space_id'])
            else:
                bind(item, 'message', 'message_id', **({'room_id': scope['room_id']} if scope.get('room_id') else {}))
