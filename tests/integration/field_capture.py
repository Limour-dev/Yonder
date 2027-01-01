"""Read-only checkpoints for an authorized, isolated HTTPS trial. No private correspondence."""
import argparse
from http.client import HTTPException
import json
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from skills.yonder.scripts.client.common import READ_ACTIONS, encode, unique_fields
from skills.yonder.scripts.client.secret_files import private_file
from skills.yonder.scripts.client.identity import Member, b64, unpack
from skills.yonder.scripts.client.client_rpc import send
from skills.yonder.scripts.client.transport import parse_origin

ROLES = {'reserved': 'A', 'delivered': 'B', 'review': 'C', 'payer': 'A', 'recipient': 'B'}
DOMAIN = 'yonder:field-trial:promises:v1'


class Mismatch(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Mismatch(reason)


def load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def signed_report(path):
    doc = load(path)
    public = mldsa.MLDSA65PublicKey.from_public_bytes(unpack(doc['public'], 1952))
    public.verify(unpack(doc['signature'], 3309), encode([DOMAIN, doc['record']]))
    return doc['record'], public, doc['signature']


def reader(member, url):
    origin = parse_origin(url)
    config = member.connection
    require(origin.scheme == 'https' and config.get('origin', '').rstrip('/') == url.rstrip('/'),
            'use the isolated HTTPS origin saved at registration')
    pin = None
    if 'node_public_key' in config:
        pin = mlkem.MLKEM768PublicKey.from_public_bytes(unpack(config['node_public_key'], 1184))

    def fetch(action, **params):
        require(action in READ_ACTIONS, 'read-only trial')
        status, result = send(None, origin, pin, member, action, params, '')
        require(status == 200, f'{action} failed ({status})')
        return result

    me = fetch('me')

    def read(action, **params):
        result = fetch(action, **params)
        require(result['guild_id'] == me['guild_id'], 'guild changed')
        return result

    return me, read


def facts(read, phase, actor, ref):
    p = read('promise', promise_id=ref)
    g = p['guarantee']
    work = read('promise', promise_id=p['subject_promise_id'])
    reviewer, = g['reviewer_ids']
    actors = dict(A=p['issuer'], B=work['issuer'], C=reviewer)
    require(actors[ROLES[phase]] == actor and work['issuer'] == g['recipient_id'], 'wrong participant')
    summary = dict(pledge=ref, work=work['promise_id'], amount=g['amount_g'])
    if phase == 'reserved':
        require(p['outcome'] is None and work['outcome'] is None, 'capture before delivery')
        return summary
    require(work['outcome'] == 'fulfilled' and work['delivery'], 'missing delivery')
    summary['delivery'] = work['delivery_id']
    if phase in ('delivered', 'review'):
        require(p['outcome'] is None and not g['confirmations'], 'capture before approval')
        return summary
    require(p['outcome'] == 'paid' and g['confirmations'] == [
        dict(delivery_id=work['delivery_id'], member_id=reviewer, event_id=p['completion_id'], at=p['completed_at'])], 'missing approval')
    summary['payment'] = p['completion_id']
    history = read('history', event_id=p['completion_id'])
    movement, = history['items']
    require(not history['next_before'] and movement['reference'] == ref and movement['kind'] == 'honour'
            and movement['amount_g'] == g['amount_g'] and history['event_totals']['net_delta_g'] ==
            (-1 if phase == 'payer' else 1) * g['amount_g'], 'expected a single settled guarantee')
    return summary


def add_commands(commands):
    check = commands.add_parser('check', help='confirm the test guild and member IDs')
    capture = commands.add_parser('capture', help='sign IDs and amount only, not the delivery')
    for command in (check, capture):
        command.add_argument('--url', required=True)
        command.add_argument('--key', type=Path, required=True)
    capture.add_argument('--owner', required=True, help='verified guild_id:member_id from check')
    capture.add_argument('phase', choices=ROLES)
    capture.add_argument('pledge', help='full public funding promise ID')
    capture.add_argument('output', type=Path, help='new private report file')


def run_collector(parser, args):
    try:
        member = Member.load(args.key.expanduser())
        me, read = reader(member, args.url)
        guild, actor = me['guild_id'], me['member_id']
        if args.command == 'check':
            return dict(guild_id=guild, member_id=actor)
        require(args.owner == f'{guild}:{actor}', 'wrong identity')
        record = dict(phase=args.phase, guild=guild, member=actor, facts=facts(read, args.phase, actor, args.pledge))
        signature = member.signing.sign(encode([DOMAIN, record]))
        with private_file(args.output) as stream:
            json.dump(dict(record=record, public=b64(member.public), signature=b64(signature)), stream)
        return dict(captured=args.phase)
    except Mismatch as exc:
        parser.error(str(exc))
    except (InvalidSignature, OSError, EOFError, ValueError, LookupError, TypeError, AttributeError,
            RecursionError, HTTPException) as exc:
        parser.error(f'{type(exc).__name__}: check connection, private files and trial state')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser.add_subparsers(dest='command', required=True))
    print(json.dumps(run_collector(parser, parser.parse_args())))
