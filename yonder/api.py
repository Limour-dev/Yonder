"""FastAPI application and offline OpenAPI export. No guild or keys needed for discovery."""
import argparse
import asyncio
import json
from contextlib import aclosing
import sqlite3
import sys
from typing import Annotated

from fastapi import APIRouter, Body, Depends, FastAPI, Form, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from pydantic import ValidationError
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from . import contract, questions, relay_stream, rpc, statements
from .common import unique_fields
from .domains import OPERATIONS, Access
from .endpoints import Endpoints, Member, signature
from .middleware import Admission, ResponseHeaders, WEB_ORIGIN_PATTERN
from .multipart import BINARY, MEDIA, Upload, encoding, parts
from .store import Problem

EARLY_AUTH_BYTES = 64 * 1024  # Reject large unsigned JSON before parsing it.


async def node(request: Request) -> Endpoints:
    return request.app.state.endpoints


Node = Annotated[Endpoints, Depends(node)]


def unique(raw):
    # Reject duplicate names before a dict loses the original pairs.
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise Problem('invalid_json', 'send UTF-8 JSON with unique keys') from None


class JsonRequest(Request):
    async def json(self):
        return self.decoded


class MultipartRequest(Request):
    """Expose the decoded first part and a lazy second part to FastAPI's Form binding."""
    async def form(self):
        return self.fields


class AdmittedRoute(APIRoute):
    """Inspect the matched route before FastAPI buffers the request body."""
    member = False

    def admit(self, request: Request, media: str):
        endpoints = request.app.state.endpoints
        headers = request.headers
        size = request.state.size
        if headers.get('content-type', '').partition(';')[0].strip().lower() != media:
            raise Problem('unsupported_media_type', 'expected ' + media, 415)
        budget = endpoints.request_limits
        if self.endpoint is records:
            budget = endpoints.streams.stream_addresses
            if size > relay_stream.LIMIT:
                raise Problem('invalid_size', 'invalid TLS record length', 413)
            if not endpoints.streams.available(headers.get(relay_stream.HEADER)):
                raise Problem('gone', 'reopen stream', 410)
        elif relay_stream.HEADER in headers:
            raise Problem('invalid_request', 'unexpected relay ticket')
        elif self.endpoint in (challenge, rpc_challenge):
            budget = endpoints.challenge_limits
            if self.endpoint is rpc_challenge and size:
                raise Problem('invalid_request', 'send an empty body')
        budget.require(request.state.address)
        if media != MEDIA:  # Multipart charges only buffered parts, not the streamed original.
            request.state.claim(size)
        if self.member and (media == MEDIA or size > EARLY_AUTH_BYTES) and not headers.get('authorization'):
            raise Problem('unauthorized', 'provide authorization', 401)
        if self.endpoint is encrypted:
            request.state.claim(size * 138)  # encrypted JSON: density unavailable before decryption

    def get_route_handler(self):
        handler = super().get_route_handler()
        media = self.body_field.field_info.media_type

        async def handle(request: Request):
            self.admit(request, media)
            if media == MEDIA:
                opaque = self.endpoint is encrypted_upload
                async with aclosing(parts(request, encrypted=opaque)) as stream:
                    metadata = await anext(stream)
                    if not opaque:
                        metadata = await asyncio.to_thread(unique, metadata)
                    incoming = MultipartRequest(request.scope, request.receive)
                    incoming.fields = FormData({'metadata': metadata, 'original': stream})
                    return await handler(incoming)
            if media == BINARY:
                return await handler(request)
            incoming = JsonRequest(request.scope, request.receive)
            raw = await incoming.body()
            request.state.reserve(raw)
            incoming.decoded = await asyncio.to_thread(unique, raw)
            return await handler(incoming)

        return handle


class MemberRoute(AdmittedRoute):
    member = True


async def guest(request: Request, endpoints: Node):
    endpoints.guest_limits.require(request.state.address)
    return endpoints


def errors(descriptions):
    return {status: {'model': contract.Error, 'description': description}
            for status, description in descriptions.items()}


