"""FastAPI application and offline OpenAPI export. No guild or keys needed for discovery."""
import argparse
import asyncio
from base64 import b64decode
import json
import sqlite3
import sys
from typing import Annotated

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from pydantic import Json, ValidationError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from . import contract, relay_stream, rpc
from .common import ORIGINAL_WRITES, READ_ACTIONS, unique_fields
from .endpoints import Endpoints, Member, active, signature
from .middleware import Admission, BINARY, ResponseHeaders, WEB_ORIGIN_PATTERN
from .responses import RESULTS
from .store import Problem


async def node(request: Request) -> Endpoints:
    if request.scope.get('raw_path', request.url.path.encode()) != request.url.path.encode() or request.query_params:
        raise Problem('not_found', 'use the operation path without a query', 404)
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


class JsonRoute(APIRoute):
    """Give proof verification and FastAPI the same uncoerced JSON, parsed once off-loop."""
    def get_route_handler(self):
        handler = super().get_route_handler()
        if 'POST' not in self.methods:
            return handler  # Never buffer a streaming PUT.

        async def handle(request: Request):
            incoming = JsonRequest(request.scope, request.receive)
            incoming.decoded = await asyncio.to_thread(unique, await incoming.body())
            return await handler(incoming)

        return handle


async def guest(request: Request, endpoints: Node):
    if not endpoints.guest_limits.allow(request.state.address):
        raise Problem('rate_limited', 'retry later', 429)
    return endpoints


Guest = Annotated[Endpoints, Depends(guest)]
public = APIRouter(prefix='/v1', tags=['public'], route_class=JsonRoute)
members = APIRouter(prefix='/v1', route_class=JsonRoute)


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
    return await endpoints.guest_read('guest-catalogue', data)


TEXT = {200: {'content': {'text/plain': {'schema': {'type': 'string'}}},
              'headers': {'Content-Length': {'schema': {'type': 'integer'}, 'description': 'UTF-8 bytes'}}}}


async def content(directory, source):
    position = 0
    while position < source.size:
        block = await asyncio.to_thread(source.read, directory, position)
        position += len(block)
        yield block


def download(directory, source):
    return StreamingResponse(content(directory, source), media_type='text/plain',
                             headers={'Content-Length': str(source.size)})


@public.post('/guest-article', name='guest-article', response_class=StreamingResponse, responses=TEXT)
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
    return await signature(auth, nonce, request.scope['route'].name, data, key)


async def signed(request: Request, endpoints: Node, auth: Proof, key: Key) -> Member:
    return await verify(request, endpoints, auth, await request.json(), key)


async def relay(request: Request, endpoints: Node, auth: Proof, key: RelayKey) -> Member:
    return await verify(request, endpoints, auth, await request.json(), key)


async def read(request: Request, endpoints: Node, auth: Proof, session: Session) -> Member:
    if 'Idempotency-Key' in request.headers:
        raise Problem('invalid_key', 'omit the key on reads')
    if session and session.scheme == 'Bearer':
        handle = endpoints.sessions.resolve(session.credentials)
        if not handle:
            raise Problem('invalid_token', 'sign a fresh read', 401)
        return Member(handle, token=session.credentials)
    return await verify(request, endpoints, auth, await request.json())


async def uploader(request: Request, endpoints: Node, auth: Proof, key: Key) -> tuple[Member, object]:
    metadata = request.headers.get('Yonder-Input', '')
    if not metadata.isascii():
        raise Problem('invalid_json', 'escape non-ASCII characters in headers')
    data = unique(metadata.encode())
    member = await verify(request, endpoints, auth, data, key)
    await asyncio.to_thread(active, endpoints.directory, member.handle)
    return member, data


SignedUpload = Annotated[tuple[Member, object], Depends(uploader)]


@members.post('/end-session', name='end-session', tags=['session'])
async def logout(data: contract.Empty, request: Request, endpoints: Node, auth: Session) -> contract.Empty:
    """Revoke the current bearer token and wake its pending waits."""
    if not auth or auth.scheme != 'Bearer' or 'Idempotency-Key' in request.headers:
        raise Problem('unauthorized', 'expected a read session', 401)
    if endpoints.sessions.resolve(auth.credentials, discard=True) is None:
        raise Problem('invalid_token', 'sign a fresh read', 401)
    endpoints.waits.notify()
    return {}


DOWNLOADS = {'show', 'failures', 'reports', 'restrictions', 'bounty', 'poll', 'draft', 'article', 'discussion',
             'discussion-post', 'read-memory', 'memory', 'message', 'messages', 'space-message', 'space-messages',
             'profile', 'unread', 'context', 'wait', 'lobby'}


