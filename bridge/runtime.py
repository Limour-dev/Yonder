"""Optional DM dispatcher. Independent conversations can make progress concurrently."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from http.client import HTTPException
import json
import sys
from threading import Event

from .client import Client, Rejected


ACK = object()  # Explicitly mark read without replying. None leaves the letter alone.


@dataclass(frozen=True)
class Letter:
    client: Client
    room_id: str
    message: dict
    body: str

    @property
    def sender(self):
        return self.message['sender']

    @property
    def message_id(self):
        return self.message['message_id']

    def details(self):
        return self.client.call('message', {'message_id': self.message_id})

    def acknowledge(self):
        return self.client.call('read-chat', {'room_id': self.room_id, 'message_ids': [self.message_id]},
                                'ignore:' + self.message_id)

    def reply(self, body, **fields):
        # Never advance the cursor separately from the send.
        data = dict(reply_to_id=self.message_id, message_ids=[self.message_id], body=body, **fields)
        return self.client.call('send', data, 'reply:' + self.message_id)


def rooms(client):
    query = {}
    while True:
        page = client.call('inbox', query)
        for room in page['items']:
            if room['kind'] == 'dm' and room['unread']:
                yield room['room_id']
        if page['next_before'] is None:
            return
        query = {'before': page['next_before']}


def letters(client, room_id, *, drain=False):
    query = {'room_id': room_id}
    while True:
        page = client.call('unread', query)
        for message in page['items']:
            body = message['body']
            if isinstance(body, dict):
                body = client.call('download-unread', {'query': query, 'source': body['source']})
            yield Letter(client, room_id, message, body)
        if not drain or not page.get('more'):
            return


def process(client, handle, room_id, *, drain=False):
    count = 0
    for letter in letters(client, room_id, drain=drain):
        try:
            response = handle(letter)
            if isinstance(response, dict):
                response = json.dumps(response, separators=(',', ':'), allow_nan=False)
            if response is None:
                break  # Only an unbroken prefix of the queue can be acknowledged.
            if response is not ACK and (not isinstance(response, str) or not response.strip()):
                raise ValueError('expected a letter, ACK or None')
        except Exception as error:
            # Do not log private arguments or acknowledge a failed handler.
            print(f'{letter.message_id}: handler failed ({type(error).__name__})', file=sys.stderr)
            break
        if response is ACK:
            letter.acknowledge()
        else:
            letter.reply(response)
        count += 1
    return count


def poll(client, handle):
    """One batch per DM. An unfinished conversation does not block the others."""
    with ThreadPoolExecutor() as pool:
        jobs = [pool.submit(process, client, handle, room) for room in rooms(client)]
        return sum(job.result() for job in jobs)


def retry(stop, fn, *args, **options):
    delay = 1
    while not stop.is_set():
        try:
            return fn(*args, **options)
        except (Rejected, OSError, HTTPException) as error:
            if isinstance(error, Rejected) and not error.retry:
                raise
            print(f'{error}; retry in {delay}s', file=sys.stderr)
            stop.wait(delay)
            delay = min(delay * 2, 60)


def changes(client, after):
    events = client.wait(after)
    # One notice can cover many rooms. Reconcile on timeout too: a held
    # letter may expire or be read by another client without new arrivals.
    return events[0]['message_id'] if events else after, set(rooms(client))


def serve(client, handle):
    stop = Event()
    with ThreadPoolExecutor() as pool:
        watch = pool.submit(retry, stop, changes, client, 'start')
        active = {}
        pending = set()
        try:
            while True:
                done, _ = wait([watch, *active], return_when=FIRST_COMPLETED)
                if watch in done:
                    done.remove(watch)
                    after, unread = watch.result()
                    pending.update(unread)
                    watch = pool.submit(retry, stop, changes, client, after)
                for job in done:
                    active.pop(job)
                    job.result()
                # A notice during processing schedules a fresh read, never a second
                # concurrent handler for the same conversation.
                for room in pending.difference(active.values()):
                    pending.remove(room)
                    active[pool.submit(retry, stop, process, client, handle, room, drain=True)] = room
        finally:
            stop.set()