TRANSPORT = errors({
    400: 'Malformed request, duplicate JSON keys, invalid_fields or failed integrity check. Correct before retrying.',
    403: 'Origin, host or operation not permitted.', 408: 'Stalled transfer. Retry identical input and key.',
    411: 'Content-Length required.', 415: 'Use the declared media type.',
    429: 'Rate or concurrency budget exhausted. Back off.',
    500: 'Outcome uncertain. Retry with identical input and key only.',
    503: 'Temporary resource shortage. Retry later or stream a large original.',
    'default': 'Unexpected rejection. Do not assume success.',
})
AUTH = errors({401: 'Proof rejected or session invalid. Fetch a fresh challenge and sign again.'})
INVISIBLE = errors({404: 'Not found or not visible. Do not infer existence.'})
CONFLICT = errors({409: 'Reload current state unless idempotency_conflict: never reuse this key for changed input.'})
STREAM_ERRORS = errors({409: 'Concurrent record exchange. Reopen the stream.', 410: 'Ticket expired. Reopen.',
                        413: 'TLS record exceeds framing limit.'})

Guest = Annotated[Endpoints, Depends(guest)]
public = APIRouter(prefix='/v1', tags=['public'], route_class=AdmittedRoute)
members = APIRouter(prefix='/v1', route_class=MemberRoute, responses=AUTH)


@public.post('/protocol')
async def protocol(data: contract.Empty, endpoints: Guest) -> contract.Protocol:
    """Public constants for signing and encryption. Defaults are the actual values."""
    return contract.Protocol()


@public.post('/challenge')
async def challenge(data: contract.Empty, endpoints: Node) -> contract.Challenge:
    """Issue a single-use challenge for a member proof."""
    nonce = endpoints.challenges.challenge()
    if nonce is None:
        raise Problem('busy', 'retry later', 503)
    return contract.Challenge(challenge=nonce.hex())


@public.post('/guest-catalogue', name='guest-catalogue')
async def catalogue(data: contract.CatalogueQuery, endpoints: Guest) -> contract.Catalogue:
    """Follow next_before until null, even when a search page is empty."""
    return await endpoints.guest_read('guest-catalogue', contract.adapter(contract.CatalogueQuery).dump_python(data))


TEXT = {200: {'content': {'text/plain': {'schema': {'type': 'string'}}},
              'headers': {'Content-Length': {'schema': {'type': 'integer'}, 'description': 'UTF-8 bytes'}}}}


async def content(directory, source):
    chunks = source.chunks(directory)
    while (block := await asyncio.to_thread(next, chunks, None)) is not None:
        yield block


def download(directory, source):
    return StreamingResponse(content(directory, source), media_type='text/plain',
                             headers={'Content-Length': str(source.size)})


@public.post('/guest-article', name='guest-article', response_class=StreamingResponse, responses=TEXT | INVISIBLE)
async def article(data: contract.ArticleQuery, endpoints: Guest):
    """Stream the complete guest-visible article as UTF-8. Access is rechecked on every request."""
    return download(endpoints.directory, await endpoints.guest_read('guest-article', data))


proof = APIKeyHeader(name='Authorization', scheme_name='MemberProof', auto_error=False,
                     description='Single-use ML-DSA-65 member proof; see signing rules above')
bearer = HTTPBearer(scheme_name='ReadSession', auto_error=False, description='Short-lived read session only')
Proof = Annotated[str | None, Security(proof)]
Session = Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]
Key = Annotated[contract.WriteKey, Header(alias='Idempotency-Key', description='Reuse only for identical retries')]
RelayKey = Annotated[contract.RelayKey, Header(alias='Idempotency-Key', description='Volatile control only')]


async def verify(request, endpoints, auth, data, key=''):
    try:
        nonce = (auth or '').split(' ')[1]
        endpoints.challenges.consume(bytes.fromhex(nonce))
    except (IndexError, ValueError):
        raise Problem('unauthorized', 'sign using a fresh challenge', 401) from None
    return await signature(auth, nonce, request.scope['route'].unique_id, data, key)


async def signed(request: Request, endpoints: Node, auth: Proof, key: Key) -> Member:
    return await verify(request, endpoints, auth, await request.json(), key)


async def relay(request: Request, endpoints: Node, auth: Proof, key: RelayKey) -> Member:
    return await verify(request, endpoints, auth, await request.json(), key)


async def signal(request: Request, endpoints: Node, auth: Proof) -> Member:
    if 'Idempotency-Key' in request.headers:
        raise Problem('invalid_key', 'omit the key for temporary signals')
    return await verify(request, endpoints, auth, await request.json())


