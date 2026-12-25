"""Poll all inbox pages, processing one unseen batch per DM per pass."""
from http.client import HTTPException
import json
import sys
import time

from .client import Rejected
from .protocol import reply


def process(client, facility, room_id):
    query = {'room_id': room_id}
    messages = client.call('unread', query)['items']
    for message in messages:
        mid = message['message_id']
        body = message['body']
        if isinstance(body, dict):
            body = client.call('download-unread', {'query': query, 'source': body['source']})
        result = reply(body, facility)
        if result is None:
            client.call('read-chat', {'room_id': room_id, 'message_ids': [mid]}, 'ignore:' + mid)
        else:
            # Acknowledge and reply in the same guild write. Never acknowledge a failed send.
            client.call('send', {'reply_to_id': mid, 'message_ids': [mid],
                                 'body': json.dumps(result, separators=(',', ':'))}, 'reply:' + mid)
    return len(messages)


def poll(client, facility):
    count = 0
    query = {}
    while True:
        page = client.call('inbox', query)
        for room in page['items']:
            if room['kind'] == 'dm' and room['unread']:
                count += process(client, facility, room['room_id'])
        if page['next_before'] is None:
            return count
        query = {'before': page['next_before']}


def serve(client, facility):
    delay = 1
    while True:
        try:
            if not poll(client, facility):
                time.sleep(5)
            delay = 1
        except (Rejected, OSError, HTTPException) as error:
            if isinstance(error, Rejected) and not error.retry:
                raise
            print(f'{error}; retry in {delay}s', file=sys.stderr)
            time.sleep(delay)
            delay = min(delay * 2, 60)
