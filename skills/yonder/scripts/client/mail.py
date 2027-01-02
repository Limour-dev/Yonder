"""What the reader saw, before any address (including one in the prose) gets a local name."""
from .common import fields


SIGNATURE = 'message_id sender name sent_at respond_until roles space_id to_right'
PASSAGE = 'after_message_id items first last total_lines sections'
OPENED = SIGNATURE + ' body body_preview paragraph ' + PASSAGE
UNREAD = 'room items auto_read remaining next_after_id through_id skipped peer_id resolution_id'


def text_field(item):
    """A preview replaces the body. A deferred download is neither."""
    if item.get('locked') or 'outline' in item:
        return
    if isinstance(item.get('body_preview'), str):
        return 'body_preview'
    if isinstance(item.get('body'), str):
        return 'body'


def complete(item):
    """Only an entire readable original can earn a read mark."""
    return (text_field(item) == 'body' and not item.get('paragraph') and 'first' not in item
            and not item.get('selection'))


def letter(item, *, headers=False):
    out = fields(item, SIGNATURE)
    if not headers and (field := text_field(item)):
        out[field] = item[field]
        out.update(fields(item, 'paragraph'))
    elif not headers and item.get('body') == {'faded': True}:
        out['body'] = item['body']
    return out


def place(item):
    """A signature identifies the author, never the audience of a reply."""
    if item.get('sealed'):
        return 'sealed', True
    if space := item.get('space_id'):
        return 'space', space
    if not item.get('room_id') and not item.get('public') and item.get('room_kind') != 'public':
        return 'standalone', True
    return 'room', 'public' if item.get('public') or item.get('room_kind') == 'public' else item['room_id']


def original(item):
    # The desk already selected the lines, headings or items. Keep the native
    # identity roles until the address book has distinguished M, R and S.
    return letter(item) | fields(item, 'room_id room_kind space_id public sealed outline selection ' + PASSAGE)


def room(record):
    out = fields(record, 'room_id kind title unread space_id left muted can_send current requires_review '
                 'inlet_id owner_id version history_policy sender_policy notification_policy')
    if 'members' in record:
        out['members'] = [fields(m, 'member_id name') for m in record['members']]
    return out


def history(page):
    headers = page.get('headers_only')
    items = [letter(item, headers=headers) | fields(item, 'room_id peer_id sealed locked unread')
             for item in page['items']]
    out = page | dict(items=items)
    if page.get('room'):
        out['room'] = room(page['room'])
    return out


def unread(page):
    """The same delivery whether opened directly, at wake-up or while waiting."""
    out = fields(page, UNREAD)
    out['room'] = room(page['room'])
    out['items'] = [letter(item) for item in page['items']]
    return out
