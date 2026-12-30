"""Two ways to authorize a member request. Neither is part of a C."""
from dataclasses import dataclass
import re
from types import MappingProxyType

from .addresses import Address, WrongOrigin
from .cli_forms import INVALID, CommandForm, Steps, fill, intern
from .cli_request import InvalidRequest
from .relation import bound_address

ANSWER = re.compile(r'\{这次\.([^{}]+)\}')


def now(form, pairs):
    """Called only for a terminal !. Consume confirmation here, never as a role."""
    if isinstance(form, Steps) and form.links is None:
        if pairs != ['确认=' + form.consent]:
            raise InvalidRequest('confirmation_required', '请先填完并核对整组，再逐项确认：确认=' + form.consent + " '!'")
        steps = []
        for part in form.forms:
            if part.vacant or part.sources:
                raise InvalidRequest('incomplete_command', '请先填写或选定每一项，核对新 C 后再实施。')
            step = _member_request(part)
            del step['key']
            steps.append(step)
        return dict(action='together', key=None, steps=steps)
    if not isinstance(form, CommandForm):
        raise InvalidRequest(*INVALID)
    fields = []
    confirmed = False
    cmd = form.definition
    if form.sources:
        raise InvalidRequest('choice_required', '请先用 --pick 选定答案，核对新 C 后再决定是否实施。')
    for pair in pairs:
        name, _, value = pair.partition('=')
        if name != '确认':
            fields.append(pair)
        elif confirmed or not cmd.consent or value != cmd.consent:
            raise InvalidRequest(*INVALID)
        else:
            confirmed = True
    filled = fill(form, fields)
    if missing := filled.vacant:
        raise InvalidRequest('incomplete_command', '尚未填写：' + '、'.join(sorted(missing)))
    if cmd.consent and not confirmed:
        raise InvalidRequest('confirmation_required', f"{filled.effect()} 核对后请在末尾亲自写 确认={cmd.consent} '!'。")
    return _member_request(filled)


@dataclass(frozen=True)
class Delegation:
    """Check the same limits at permit and fulfil, before looking at any answer."""
    form: CommandForm | Steps
    fields: dict
    draft: bool

    def __post_init__(self):
        if isinstance(self.form, Steps) and not self.draft:
            raise WrongOrigin
        form = self.first
        if type(self.draft) is not bool or not isinstance(form, CommandForm) or not self.fields.keys() <= form.vacant:
            raise WrongOrigin
        object.__setattr__(self, 'fields', MappingProxyType(self.fields.copy()))
        if self.draft:
            return
        cmd = form.definition
        if form.sources or cmd.consent or form.vacant != self.fields.keys():
            raise WrongOrigin
        if not cmd.advance or not cmd.advance.accepts(self.fields):
            raise WrongOrigin

    @property
    def first(self):
        return self.form.forms[0] if isinstance(self.form, Steps) else self.form

    def _means_owner(self, role, template):
        return template == '我' and 'U' in self.first.definition.roles[role][0]

    def check_fixed(self):
        fixed = ((k, v) for k, v in self.fields.items() if not self._means_owner(k, v) and not ANSWER.search(v))
        self.first.filled(fixed)

    def fulfil(self, owner, row):
        def value(role, template):
            if self._means_owner(role, template):
                return intern(Address(*self.form.origin, 'U', int(owner, 16)))
            return ANSWER.sub(lambda m: row[m[1]], template)

        filled = self.first.filled((k, value(k, v)) for k, v in self.fields.items())
        if isinstance(self.form, Steps):
            return self.form.start_with(filled), None
        return filled, None if self.draft else _member_request(filled)


def _member_request(form):
    # No part of the submitted text is reparsed as command line syntax.
    # The reader may have renamed a role since filling this form. Keep the original wording.
    operation = form.operation
    request = dict(action=operation, key=None)
    for name, value in form.fixed.items():
        kind, field = form.definition.roles[name]
        if field == 'sql':
            request[field] = value.strip()
            continue
        if field == 'relation_id':
            request[field] = bound_address(form.origin, value, 'K').stable
            continue
        value = int(value) if kind == 'number' else form.local(name)
        if field == 'target':
            field = {'I': 'issue_id', 'V': 'subject_promise_id', 'G': 'guild_id', 'S': 'space_id'}[value[1]]
        if field.endswith('_ids'):
            value = [value]
        elif field == 'role':
            value = value.split(',')
        elif field == 'pairs':
            value = value.splitlines()
        request[field] = value
    if operation in ('poll-vote', 'space-vote'):
        request.update(action='poll-vote', with_reason=False)
        request['share_with_group' if operation == 'poll-vote' else 'share_with_space'] = True
    elif operation in ('publish-article', 'revise'):
        request.update(action='publish-article', share_with_guild=True)
        if operation == 'revise':
            origin = form.origin
            request['guild_id'] = intern(Address(*origin, 'G', origin[1]))
            request['relations'] = [dict(source_article_id=request.pop('original'), relation='revision')]
    elif operation in ('write-draft', 'continue-draft'):
        request.update(action='write-draft', share_with_future=True)
    elif operation == 'publish-profile':
        request['skills'] = [request['skills']]
    elif operation == 'describe-object':
        request['action'] = 'publish-profile'
    elif operation == 'ask':
        request.update(save_only=True, before=None)
    return request
