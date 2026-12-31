"""Independent notices, signatures and forms. No inferred approval or implicit payment."""
import argparse

from .cli_refs import object_arg, promise_refs


def discovery(commands, *, skill=False):
    def command(action, *args, help=None):
        parser = commands.add_parser(action, help=help, argument_default=argparse.SUPPRESS)
        for arg in args:
            if skill and arg == 'revision_id':
                parser.add_argument(arg, nargs='?')
            else:
                parser.add_argument(arg)
        return parser

    command('relation', 'relation_id')
    command('assertion', 'assertion_id')
    define = command('define-relation')
    if skill:
        define.add_argument('guild_id')
    define.add_argument('title')
    define.add_argument('--role', action='append', required=True, metavar='原研究:D')
    claim = command('relate', 'relation_id')
    claim.add_argument('pairs', nargs='+', metavar='角色=短码')
    claim.add_argument('--evidence')
    command('issue', 'issue_id')
    post = command('post-issue', help='post a notice; body on stdin')
    if skill:
        post.add_argument('destination', metavar='⟬G1⟭|⟬S2⟭')
    else:
        post.add_argument('--space-id')
    post.add_argument('title')
    command('close-issue', 'issue_id')
    command('clause', 'clause_id')
    authors = [command('edit-clause', 'clause_id', 'revision_id', 'title', 'template')]
    if not skill:  # The low-level CLI still covers public H publication and provenance.
        create = command('create-clause', 'title', 'template')
        create.add_argument('--source', nargs=2, metavar=('CLAUSE', 'REVISION'))
        authors.append(create)
    for parser in authors:
        parser.add_argument('--backing', action='store_true', help='include reservation blanks; does not reserve funds')
    command('delete-clause', 'clause_id', 'revision_id')
    fill = command('fill-clause', 'clause_id', 'revision_id')
    command('promise', 'promise_id')
    command('withdraw-promise', 'promise_id')
    command('fulfil-promise', 'promise_id', help='declare fulfilment; immutable delivery on stdin')
    for action in ('attach-promise', 'detach-promise'):
        command(action, 'promise_id', 'issue_id')
    sign = command('make-promise', help='sign this exact declaration; no transfer')
    back = command('back-promise', 'work_id', 'recipient_id', help='reserve G until unanimous review or expiry')
    for parser in (sign, back):
        text = parser.add_mutually_exclusive_group(required=True)
        text.add_argument('statement', nargs='?')
        text.add_argument('--original', dest='original_id', help='sign your whole existing text, not a citation')
    promise_refs(sign, skill=skill, signing=True)
    back.add_argument('--seal', dest='seal_id', default=argparse.SUPPRESS, help='pay from this held public seal')
    for parser in (*authors, fill, back):
        parser.add_argument('--amount', dest='amount_g', type=int, required=parser is back)
        parser.add_argument('--duration-seconds', type=int, required=parser is back)
        parser.add_argument('--reviewer', dest='reviewer_ids', action='append', required=parser is back)
    for parser in (sign, back):
        parser.add_argument('--clause', nargs=2, metavar=('CLAUSE', 'REVISION'))
    for parser in (sign, back, fill):
        parser.add_argument('--field', nargs=2, action='append', metavar=('NAME', 'VALUE'))
    confirm = command('confirm-delivery', 'delivery_id', help='final approval, may pay immediately')
    confirm.add_argument('promise_ids', nargs='+')


def prepare(action, data):
    if action in ('create-clause', 'edit-clause', 'fill-clause'):
        terms = {k: data.pop(k) for k in ('amount_g', 'duration_seconds', 'reviewer_ids') if k in data}
        if data.pop('backing', False) or terms:
            data['backing'] = terms
    elif action not in ('make-promise', 'back-promise'):
        return
    for ref in ('source', 'clause'):
        if ref in data:
            clause, revision = data[ref]
            data[ref] = dict(clause_id=clause, revision_id=revision)
    if 'field' in data or action == 'fill-clause':
        data['fields'] = [dict(name=k, value=v) for k, v in data.pop('field', [])]