async def read(request: Request, endpoints: Node, auth: Proof, session: Session) -> Member:
    if 'Idempotency-Key' in request.headers:
        raise Problem('invalid_key', 'omit the key on reads')
    if session and session.scheme == 'Bearer':
        handle = endpoints.sessions.resolve(session.credentials)
        if not handle:
            raise Problem('invalid_token', 'sign a fresh read', 401)
        return Member(handle, token=session.credentials)
    return await verify(request, endpoints, auth, await request.json())


async def signed_upload(request: Request, endpoints: Node, auth: Proof, key: Key) -> Member:
    form = await request.form()
    return await verify(request, endpoints, auth, form['metadata'], key)


@members.post('/end-session', name='end-session', tags=['session'])
async def logout(data: contract.Empty, request: Request, endpoints: Node, auth: Session) -> contract.Empty:
    """Revoke the current bearer token and wake its pending waits."""
    if not auth or auth.scheme != 'Bearer' or 'Idempotency-Key' in request.headers:
        raise Problem('unauthorized', 'expected a read session', 401)
    if endpoints.sessions.resolve(auth.credentials, discard=True) is None:
        raise Problem('invalid_token', 'sign a fresh read', 401)
    return {}


def register(invocation):
    action, op = invocation.action, invocation.operation
    name, model = invocation.operation_id, invocation.input
    path = '/' + action

    failures = INVISIBLE.copy()
    if not op.readable:
        failures.update(CONFLICT)
    if op.access is Access.RELAY:
        failures.update(errors({410: 'Transfer expired or revoked; do not reclaim.'}))
    elif op.access is Access.WAIT:
        failures.update(errors({409: 'Position lost. Obtain a new baseline.'}))

    if invocation.kind == 'upload':
        @members.put(path, name=name, tags=['originals'], response_model=op.result,
                     description=f'Send metadata first, then original. Replace {op.upload} with SHA256 hex of the '
                                 f'exact UTF-8 bytes. Sign metadata with {name}. ' + op.description,
                     responses=failures, openapi_extra=encoding())
        async def upload(form: Annotated[Upload[model], Form(media_type=MEDIA)], request: Request,
                         endpoints: Node, member: Annotated[Member, Depends(signed_upload)]):
            return await endpoints.upload(action, request, form.metadata, member, form.original)

    elif invocation.kind == 'download':
        @members.post(path + '/original', name=name, tags=['originals'],
                      response_class=StreamingResponse, responses=TEXT | failures)
        async def original(data: model, endpoints: Node,
                           member: Annotated[Member, Depends(read)]):
            """Stream one visible original; repeat the query without read_session. No offsets or ranges required."""
            source = await endpoints.download(action, data, member)
            return download(endpoints.directory, source)

    else:
        authorize = {Access.READ: read, Access.WAIT: read, Access.WRITE: signed,
                     Access.RELAY: relay, Access.SIGNAL: signal}[op.access]
        tag = op.handler.__module__.split('.')[-1]
        extra = {'x-yonder-access': op.access.name.lower()}
        if action == 'find':
            extra['x-yonder-relations'] = statements.vocabulary()
        if action == 'answers':
            extra['x-yonder-tables'] = questions.tables()
        if action in questions.SEARCHES:
            # Ordered output roles, including on empty pages. Find and ask derive theirs at read time.
            extra['x-yonder-answer-roles'] = [dict(name=name, kind=kind, field=field)
                                              for name, (kind, field) in questions.SEARCHES[action][2].items()]

        @members.post(path, name=name, tags=[tag], response_model=op.result, description=op.description,
                      responses=failures, openapi_extra=extra)
        async def operation(data: model, request: Request, endpoints: Node, member: Annotated[Member, Depends(authorize)]):
            return await endpoints.call(invocation, request, data, member)


INVOCATIONS = {}
for action, operation in OPERATIONS.items():
    for invocation in operation.invocations(action):
        if invocation.operation_id in INVOCATIONS:
            raise ValueError(f'Duplicate operationId: {invocation.operation_id}')
        INVOCATIONS[invocation.operation_id] = invocation
        register(invocation)


BINARY_RESULT = {200: {'content': {BINARY: {'schema': {'type': 'string', 'format': 'binary'}}}}}


