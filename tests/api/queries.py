"""Build an unregistered Q for one API read."""
from yonder import questions
from yonder.common import encode, hex_id


def ask(sql, **options):
    text = encode(['ask', dict(sql=sql, **options)]).decode()
    return dict(questions=[text], question_id=hex_id(questions.identity(text)))
