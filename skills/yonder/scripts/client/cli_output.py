"""CLI presentation of authorized responses. No transport, terminal or cache access."""
from . import mail, text_refs
from .common import COMMAND_WRITES, encode, fields


def uncertain(status, result):
    return (status in (1, 408) or status >= 500 or result.get('outcome') == 'unknown'
            or result.get('error') == 'receipt_lost')


def waiting(result):
    out = fields(result, 'kind mode elapsed_ms cumulative_ms remaining_ms resolution_id hint')
    out.setdefault('remaining_ms', None)  # No host budget.
    out['events'] = [fields(event, 'kind room_id message_id incoming_count sent_at space_id version state mail')
                     for event in result['events']]
    if 'room_id' in result:
        out['room'] = result['room_id']
    if len(out['events']) == 1:
        event = out['events'][0]
        for key in ('room', 'message'):
            if key + '_id' in event:
                out[key] = event[key + '_id']
    if 'speech' in result:
        out['speech'] = result['speech']
    return out


def identity(action, result):
    out = fields(result, 'member_id name dm_retention')
    out.update(authenticated=True, mode='active')
    if result.get('account'):
        out.update(fields(result, 'credential_id recovery_id'))
    if lease := result.get('name_lease'):
        out['name_lease'] = fields(lease, 'expires_at reminder renew_from can_renew')
    if action == 'wake':
        out.update(fields(result, 'wallet outstanding_promises collaboration pending_poll_count '
                          'remaining_seconds sheet_room_ids sheet_error'))
        chat = result['chat']
        out['chat'] = fields(chat, 'unread revision_unread first_revision_id pending_self')
        for queue in ('pending_dms', 'pending_groups'):
            if chat.get(queue):
                out['chat'][queue] = [fields(item, 'room_id unread sender sent_at message_id') for item in chat[queue]]
        if result.get('context'):
            out['context'] = result['context']
    return out


def profile(item):
    out = fields(item, 'member_id object_id mark name bio bio_preview bio_updated_at skills response collaborations '
                       'closed_counts skill members available_g membership_days public')
    if 'profiles' in item:
        out['profiles'] = [fields(p, 'member_id name response') for p in item['profiles']]
    return out


def answers(result, details=''):
    out = fields(result, 'question_id answer_roles items warning ' + details)
    return out | dict(has_more=bool(result.get('next_before')))


def question_view(result):
    """What did the reader open? A projection can still carry its source columns."""
    if result.get('expression'):
        return 'definition'
    if result.get('projection'):
        return 'projection'
    if result.get('columns'):
        return 'table'
    if result.get('question_id'):
        return 'page'  # The ordinary domain view, with a way back to this question.


def structured(action, status, result):
    """Render business data, never the protocol envelope (including on failures)."""
    if 'doorstep' in result:
        return result
    write = action in COMMAND_WRITES or action in ('say', 'quiet')
    if action == 'methods' and status == 200 and 'question_id' in result:
        return answers(result, 'using conditions')
    if action in ('mark', 'form', 'pin', 'pins', 'methods') and status == 200:
        return result
    if action == 'read' and 'items' in result:
        # A partial batch is not an error envelope: its successful pages must be
        # shown before their continuations can advance.
        items = [structured(entry.get('command', 'question'), entry['status'], entry['result'])
                 for entry in result['items']]
        return items[0] if len(items) == 1 else dict(items=items, failed=result['failed'])
    if status != 200:
        out = fields(result, 'error hint original field retry_after')
        if action == 'say' and result.get('outcome') == 'unknown':
            out['outcome'] = 'unknown'
        if write:
            out['status'] = 'uncertain' if uncertain(status, result) else 'rejected'
        if action == 'wait':
            out.update(kind='error', **fields(result, 'elapsed_ms cumulative_ms remaining_ms'))
        return out

    if action == 'object':
        return fields(result, 'object_id mark member_id space_id held description')
    if action == 'presence':
        return fields(result, 'present hidden visited')
    if action == 'link':
        return fields(result, 'guest_readable link')
    if action == 'name':
        return fields(result, 'vocabulary')
    view = question_view(result)
    if view in ('definition', 'table'):
        return answers(result, 'mathematical_id columns expression filters evidence saved_only conditions')
    if view == 'projection':
        return answers(result, 'projection conditions')
    if action in ('article-relations', 'search'):
        return answers(result, 'conditions article_id relations')
    if result.get('search_action') and action not in ('relations', 'find', 'mentions', 'messages', 'people', 'records'):
        return answers(result, 'conditions')
    if write:
        out = fields(result, 'queued sealed response remaining_seconds resolution_id message_count '
                     'newer_mail object_id authority_id key_id release_id recipient_id peer_id issuer cost_g draft_id clause_id article_id issue_id promise_id '
                     'event_ids delivery_id watch_id paid_ids relation_id assertion_id record_id state published share_record keep_public expires_at')
        out.update(fields(result, 'outcome seconds'))
        out.update(status='uncertain' if result.get('outcome') == 'unknown' else 'completed',
                   durable=not result.get('queued') and action in COMMAND_WRITES and result.get('retention') != 'temporary')
        for key in ('message', 'room', 'space'):
            if key + '_id' in result:
                out[key] = result[key + '_id']
        if action == 'read-chat' or 'read_seq' in result:
            out['marked_read'] = True
    elif action == 'wait':
        out = waiting(result)
    elif action in ('message', 'message-context'):
        content = mail.OPENED if action == 'message' else 'message_id direction items has_earlier has_later'
        out = fields(result, content + ' room_kind')
        out['id'] = out.pop('message_id')
        place, value = mail.place(result)
        out[place] = value
        if 'outline' in result:
            out['sections'] = result['outline']
    elif action in ('relation', 'relations', 'find', 'define-relation', 'relate', 'assertion'):
        out = fields(result, 'mathematical_id relation_id assertion_id title creator_id roles statement author_id written_at relation focus scope items event_id')
    elif action == 'mentions':
        out = fields(result, 'scope targets items')
    elif action == 'messages':
        out = fields(result, 'after_message_id headers_only filtered mailbox unreadable room items')
    elif action == 'unread':
        out = fields(result, mail.UNREAD)
    elif action in ('me', 'wake'):
        out = identity(action, result)
    elif action == 'people':
        out = dict(items=[profile(item) for item in result['items']])
    elif action == 'profile':
        out = profile(result)
    elif action == 'records':
        out = dict(items=[fields(item, 'record_id proposer peer_id summary skills review published retention')
                          for item in result['items']])
    else:
        raise ValueError('no business JSON renderer')
    if action in ('relations', 'find', 'mentions', 'messages', 'people', 'records'):
        out['has_more'] = bool(result.get('next_before'))
    return out | fields(result, 'warning question_id answer_roles conditions nearby next_command continuation_error')