binary = APIRouter(prefix='/rpc', route_class=AdmittedRoute, default_response_class=Response,
                   tags=['encrypted'], responses=BINARY_RESULT)

RpcFrame = Annotated[bytes, Body(media_type=BINARY, min_length=33)]
Records = Annotated[bytes, Body(media_type=BINARY, min_length=1, max_length=relay_stream.LIMIT)]
StreamName = Annotated[contract.RelayId, Header(alias=relay_stream.HEADER, description='Stream ticket name')]


@binary.post('/challenge', name='rpc-challenge', responses={200: {'content': {BINARY: {'schema': {
    'type': 'string', 'format': 'binary', 'minLength': 32, 'maxLength': 32}}}}})
async def rpc_challenge(endpoints: Node, empty: Annotated[bytes, Body(media_type=BINARY, max_length=0)] = b''):
    """Send an empty application/octet-stream POST without Origin. Receive a 32-byte single-use challenge."""
    nonce = endpoints.receiver.challenge()
    if not nonce:
        raise Problem('busy', 'retry later', 503)
    return Response(nonce, media_type=BINARY)


def rpc_input(operation_id, data, key, *, upload):
    """Bind the signed inner request to the same input model FastAPI uses."""
    invocation = INVOCATIONS.get(operation_id)
    if invocation is None or (invocation.kind == 'upload') != upload:
        raise Problem('unknown_action', 'check operationId', 404)
    try:
        contract.adapter(invocation.operation.key).validate_python(key)
        return invocation, contract.adapter(invocation.input).validate_python(data)
    except ValidationError:
        raise Problem('invalid_fields', 'check request fields') from None


async def rpc_operation(request, endpoints, frame, stream=None):
    upload = stream is not None
    try:
        envelope = await asyncio.to_thread(endpoints.receiver.receive, frame, upload=upload)
        reply_key, challenge, proof, operation_id, data, key, decryptor = envelope
    except (ValueError, RecursionError, TypeError, OSError):
        raise Problem('invalid_request', 'check ciphertext and challenge') from None
    try:
        member = await signature(proof, challenge.hex(), operation_id, data, key)
        invocation, data = rpc_input(operation_id, data, key, upload=upload)
        action = invocation.action
        if invocation.kind == 'download':
            source = await endpoints.download(action, data, member)
            stream = rpc.encrypt_original(content(endpoints.directory, source), reply_key, challenge)
            return StreamingResponse(stream, media_type=BINARY, headers={
                'Content-Length': str(source.size + 28), 'Yonder-Original': 'true'})
        if upload:
            result = await endpoints.upload(action, request, data, member, stream, decryptor)
        else:
            result = await endpoints.call(invocation, request, data, member)
        result = contract.adapter(invocation.operation.result).validate_python(result)
        status = 200
    except Problem as exc:
        status, result = exc.status, contract.error_payload(exc)
    except ValidationError:
        status, result = 500, contract.error_payload(Problem('invalid_response', 'retry with the same key and input', 500))
    body = await asyncio.to_thread(rpc.reply, reply_key, challenge, status, result)
    return Response(body, media_type=BINARY)


@binary.post('', name='rpc', responses={200: BINARY_RESULT[200] | {'headers': {
    'Yonder-Original': {'schema': {'const': 'true'}, 'description': 'Authenticated original instead of JSON'}}}})
async def encrypted(request: Request, endpoints: Node, frame: RpcFrame):
    """Exchange one encrypted member operation without Origin.

    Prefix the challenge to HPKE (ML-KEM-768, HKDF-SHA256, AES-256-GCM;
    info=request_domain || challenge) over a fresh 32-byte reply key followed by UTF-8 JSON
    `[proof,operationId,input,key]`. Use the JSON service's operation IDs, schemas and `protocol` defaults.
    Response: 12-byte nonce followed by AES-256-GCM ciphertext and tag over `[status,result]`,
    AAD=response_domain || challenge. Domain strings are UTF-8.
    For download operation IDs a successful response has Yonder-Original: true. Decrypt with
    the reply key as above but with AAD=download_domain || challenge. The plaintext is the
    original UTF-8, not JSON. Do not use any bytes before verifying the final tag.
    """
    return await rpc_operation(request, endpoints, frame)


