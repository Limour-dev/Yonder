"""Typed original reads and independent batch operations on one identity."""
from http.client import HTTPException
import json

from . import brief, cli_writes, guilds, marks, receipts, text_refs
from .cli_request import InvalidRequest, addressed
from .common import SEND_FORMS, encode, unique_fields
from .reading import Original, READERS
from .secret_files import read_input


HELP = '''stdin: JSON array of objects. Each has action and these fields:
read ref; send body with member_id, room_id, public=true, space_id,
or describe (self or held object ID, guild-visible); deposit-g object_id amount_g;
publish article [title] body (guild only). Independent, not atomic. Partial failure:
inspect items and verify receipts before deciding what remains; never blindly replay.'''
FIELDS = {'read': {'ref'}, 'deposit-g': {'object_id', 'amount_g'}, 'publish': {'object', 'title', 'body'}}


def parse(raw):
    try:
        items = json.loads(raw.decode(), object_pairs_hook=unique_fields)
        if not isinstance(items, list):
            raise ValueError
        for position, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get('action'), str):
                raise ValueError
            if item['action'] == 'send':
                targets = item.keys() - {'action', 'body'}
                if not isinstance(item.get('body'), str):
                    raise ValueError
                if targets != {'public'}:
                    if len(targets) != 1 or not targets <= {'member_id', 'room_id', 'space_id', 'describe'}:
                        raise ValueError
                    target, = targets
                    if not isinstance(item[target], str):
                        raise ValueError
                items[position] = addressed(item)
                continue
            fields = FIELDS.get(item['action'])
            if item['action'] == 'publish' and 'title' not in item:
                fields = fields - {'title'}
            if not fields or item.keys() != fields | {'action'}:
                raise ValueError
            if any(type(item[k]) is not (int if k == 'amount_g' else str) for k in fields):
                raise ValueError
            if item['action'] == 'publish':
                if item.pop('object') != 'article':
                    raise ValueError
                item['action'] = 'publish-article'
        encode(items)  # Reject unpaired surrogates before dispatching anything.
        return items
    except (ValueError, RecursionError):
        raise InvalidRequest('invalid_batch', 'check UTF-8 JSON and fields; nothing sent') from None


def original(visits, ref, output, **options):
    item = ref if isinstance(ref, Original) else Original.resolve(ref)
    if options.get('all_pages') and item.address.kind != 'Q':
        raise InvalidRequest('invalid_reference', '请用问题或角色短码加 --all 查看全部结果。')
    try:
        status, result = item.read(visits, output, **options)
    except guilds.MissingMembership:
        hint = '本机没有原件所属公会的身份。'
        if isinstance(ref, str) and ref.startswith('⟬') and item.address.kind in text_refs.CROSS_GUILD:
            hint += (f'仍可在信的正文里提及 {ref}，传递的是原件地址，不是阅读权限。'
                     f'要在别处找提及，用 yonder mentions {ref} --in ⟬G1⟭，换成愿意向其透露地址的公会。')
        return 400, dict(error='wrong_reference_origin', hint=hint), None
    command = READERS[item.address.kind][0]
    if command == 'receipt' and status == 200:
        command = result['view']
    elif command == 'question':
        command = result.get('search_action', command)
    if command == 'form' and output.view in ('scene', 'brief'):
        # A preview already speaks the reader's language. Its address is command_id.
        return status, result, command
    return status, result | dict(ref=item.stable), command


def write(batch, position, item, owner, output):
    if position in batch.confirmed:
        return 200, batch.confirmed[position] | {'skipped': True}
    data = item.copy()
    action = data.pop('action')
    target = brief.Target()
    target.expand(data, action)
    target.check(owner.current_origin)  # No read in the batch can redirect a write.
    if action == 'publish-article':
        data['share_with_guild'] = True
    slot = batch.take(position)
    if isinstance(slot, dict):
        return 200, slot
    return cli_writes.send_pending(owner, action, data, slot, output.receipts)


def run(visits, owner, action, data, output, stdin):
    view = output.view
    items = ([dict(action='read', ref=value) for value in data['refs']] if action == 'read'
             else parse(read_input(stdin)))
    resume = data.get('continue_page', False)
    all_pages = data.get('all_pages', False)
    if (resume or all_pages) and len(items) != 1:
        return 400, dict(error='no_next_page', hint='请一次只续读一个对象。')
    status, result = execute(visits, owner, items, output, resume=resume,
                             all_pages=all_pages, limit=data.get('question_limit'))
    if view in ('scene', 'brief') and status in (200, 207):
        for entry in result['items']:
            if entry['status'] != 200:
                continue
            original = entry['result']
            name = entry['command']
            refs = brief.References(brief.origin_of(original))
            entry['result'] = refs.render(name, original, business=view == 'scene')
            if view == 'scene' and original.get('next_before'):
                if not isinstance(ref := items[entry['index']]['ref'], Original):
                    entry['result']['continue_ref'] = ref
    if action == 'batch':
        for entry in result.get('items', ()):
            if entry['action'] in SEND_FORMS:
                entry['action'] = 'send'
            elif entry['action'] == 'publish-article':
                entry.update(action='publish', object='article')
    return status, result


def execute(visits, owner, items, output, *, resume=False, all_pages=False, limit=None):
    if not items:
        return 400, dict(error='invalid_batch', hint='expected a nonempty list')
    # Bind the retry intent to world identities, never to mutable presentation text.
    for item in items:
        if 'body' in item:
            item['body'] = text_refs.expand(item['body'])
    # Resolve all inputs before an earlier item can render a new local code.
    # A batch key must change if the same spelling now denotes a different target.
    writes = any(item['action'] != 'read' for item in items)
    unresolved = {}
    for i, item in enumerate(items):
        if item['action'] == 'read':
            try:
                ref = item['ref']
                item['ref'] = (ref if isinstance(ref, Original) else Original.resolve(ref)).stable
            except (brief.UnknownReference, InvalidRequest) as exc:
                if writes:
                    raise
                unresolved[i] = exc
        else:
            for field in ('member_id', 'room_id', 'space_id', 'object_id', 'describe'):
                value = item.get(field)
                if isinstance(value, str) and value.startswith('⟬'):
                    item[field] = Original.resolve(value).stable
    batch = None
    if writes:
        try:
            batch = receipts.Batch.reserve(owner, items)
        except (OSError, ValueError):
            return 1, receipts.CACHE_ERROR.copy()
    rows = []
    for i, item in enumerate(items):
        try:
            if i in unresolved:
                raise unresolved[i]
            if item['action'] == 'read':
                status, result, command = original(visits, item['ref'], output, resume=resume, all_pages=all_pages, limit=limit)
            else:
                command = item['action']
                status, result = write(batch, str(i), item, owner, output)
        except marks.NoNextPage:
            raise
        except brief.UnknownReference:
            status, result = 400, dict(error='unknown_reference')
        except brief.WrongType:
            status, result = 400, dict(error='wrong_reference_type')
        except brief.WrongOrigin:
            status, result = 400, dict(error='wrong_reference_origin')
        except InvalidRequest as err:
            status, result = 400, err.result
        except (OSError, HTTPException, EOFError, ValueError, OverflowError) as err:
            status, result = 1, dict(error='client_error', reason=getattr(err, 'reason', type(err).__name__))
        rows.append(dict(index=i, action=item['action'], status=status, result=result))
        if status == 200 and output.view in ('scene', 'brief'):
            rows[-1]['command'] = command
    failed = sum(row['status'] != 200 for row in rows)
    if batch and not failed:
        output.receipts.append(batch.clear)
    return (207 if failed else 200), dict(items=rows, failed=failed)
