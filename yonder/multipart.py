"""Ordered two-part streams. Never ask Starlette to spool a file before authentication."""
from collections.abc import AsyncIterator
from typing import Annotated

from pydantic import BaseModel, WithJsonSchema
from python_multipart import MultipartParser
from python_multipart.multipart import parse_options_header
from python_multipart.exceptions import MultipartParseError

from .parameters import STREAM_CHUNK_BYTES
from .store import Problem


MEDIA = 'multipart/form-data'
BINARY = 'application/octet-stream'
PLAIN = {'metadata': 'application/json', 'original': 'text/plain'}
ENCRYPTED = dict.fromkeys(PLAIN, BINARY)
INVALID = ('invalid_multipart', 'send metadata then original with a closing boundary')


class Upload[T](BaseModel, strict=True, extra='forbid', arbitrary_types_allowed=True):
    """Ordered form. Only metadata is buffered; original is consumed after authorization."""
    metadata: T
    original: Annotated[AsyncIterator[bytes], WithJsonSchema({'type': 'string', 'format': 'binary'})]


def encoding(*, encrypted=False):
    # FastAPI derives the form schema but not the MIME type of each part.
    types = ENCRYPTED if encrypted else PLAIN
    fields = {name: {'contentType': media} for name, media in types.items()}
    return {'requestBody': {'content': {MEDIA: {'encoding': fields}}}}


async def parts(request, encrypted=False):
    """Yield metadata once; suspend until the caller admits the original."""
    fields = tuple((ENCRYPTED if encrypted else PLAIN).items())
    _, params = parse_options_header(request.headers['content-type'])
    boundary = params.get(b'boundary', b'')
    if not 1 <= len(boundary) <= 70:  # RFC 2046, bounds parser lookbehind
        raise Problem(*INVALID)
    headers = {}
    name, value, metadata = bytearray(), bytearray(), bytearray()
    part = 0
    ended = ready = False
    chunks = []

    def header_end():
        key = bytes(name.lower())
        if len(headers) >= 8 or key in headers:  # Only framing headers, never business metadata
            raise Problem(*INVALID)
        headers[key] = bytes(value)
        name.clear()
        value.clear()

    def begin():
        nonlocal part
        part += 1
        if part > 2:
            raise Problem(*INVALID)
        kind, options = parse_options_header(headers.get(b'content-disposition', b''))
        media, params = parse_options_header(headers.get(b'content-type', b''))
        field, expected = fields[part - 1]
        if (kind != b'form-data' or options.get(b'name') != field.encode()
                or media.lower() != expected.encode() or params.get(b'charset', b'utf-8').lower() != b'utf-8'
                or b'content-transfer-encoding' in headers or b'content-encoding' in headers):
            raise Problem(*INVALID)
        headers.clear()

    def data(raw, start, end):
        chunk = raw[start:end]
        if part == 1:
            request.state.reserve(chunk, encrypted)
            metadata.extend(chunk)
        elif chunk:
            chunks.append(chunk)

    def finish():
        nonlocal ready
        if part == 1:
            if not metadata:
                raise Problem(*INVALID)
            ready = True

    def close():
        nonlocal ended
        ended = True

    parser = MultipartParser(boundary, {
        'on_header_field': lambda b, i, j: name.extend(b[i:j]),
        'on_header_value': lambda b, i, j: value.extend(b[i:j]),
        'on_header_end': header_end, 'on_headers_finished': begin,
        'on_part_data': data, 'on_part_end': finish, 'on_end': close,
    })
    try:
        async for raw in request.stream():
            for offset in range(0, len(raw), STREAM_CHUNK_BYTES):
                parser.write(raw[offset:offset + STREAM_CHUNK_BYTES])
                if len(name) + len(value) > 8192:  # Bound unterminated MIME headers
                    raise Problem(*INVALID)
                if ready:
                    ready = False
                    yield bytes(metadata)
                    metadata.clear()
                for chunk in chunks:
                    yield chunk
                chunks.clear()
        parser.finalize()
    except MultipartParseError:
        raise Problem(*INVALID) from None
    if not ended or part != 2:
        raise Problem(*INVALID)
