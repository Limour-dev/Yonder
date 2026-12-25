"""Keyset continuations. A cursor confers no authority; every query rechecks visibility."""
import base64
import re
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field, PlainSerializer

from .parameters import QUERY_PAGE_SIZE


PageSize = Annotated[int, Field(ge=1, le=QUERY_PAGE_SIZE, description='Maximum items per read; omitted uses the maximum')]
Token = Annotated[str, Field(pattern=r'^p1\.[A-Za-z0-9_-]{2,64}$', description='Opaque continuation. Repeat the same query with this value; omit for a first page.')]


def token(position):
    return 'p1.' + base64.urlsafe_b64encode(str(position).encode('ascii')).rstrip(b'=').decode('ascii')


def position(value):
    raw = base64.urlsafe_b64decode(value[3:] + '===').decode('ascii')
    if token(raw) != value or not re.fullmatch(r'(?:(?:waiting|reopened|[1-9][0-9]{0,18}):)?[1-9][0-9]{0,18}', raw):
        raise ValueError('invalid cursor')
    if any(int(part) >= 1 << 63 for part in raw.split(':') if part.isdigit()):
        raise ValueError('invalid cursor')
    return raw if ':' in raw else int(raw)


def sequential(value):
    if type(position(value)) is not int:
        raise ValueError('wrong cursor order')
    return value


Cursor = Annotated[Token, AfterValidator(sequential), PlainSerializer(position)]
SortedCursor = Annotated[Token, PlainSerializer(position)]
Continuation = Annotated[Token, BeforeValidator(token)]


def tag_token(tag):
    return 't1.' + base64.urlsafe_b64encode(tag.encode()).rstrip(b'=').decode('ascii')


def tag_position(value):
    tag = base64.urlsafe_b64decode(value[3:] + '===').decode()
    if not tag or tag_token(tag) != value:
        raise ValueError('invalid tag cursor')
    return tag


TagToken = Annotated[str, Field(pattern=r'^t1\.[A-Za-z0-9_-]+$')]


def tag_cursor(value):
    tag_position(value)
    return value


TagCursor = Annotated[TagToken, AfterValidator(tag_cursor), PlainSerializer(tag_position)]
TagContinuation = Annotated[TagToken, BeforeValidator(tag_token)]