def output(action, result, view, scene):
    text = scene(action, result, detail=view == 'detail') if scene and view in ('scene', 'detail') else None
    return (text.encode() if text is not None else encode(result)) + b'\n'


def json_fallback(action, status, result):
    if action in COMMAND_WRITES or action in ('say', 'quiet'):
        outcome = 'completed' if status == 200 else 'uncertain' if uncertain(status, result) else 'rejected'
        out = dict(status=outcome, warning='未完整展示，请核对回执，不要重复提交。')
    else:
        out = dict(error='presentation_failed', hint='未完整展示，请勿据此操作。')
        if action == 'wait':
            out['kind'] = 'error'
    return encode(out) + b'\n'


def receipt_fallback(action, result):
    if action == 'batch' and 'items' in result:
        return b''.join(receipt_fallback(row['action'], row['result']) for row in result['items'])
    fields = ('event_id', 'relation_id', 'assertion_id', 'message_id', 'room_id', 'issue_id', 'promise_id', 'clause_id', 'version', 'state', 'read_seq',
              'space_id', 'poll_id', 'article_id', 'paid_ids', 'amount_g', 'resumed', 'error')
    keys = ' '.join(f'{k}={repr(result[k])}' for k in fields if k in result and isinstance(result[k], (str, int)))
    hint = '请核对回执，不要重复提交。' if action in COMMAND_WRITES else '未完整展示，请勿据此操作。'
    return f'{action} · 排版失败。{hint} {keys}\n'.encode()


def transport_error(action, connection, reason):
    if action == 'say':
        return dict(error='delivery_unconfirmed', connection=connection, reason=reason,
                    outcome='unknown', hint='无法确认这句话是否送达，请勿重复插话。')
    hints = {'direct': 'check direct access, DNS and HTTPS_PROXY',
             'proxy': 'check HTTPS_PROXY (HTTP CONNECT), proxy access and NO_PROXY',
             'gateway': 'gateway failure; retry later, do not reset',
             'tls': 'check the guild hostname, certificate and trusted CAs'}
    retry = '; verify the write first; resume only with the original member directory, input and operation key' if action in COMMAND_WRITES else '; retry with the same arguments'
    return {'error': 'client_error', 'connection': connection, 'reason': reason, 'hint': hints[connection] + retry}


def page_item(action, item):
    row = {k: v for k, v in item.items() if k != 'seq' and v is not None}
    if action == 'history' and row.get('kind') in ('reserve', 'honour', 'release'):
        row['promise_id'] = row.pop('reference')
    elif action == 'history' and row.get('kind') == 'eternity':
        row['use_id'] = row.pop('reference')
    return row


def summary(action, result, *, business=False):
    """Reduce an already authorized reply; preserve clock, money, pagination and receipt fields."""
    if action == 'message':
        result = mail.original(result) | fields(result, 'guild_id nearby ref')
    elif action == 'unread':
        result = mail.unread(result) | fields(result, 'guild_id nearby can_continue')
    elif action in ('messages', 'space-messages', 'message-context') and question_view(result) in (None, 'page'):
        result = mail.history(result)
    else:
        result = result.copy()
    if business and action in ('article', 'draft', 'message', 'space-message') and isinstance(result.get('body'), str):
        for address, _ in text_refs.openings(result['body']):
            if address.kind in 'QC':
                result['has_methods'] = True
            if address.kind in 'KC':
                result['has_scoped_methods'] = True
    if action == 'wait':
        result['events'] = [event | {'mail': mail.unread(event['mail'])} if 'mail' in event else event
                            for event in result['events']]
    if action == 'wake' and result.get('context'):
        result['context'] = mail.unread(result['context'])
    if action in ('wake', 'desk'):
        action = 'lobby'
    if action not in ('lobby', 'join', 'me'):
        for key in ('node_id', 'currency', 'policy'):
            result.pop(key, None)
        if not business:
            result.pop('guild_id', None)
    if action == 'lobby':
        for key in ('joined_at', 'invited_by', 'policy', 'currency'):
            result.pop(key, None)
        if not (result.get('name_lease') or {}).get('reminder'):
            result.pop('name_lease', None)
        if not result['pending_poll_count']:
            del result['pending_poll_count']
        if not result['chat']['public']:
            result['chat'] = {k: v for k, v in result['chat'].items() if k != 'public'}
    if isinstance(result.get('items'), list) and not result.get('auto_read'):
        result['items'] = [page_item(action, item) for item in result['items']]
    return {k: v for k, v in result.items() if v is not None}