@binary.put('', name='rpc-upload', openapi_extra=encoding(encrypted=True))
async def encrypted_upload(request: Request, endpoints: Node, form: Annotated[Upload[bytes], Form(media_type=MEDIA)]):
    """Send two binary multipart parts in order. metadata is raw challenge || HPKE ciphertext
    as in POST /rpc with info=upload_domain || challenge. Insert a fresh 32-byte AES-256 key,
    12-byte nonce and detached 16-byte GCM tag after the reply key and before JSON. Sign the
    upload operationId and its JSON metadata. original is the complete UTF-8 original encrypted
    with this key and nonce, AAD=info (ciphertext only). Receive [status,result] as for POST /rpc.
    """
    return await rpc_operation(request, endpoints, form.metadata, form.original)


async def records(endpoints: Node, name: StreamName, records: Records):
    """Exchange TLS 1.3 records on a scoped relay stream.

    Use the private key for the signed stream_key to unwrap the external PSK
    (HPKE info=relay_domain || name), identity `relay`. After the handshake send one
    newline-terminated JSON relay operation per exchange, omitting stream_key. Replies are
    newline-terminated JSON [status, result] using the relay response or error schema.
    Reopen after a lost reply or 409/410.
    """
    status, body = await endpoints.streams.stream_post(name, records)
    if status != 200:
        raise Problem('stream_rejected', 'reopen stream', status)
    return Response(body, media_type=BINARY)


def error(status, code, hint=None):
    return JSONResponse(contract.error_payload(Problem(code, hint, status)), status)


def create_app(endpoints=None, *, encrypted=False) -> FastAPI:
    app = FastAPIOffline(title='Yonder', version='3', redirect_slashes=False, redoc_url=None,
                         generate_unique_id_function=lambda route: route.name,
                         description=contract.RPC_DESCRIPTION if encrypted else contract.DESCRIPTION,
                         swagger_ui_parameters={'validatorUrl': None},
                         responses=TRANSPORT)
    app.state.endpoints = endpoints
    app.add_middleware(Admission, encrypted=encrypted)
    if not encrypted:
        app.add_middleware(CORSMiddleware, allow_origin_regex=WEB_ORIGIN_PATTERN, allow_methods=['POST', 'PUT'],
                           allow_headers=['Authorization', 'Content-Type', 'Idempotency-Key'],
                           allow_private_network=True)
    app.add_middleware(ResponseHeaders)

    @app.get('/healthz', include_in_schema=False)
    async def health(request: Request):
        status = request.app.state.settlement_status()
        return JSONResponse({'settlement': status}, 200 if status == 'ok' else 503)

    @app.exception_handler(Problem)
    async def rejected(request, exc):
        return JSONResponse(contract.error_payload(exc), exc.status)

    @app.exception_handler(ClientDisconnect)
    @app.exception_handler(ConnectionError)
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return error(400, 'invalid_fields', 'check request fields')

    @app.exception_handler(ResponseValidationError)
    @app.exception_handler(ValidationError)
    async def invalid_response(request, exc):
        return error(500, 'invalid_response', 'retry with the same key and input')

    @app.exception_handler(HTTPException)
    async def http(request, exc):
        return error(exc.status_code, {404: 'not_found', 405: 'method_not_allowed'}.get(exc.status_code, 'invalid_request'))

    @app.exception_handler(TimeoutError)
    async def timeout(request, exc):
        return error(408, 'timeout')

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    @app.exception_handler(MemoryError)
    async def unavailable(request, exc):
        return error(503, 'resource_unavailable')

    @app.exception_handler(Exception)
    async def internal(request, exc):
        return error(500, 'internal_error')

    streams = APIRouter(route_class=AdmittedRoute, tags=['relay'], default_response_class=Response,
                        responses=BINARY_RESULT | STREAM_ERRORS)
    streams.post('/rpc/stream' if encrypted else '/v1/relay-stream',
                 name='rpc-stream' if encrypted else 'relay-stream')(records)
    app.include_router(streams)
    if encrypted:
        app.include_router(binary)
    else:
        app.include_router(public)
        app.include_router(members)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rpc', action='store_true', help='export the encrypted-only service instead')
    json.dump(create_app(encrypted=parser.parse_args().rpc).openapi(), sys.stdout, sort_keys=True)