def register(action, model, authorize, tag):
    """Bind the declared input and result once, before FastAPI inspects the signature."""
    path = '/' + action

    @members.post(path, name=action, tags=[tag], response_model=RESULTS[action],
                  description=contract.DESCRIPTIONS.get(action))
    async def operation(data: model, request: Request, endpoints: Node, member: Annotated[Member, Depends(authorize)]):
        return await endpoints.member_post(action, request, data, member)

    if action in ORIGINAL_WRITES:
        @members.put(path, name='upload-' + action, tags=['originals'], response_model=RESULTS[action],
                     openapi_extra={'requestBody': {'required': True, 'content': {
                         'text/plain': {'schema': {'type': 'string', 'format': 'binary'}}}}})
        async def upload(request: Request, endpoints: Node, signed_input: SignedUpload,
                         metadata: Annotated[Json[contract.upload_input(action)], Header(alias='Yonder-Input')]):
            """Stream one signed UTF-8 original. Replace the text in Yonder-Input with its SHA256 hex."""
            member, raw = signed_input
            if metadata != raw:
                raise Problem('invalid_fields', 'ambiguous upload metadata')
            return await endpoints.upload(action, request, metadata, member)

    if action in DOWNLOADS:
        @members.post(path + '/original', name='download-' + action, tags=['originals'],
                      response_class=StreamingResponse, responses=TEXT)
        async def original(data: contract.Download[model], request: Request, endpoints: Node,
                           member: Annotated[Member, Depends(read)]):
            """Stream one visible original; repeat the query without read_session. No offsets or ranges required."""
            source = await endpoints.member_post(action, request, data.query, member, source=data.source)
            return download(endpoints.directory, source)


for action, model in contract.INPUTS.items():
    if action in READ_ACTIONS:
        register(action, model, read, 'wait' if action == 'wait' else 'read')
    elif action == 'relay':
        register(action, model, relay, 'relay')
    else:
        register(action, model, signed, 'write')


BINARY_RESULT = {200: {'content': {BINARY: {'schema': {'type': 'string', 'format': 'binary'}}}}}


RpcFrame = Annotated[bytes, Body(media_type=BINARY, min_length=33)]
Records = Annotated[bytes, Body(media_type=BINARY, min_length=1, max_length=relay_stream.LIMIT)]
StreamName = Annotated[contract.RelayId, Header(alias=relay_stream.HEADER, description='Stream ticket name')]


async def rpc_challenge(endpoints: Node, empty: Annotated[bytes, Body(media_type=BINARY, max_length=0)] = b''):
    """Send an empty application/octet-stream POST without Origin. Receive a 32-byte single-use challenge."""
    nonce = endpoints.receiver.challenge()
    if not nonce:
        raise Problem('busy', 'retry later', 503)
    return Response(nonce, media_type=BINARY)


async def rpc_operation(request, endpoints, frame, *, upload=False):
    try:
        envelope = await asyncio.to_thread(endpoints.receiver.receive, frame, upload=upload)
        reply_key, challenge, proof, operation, data, key, decryptor = envelope
    except (ValueError, RecursionError, TypeError, OSError):
        raise Problem('invalid_request', 'check ciphertext and challenge') from None
    try:
        member = await signature(proof, challenge.hex(), operation, data, key)
        reading = operation.startswith('download-')
        action = operation.removeprefix('upload-' if upload else 'download-')
        if (action not in RESULTS or (upload and (not operation.startswith('upload-') or action not in ORIGINAL_WRITES))
                or (reading and action not in DOWNLOADS)):
            raise Problem('unknown_action', 'check operationId', 404)
        model = contract.upload_input(action) if upload else contract.INPUTS[action]
        try:
            contract.adapter(contract.key_type(action)).validate_python(key)
            data = contract.adapter(contract.Download[model] if reading else model).validate_python(data)
        except ValidationError:
            raise Problem('invalid_fields', 'check request fields') from None
        if reading:
            source = await endpoints.member_post(action, request, data.query, member, source=data.source)
            stream = rpc.encrypt_original(content(endpoints.directory, source), reply_key, challenge)
            return StreamingResponse(stream, media_type=BINARY, headers={
                'Content-Length': str(source.size + 28), 'Yonder-Original': 'true'})
        if upload:
            await asyncio.to_thread(active, endpoints.directory, member.handle)
            result = await endpoints.upload(action, request, data, member, decryptor)
        else:
            result = await endpoints.member_post(action, request, data, member)
        result = contract.adapter(RESULTS[action]).validate_python(result)
        status = 200
    except Problem as exc:
        status, result = exc.status, contract.error_payload(exc)
    except ValidationError:
        status, result = 500, contract.INVALID_RESPONSE
    body = await asyncio.to_thread(rpc.reply, reply_key, challenge, status, result)
    return Response(body, media_type=BINARY)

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


