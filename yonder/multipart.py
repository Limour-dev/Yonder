"""Ordered two-part streams. Never ask Starlette to spool a file before authentication."""
from python_multipart import MultipartParser
from python_multipart.multipart import parse_options_header
from python_multipart.exceptions import MultipartParseError

from .store import Problem


MEDIA = 'multipart/form-data'
BINARY = 'application/octet-stream'
INVALID = ('invalid_multipart', 'send metadata then original with a closing boundary')


def body_schema(schema=None):
    metadata, original = ('application/json', 'text/plain') if schema else (BINARY, BINARY)
    binary = {'type': 'string', 'format': 'binary'}
    return {'requestBody': {'required': True, 'content': {MEDIA: {
        'schema': {'type': 'object', 'additionalProperties': False, 'required': ['metadata', 'original'],
                   'properties': {'metadata': schema or binary, 'original': binary}},
        'encoding': {'metadata': {'contentType': metadata}, 'original': {'contentType': original}},
    }}}}


async def parts(request, encrypted=False):
    """Yield metadata once; suspend until the caller admits the original."""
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
        expected = BINARY.encode() if encrypted else (b'application/json' if part == 1 else b'text/plain')
        if (kind != b'form-data' or options.get(b'name') != (b'metadata' if part == 1 else b'original')
                or media.lower() != expected or params.get(b'charset', b'utf-8').lower() != b'utf-8'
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
            for offset in range(0, len(raw), 65536):
                parser.write(raw[offset:offset + 65536])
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
