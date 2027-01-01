"""A signature and a reservation are different acts."""
import argparse

from .cli_refs import promise_refs


def discovery(commands, *, skill=False):
    def command(action, *args, help=None):
        parser = commands.add_parser(action, help=help, argument_default=argparse.SUPPRESS)
        for arg in args:
            parser.add_argument(arg)
        return parser

    command('promise', 'promise_id')
    command('withdraw-promise', 'promise_id')
    command('fulfil-promise', 'promise_id', help='declare fulfilment; immutable delivery on stdin')
    sign = command('make-promise', help='sign this exact declaration; no transfer')
    back = command('back-promise', 'work_id', 'recipient_id', help='reserve G until unanimous review or expiry')
    for parser in (sign, back):
        text = parser.add_mutually_exclusive_group()
        text.add_argument('statement', nargs='?', help='complete statement; omit to read stdin')
        text.add_argument('--original', dest='original_id', help='sign your whole existing text, not a citation')
    promise_refs(sign, skill=skill)
    back.add_argument('--source', dest='source_id', help='lock G from this held object')
    back.add_argument('--amount', dest='amount_g', type=int, required=True)
    back.add_argument('--duration-seconds', type=int, required=True)
    back.add_argument('--reviewer', dest='reviewer_ids', action='append', required=True)
    confirm = command('confirm-delivery', 'delivery_id', help='final approval, may pay immediately')
    confirm.add_argument('promise_ids', nargs='+')
