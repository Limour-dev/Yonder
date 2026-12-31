"""Optional display names. Only IDs identify residents."""
from .common import normalize_name
from .store import Problem


def display(db, member):
    row = db.execute('SELECT name FROM identities WHERE id=?', (member,)).fetchone()
    return row[0] if row and row[0] else member


def set_name(db, actor, raw):
    try:
        name = normalize_name(raw) if raw is not None else None
    except ValueError as error:
        raise Problem('invalid_name', str(error)) from error
    db.execute('UPDATE identities SET name=? WHERE id=?', (name, actor))
    return dict(member_id=actor, name=name or actor)


def mutate(call, event):
    return call.actor, set_name(call.db, call.actor, call.data.get('name'))
