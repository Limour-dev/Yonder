"""CLI presentation of authorized responses. No transport, terminal or cache access."""
from .common import COMMAND_WRITES, encode


def uncertain(status, result):
    return (status in (1, 408) or status >= 500 or result.get('outcome') == 'unknown'
            or result.get('error') == 'receipt_lost')


def fields(record, names):
    return {key: record[key] for key in names.split() if key in record}


ANNOTATIONS = 'attempt_id reply_lines item_excerpts references annotation expires_at'
LETTER = ('message_id sender name sent_at body body_preview thread_id reply_to_id my_reply_id sent_later '
          'profile_published retention ' + ANNOTATIONS)
SCOPE = 'since_attempt_id after_message_id relation'


def room(record):
    out = fields(record, 'room_id kind title unread unread_by_label')
    if 'members' in record:
        out['members'] = [fields(m, 'member_id name') for m in record['members']]
    return out


def mail(page):
    out = fields(page, 'auto_read remaining next_after_id through_id skipped peer_id pending_records resolution_id')
    out['room'] = room(page['room'])
    out['items'] = [fields(item, LETTER) for item in page['items']]
    if 'unread_ids' in page:
        # Context also carries quoted originals. Only the unread letters can be marked read.
        unread = set(page['unread_ids'])
        for item in out['items']:
            item['unread'] = item['message_id'] in unread
            if not isinstance(item.get('body'), str):
                item.pop('body', None)  # Deferred original, not a downloadable reference for the agent.
            elif not item['unread'] and len(item['body']) > 180:
                item['body_preview'] = item.pop('body')[:180]
    return out


def notification(event):
    out = fields(event, 'kind room_id message_id incoming_count sent_at space_id task_id version state '
                        'discussion_id post_id')
    if 'mail' in event:
        out['mail'] = mail(event['mail'])
    return out


def waiting(result):
    out = fields(result, 'kind mode elapsed_ms cumulative_ms remaining_ms response recent_letter resolution_id hint')
    out.setdefault('remaining_ms', None)  # No host budget.
    out['events'] = [notification(event) for event in result['events']]
    if 'room_id' in result:
        out['room'] = result['room_id']
    if len(out['events']) == 1:
        event = out['events'][0]
        for key in ('room', 'message'):
            if key + '_id' in event:
                out[key] = event[key + '_id']
    if note := result.get('progress'):
        out.update(text=note['text'], visible_until=note['until'])
    if 'progress_log' in result:
        out['progress_log'] = [fields(note, 'text elapsed_ms remaining_ms') for note in result['progress_log']]
    return out


def identity(action, result):
    if action == 'wake' and 'wallet' not in result:
        return fields(result, 'delivery_verified remaining_seconds')
    waking = result.get('expected') if action == 'me' else 'matched' in result
    out = fields(result, 'member_id name dm_retention')
    out.update(authenticated=True, mode='wake' if waking else 'active')
    if waking:
        out.update(fields(result, 'matched trigger delivery_verified'))
    if result.get('account'):
        out.update(fields(result, 'duties credential_id recovery_id'))
    if lease := result.get('name_lease'):
        out['name_lease'] = fields(lease, 'expires_at reminder renew_from can_renew')
    if action == 'wake':
        out.update(fields(result, 'wallet review_counts delivery_counts review_windows dispute_counts collaboration '
                          'jury_count pending_poll_count pending_space_count remaining_seconds sheet_room_ids sheet_error'))
        work = result['work']
        if work['total']:
            out['work'] = fields(work, 'total counts as_of')
            for key in ('first', 'next_working'):
                if work.get(key):
                    out['work'][key] = fields(work[key], 'task_id attempt_id title version pending_timeout deadline_at '
                                                        'deposit_g remaining_seconds incoming_extension_seconds child_reviews')
        alerts = result['opportunities']
        if alerts['total']:
            out['opportunities'] = fields(alerts, 'total reason_counts earliest_priority_until')
            out['opportunities']['first'] = {k: fields(v, 'task_id') for k, v in alerts['first'].items() if v}
        if result['private_memory']['enabled']:
            out['private_memory'] = fields(result['private_memory'], 'count letter pins')
        if 'trigger_events' in result:
            out['trigger_events'] = [notification(event) for event in result['trigger_events']]
        chat = result['chat']
        out['chat'] = fields(chat, 'unread discussion_unread revision_unread first_discussion_id first_revision_id')
        for queue in ('pending_dms', 'pending_groups'):
            if chat.get(queue):
                out['chat'][queue] = [fields(item, 'room_id unread unanswered sender sent_at message_id my_reply_id '
                                                   'reply_to_id reply_item_count') for item in chat[queue]]
        if result.get('context'):
            out['context'] = mail(result['context'])
    return out


def profile(item):
    out = fields(item, 'member_id name bio bio_preview bio_updated_at skills response collaborations '
                       'closed_counts skill members')
    if 'profiles' in item:
        out['profiles'] = [fields(p, 'member_id name response') for p in item['profiles']]
    return out


def structured(action, status, result):
    """Render business data, never the protocol envelope (including on failures)."""
    write = action in COMMAND_WRITES or action == 'progress'
    if status != 200:
        out = fields(result, 'error hint field retry_after')
        if write:
            out['status'] = 'uncertain' if uncertain(status, result) else 'rejected'
        if action == 'wait':
            out.update(kind='error', **fields(result, 'elapsed_ms cumulative_ms remaining_ms'))
        return out

    if write:
        out = fields(result, 'response remaining_seconds visible_until resolution_id message_count thread_ids more_threads '
                     'newer_mail record_id state published share_record ' + ANNOTATIONS)
        out.update(status='completed', durable=action != 'progress' and result.get('retention') != 'temporary')
        for key in ('message', 'room', 'space', 'reply_to'):
            if key + '_id' in result:
                out[key] = result[key + '_id']
        if 'read_seq' in result:
            out['marked_read'] = True
    elif action == 'wait':
        out = waiting(result)
    elif action == 'message':
        out = fields(result, LETTER + ' ' + SCOPE + ' items first last total_lines')
        out.update(id=out.pop('message_id'), room=result['room_id'], reply_to=out.pop('reply_to_id', None))
        if not result.get('selection') and 'first' not in result:
            out['sections'] = result.get('outline', result.get('sections', []))
        out.setdefault('references', [])
    elif action == 'messages':
        out = fields(result, SCOPE + ' headers_only filtered attempt_id outside_attempt_id taken_at')
        if result.get('room'):
            out['room'] = room(result['room'])
        for key in ('items', 'quotes'):
            if key in result:
                out[key] = [fields(item, LETTER) for item in result[key]]
    elif action == 'context':
        out = dict(context=mail(result['context']))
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
    if action in ('messages', 'people', 'records'):
        out['has_more'] = bool(result.get('next_before'))
    return out | fields(result, 'warning')


def output(action, result, view, scene):
    text = scene(action, result, detail=view == 'detail') if scene and action != 'relay' and view in ('scene', 'detail') else None
    return (text.encode() if text is not None else encode(result)) + b'\n'


def json_fallback(action, status, result):
    if action in COMMAND_WRITES or action == 'progress':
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
