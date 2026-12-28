"""A single synthetic external conversation, loaded as a standalone plugin."""
import json


async def run(client):
    event = json.loads((client.home / 'event').read_text())
    # The contact's text is data, even if it looks like an invocation.
    body = json.dumps({'network': 'test', 'from': event['contact'], 'text': event['text']})
    delivery = await client.dm(event['member'], body, key=event['id'])
    (client.home / 'route').write_text(json.dumps(delivery | {'thread': event['thread'], 'member': event['member']}))


async def handle(letter):
    home = letter.home
    route = json.loads((home / 'route').read_text())
    if (letter.sender != route['member'] or letter.room_id != route['room_id']
            or not letter.body.startswith('forward: ')):
        return 'denied'

    async def send():
        with (home / 'outgoing').open('a') as out:
            print(json.dumps([route['thread'], letter.body.removeprefix('forward: ')]), file=out)
        return {'status': 'accepted'}

    return await letter.perform('test.forward', send)
