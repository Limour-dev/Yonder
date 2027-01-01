"""Two ways to authorize a member request. Neither is part of a C."""
from dataclasses import dataclass, replace
import re
from types import MappingProxyType

from .addresses import Address, WrongOrigin
from .cli_forms import INVALID, CommandForm, Steps, fill, intern, multiple, revise
from .cli_request import InvalidRequest

ANSWER = re.compile(r'\{这次\.([^{}]+)\}')


def bind_actor(part, visit):
    """Apply self to the current request only, never the remaining original."""
    slots = {k for k, v in part.fixed.items() if v == 'self' and part.definition.roles[k][0] == 'U'}
    if not slots:
        return part
    if visit is None or visit.current_origin() != part.origin:
        raise WrongOrigin
    actor = Address(*part.origin, 'U', int(visit.membership[1]['member_id'], 16))
    return replace(part, fixed=part.fixed | dict.fromkeys(slots, actor.frame()))


def prepare(form, pairs, visit=None):
    """A last-minute shared input belongs to the rest as well, unlike a confirmation."""
    first = form.forms[0] if isinstance(form, Steps) else form
    if first.wording and any(not p.startswith('确认=') for p in pairs):
        raise InvalidRequest('invalid_form', '请先填写并核对写成的原文，再单独决定是否实施。')
    if isinstance(form, Steps) and form.first_end == 1:
        fields = [p for p in pairs if not p.startswith('确认=')]
        if any(not any(i == 0 for i, _ in form.slots(p.partition('=')[0])) for p in fields):
            raise InvalidRequest(*INVALID)
        form = revise(form, fields, None)
        pairs = [p for p in pairs if p.startswith('确认=')]
    return form, now(form, pairs, visit)


def now(form, pairs, visit=None):
    """Called only for a terminal !. Consume confirmation here, never as a role."""
    if isinstance(form, Steps) and form.first_end > 1:
        if pairs != ['确认=' + form.consent]:
            raise InvalidRequest('confirmation_required', '请先填完并核对整组，再逐项确认：确认=' + form.consent + " '!'")
        steps = []
        for i, part in enumerate(form.forms[:form.first_end]):
            links = {role: origin for (pos, role), origin in form.links.items() if pos == i}
            if part.vacant - links.keys() or part.sources:
                raise InvalidRequest('incomplete_command', '请先填写或选定每一项，核对新 C 后再实施。')
            step = _member_request(bind_actor(part, visit))
            del step['key']
            step.pop('guild_id', None)
            for role, source in links.items():
                target = part.definition.roles[role][1]
                field = form.output(source)
                n = source[0] + 1
                if target.endswith('_ids'):
                    step[target] = [dict(step=n, field=field)]
                else:
                    step[target.removesuffix('_id') + '_step'] = n if target == field else dict(step=n, field=field)
            if step['action'] == 'confirm-delivery':
                step['require_paid'] = True
            steps.append(step)
        return dict(action='together', key=None, steps=steps)
    if isinstance(form, Steps):
        form = form.forms[0]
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
        raise InvalidRequest('confirmation_required', f"{cmd.effect} 核对后请在末尾亲自写 确认={cmd.consent} '!'。")
    return _member_request(bind_actor(filled, visit))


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
        if type(self.draft) is not bool or not isinstance(form, CommandForm):
            raise WrongOrigin
        for name in self.fields:
            if self.role(name) not in form.vacant:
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

    def role(self, name):
        if isinstance(self.form, Steps):
            for i, role in self.form.slots(name):
                if i == 0:
                    return role
            raise WrongOrigin
        return name

    def _means_owner(self, role, template):
        return template == '我' and 'U' in self.first.definition.roles[self.role(role)][0]

    def check_fixed(self):
        fixed = [k + '=' + v for k, v in self.fields.items() if not self._means_owner(k, v) and not ANSWER.search(v)]
        revise(self.form, fixed, None)

    def fulfil(self, owner, row):
        def value(role, template):
            if self._means_owner(role, template):
                return intern(Address(*self.form.origin, 'U', int(owner, 16)))
            return ANSWER.sub(lambda m: row[m[1]], template)

        fields = [k + '=' + value(k, v) for k, v in self.fields.items()]
        filled = revise(self.form, fields, None)
        return filled, None if self.draft else _member_request(filled)


def _member_request(form):
    # No part of the submitted text is reparsed as command line syntax.
    # The reader may have renamed a role since filling this form. Keep the original wording.
    operation = form.operation
    request = dict(action=operation, key=None)
    if form.relation:
        request['roles'] = [dict(name=k, kind=v) for k, v in form.relation]
    if any(v == 'self' and form.definition.roles[k][0] == 'U' for k, v in form.fixed.items()):
        raise InvalidRequest(*INVALID)
    if form.wording:
        request[form.wording.field] = form.written()
    for name, value in form.fixed.items():
        kind, field = form.definition.roles[name]
        if field == 'mention':
            continue
        if field == 'sql':
            request[field] = value.strip()
            continue
        value = int(value) if kind == 'number' else form.local(name)
        if field == 'target':
            field = {'V': 'subject_promise_id', 'G': 'guild_id', 'S': 'space_id'}[value[1]]
        if multiple(field):
            value = value.split(',')
        request[field] = value
    if operation in ('publish-article', 'revise', 'publish-with-source'):
        request.update(action='publish-article', share_with_guild=True)
        if operation == 'revise':
            origin = form.origin
            request['guild_id'] = intern(Address(*origin, 'G', origin[1]))
            request['relations'] = [dict(source_article_id=code, relation='revision') for code in request.pop('original')]
    elif operation in ('named-inlet', 'scoped-inlet'):
        request['action'] = 'set-inlet'
    elif operation in ('deliver', 'solicit'):
        request['action'] = 'send'
    elif operation in ('grant-read', 'grant-continuation', 'revoke-read'):
        permissions = {'grant-read': ['read'], 'grant-continuation': ['read', 'continue', 'cite'], 'revoke-read': []}
        request.update(action='draft-access', permissions=permissions[operation])
    elif operation in ('write-draft', 'continue-draft', 'inscribe'):
        request.update(action='write-draft')
        if 'space_access' in request:
            request['space_access'] = [r for r in request['space_access'].split() if r != 'none']
    elif operation == 'reside':
        request.update(action='enter-space', reside=True)
    elif operation == 'invite-through':
        request.update(action='grant-entry', right='invite')
    elif operation == 'register-question':
        request['definitions'] = [request.pop('definition')]
    elif operation == 'grant-through':
        request['action'] = 'grant-entry'
    elif operation == 'fix-object':
        request['place'] = True
    elif operation == 'move-g':
        request['action'] = 'deposit-g'
    elif operation == 'keep-from-object':
        request['action'] = 'make-eternal'
    elif operation == 'back-from-object':
        request['action'] = 'back-promise'
    elif operation == 'describe-object':
        request['action'] = 'publish-profile'
    elif operation == 'ask':
        request.update(save_only=True, before=None)
    return request