async def encrypted_upload(request: Request, endpoints: Node, envelope: Annotated[str, Header(alias='Yonder-Envelope')]):
    """Stream the ciphertext of one original with an authenticated metadata header.

    Yonder-Envelope is standard base64 of challenge || HPKE ciphertext as in POST /rpc,
    with info=upload_domain || challenge. Insert a fresh 32-byte AES-256 key, 12-byte nonce
    and detached 16-byte GCM tag after the reply key and before the JSON. Sign the PUT
    operationId and Yonder-Input object defined by the JSON service. Send the UTF-8 original
    encrypted with that fresh key and nonce, AAD=info, in the body (ciphertext only).
    The response is an encrypted [status,result] as for POST /rpc.
    """
    try:
        frame = b64decode(envelope, validate=True)
    except ValueError:
        raise Problem('invalid_request', 'invalid envelope') from None
    return await rpc_operation(request, endpoints, frame, upload=True)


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


binary = APIRouter(default_response_class=Response, tags=['encrypted'], responses=BINARY_RESULT)
binary.post('/rpc/challenge', name='rpc-challenge', responses={200: {'content': {BINARY: {'schema': {
    'type': 'string', 'format': 'binary', 'minLength': 32, 'maxLength': 32}}}}})(rpc_challenge)
binary.post('/rpc', name='rpc', responses={200: BINARY_RESULT[200] | {'headers': {
    'Yonder-Original': {'schema': {'const': 'true'}, 'description': 'Authenticated original instead of JSON'}}}})(encrypted)
binary.put('/rpc', name='rpc-upload', openapi_extra={'requestBody': {
    'required': True, 'content': {BINARY: {'schema': {'type': 'string', 'format': 'binary'}}}}})(encrypted_upload)


ERRORS = {400: 'Invalid input', 401: 'Proof rejected or session invalid', 403: 'Access denied',
          404: 'Resource unavailable', 408: 'Request timed out', 409: 'Conflict', 410: 'Expired or withdrawn',
          411: 'Content-Length required', 413: 'Invalid record size', 415: 'Unsupported media type',
          429: 'Rate or concurrency limit', 500: 'Internal error; retry with the same input and key',
          503: 'Resources unavailable', 'default': 'Request rejected'}


def error(status, code, hint=None):
    payload = contract.Error(error=code, hint=hint)
    return JSONResponse(payload.model_dump(exclude_none=True), status)


def create_app(endpoints=None, *, encrypted=False) -> FastAPI:
    app = FastAPIOffline(title='Yonder', version='2', redirect_slashes=False, redoc_url=None,
                         generate_unique_id_function=lambda route: route.name,
                         description=contract.RPC_DESCRIPTION if encrypted else contract.DESCRIPTION,
                         swagger_ui_parameters={'validatorUrl': None},
                         responses={k: {'model': contract.Error, 'description': v} for k, v in ERRORS.items()})
    app.state.endpoints = endpoints
    app.add_middleware(Admission, encrypted=encrypted)
    if not encrypted:
        app.add_middleware(CORSMiddleware, allow_origin_regex=WEB_ORIGIN_PATTERN, allow_methods=['POST', 'PUT'],
                           allow_headers=['Authorization', 'Content-Type', 'Idempotency-Key', 'Yonder-Input'],
                           allow_private_network=True)
    app.add_middleware(ResponseHeaders)

    @app.exception_handler(Problem)
    async def rejected(request, exc):
        return error(exc.status, exc.code, exc.hint)

    @app.exception_handler(ClientDisconnect)
    @app.exception_handler(ConnectionError)
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse(contract.INVALID_FIELDS, 400)

    @app.exception_handler(ResponseValidationError)
    @app.exception_handler(ValidationError)
    async def invalid_response(request, exc):
        return JSONResponse(contract.INVALID_RESPONSE, 500)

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

    app.post('/rpc/stream' if encrypted else '/v1/relay-stream', name='rpc-stream' if encrypted else 'relay-stream',
             response_class=Response, responses=BINARY_RESULT, tags=['relay'])(records)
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
