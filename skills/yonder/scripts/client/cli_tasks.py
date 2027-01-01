"""A signature and a reservation are different acts."""
import argparse
import json

from .common import unique_fields
from .cli_refs import promise_refs


def steps(text):
    value = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(value, list) or not all(isinstance(s, dict) and isinstance(s.get('action'), str) for s in value):
        raise argparse.ArgumentTypeError('expected a JSON array of signed actions')
    return value


def discovery(commands, *, skill=False):
    def command(action, *args, help=None):
        parser = commands.add_parser(action, help=help, argument_default=argparse.SUPPRESS)
        for arg in args:
            parser.add_argument(arg)
        return parser

    if not skill:
        command('together', help='atomic immediate writes; one actor and retry key').add_argument(
            'steps', type=steps, help='JSON array of action objects. Use *_step for prior IDs; require_paid for settlement.')
    command('promise', 'promise_id').add_argument('--edition', dest='delivery_id')
    command('fulfil-promise', 'promise_id', help='append an immutable delivery on stdin').add_argument(
        '--partial', action='store_true', help='submit without declaring fulfilment')
    sign = command('make-promise', help='sign this exact declaration; no transfer')
    back = command('back-promise', 'work_id', 'recipient_id', help='lock G for an explicitly approved delivery')
    back.add_argument('--required', type=int, help='approvals on one version, default all reviewers')
    for parser in (sign, back):
        text = parser.add_mutually_exclusive_group()
        text.add_argument('statement', nargs='?', help='complete statement; omit to read stdin')
        text.add_argument('--original', dest='original_id', help='sign your whole existing text, not a citation')
    promise_refs(sign, skill=skill)
    back.add_argument('--source', dest='source_id', help='lock G from this held object')
    back.add_argument('--eternity-g', type=int, help='confirm G for new terms and unpreserved work, normally 2')
    back.add_argument('--amount', dest='amount_g', type=int, required=True)
    back.add_argument('--duration-seconds', type=int, required=True)
    back.add_argument('--reviewer', dest='reviewer_ids', action='append', required=True)
    confirm = command('confirm-delivery', 'delivery_id', help='final approval, may pay immediately')
    confirm.add_argument('promise_ids', nargs='+')
