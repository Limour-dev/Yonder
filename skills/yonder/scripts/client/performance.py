"""A resident with a local transport. No paths, secrets or decisions in a work."""
from pathlib import Path
from tempfile import TemporaryDirectory

from . import brief, cli_forms, decisions, guilds, text_refs, ydr
from .addresses import address_scope
from .cli_request import InvalidRequest
from .cli_writes import delivery_fields, expand_fields


class Player:
    def __init__(self, origin, member_id, send):
        self.origin = origin
        self.member = member_id
        self.membership = 200, dict(member_id=member_id)
        self.send = send

    def current_origin(self):
        return self.origin

    def play(self, source, filename, parameters, decide, *, scratch=None):
        # Even the local short-code book is scoped to this reading.
        with TemporaryDirectory(dir=scratch) as tmp, address_scope(Path(tmp)):
            module = ydr.Module(source, filename, self.origin, self, parameters=parameters)
            form = module.evaluate()
            if not isinstance(form, ydr.COMMAND):
                raise InvalidRequest('invalid_ydr', '需要导出 C。')
            while True:
                plan = cli_forms.parts(form)
                pairs, key, attachments = decide(plan)
                _, request = decisions.prepare(form, pairs, self)
                action = request.pop('action')
                request.pop('key')
                target = brief.Target()
                guilds.destination(target, request)
                for step in request.get('steps', ()):
                    target.expand(step, step['action'])
                target.expand(request, action)
                literal = expand_fields(action, request, target)
                if target.origin not in (None, self.origin):
                    raise brief.WrongOrigin
                if 'body' in request:
                    request['body'] = text_refs.expand(request['body'], verbatim=literal)
                if 'content_id' in request:
                    request['body'] = '\0{O:%016x:%016x:%s}' % (*self.origin, request.pop('content_id'))
                action, request = delivery_fields(action, request)
                if action == 'send' and 'object_id' not in request and request.keys() & {'member_id', 'room_id'}:
                    raise InvalidRequest('invalid_fields', '私人通信请在交互客户端核对邮局与加密设置。')
                status, receipt = self.send(self.member, action, request | attachments, key)
                if status != 200:
                    raise InvalidRequest(receipt['error'], receipt['hint'])
                if plan.first_end == len(plan.forms):
                    return receipt
                form = plan.rest(receipt)
