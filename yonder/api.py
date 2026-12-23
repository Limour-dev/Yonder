"""FastAPI routes. Export either public contract without opening a guild or loading keys."""

import argparse
import asyncio
import json
import sys
from typing import Annotated

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request, Response, Security
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from fastapi_offline import FastAPIOffline
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException

from . import contract, relay_stream, rpc
from .common import READ_ACTIONS
from .domains import BY_ACTION
from .endpoints import Endpoints, Member
from .responses import response_model
from .httpd import BINARY, WEB_ORIGIN_PATTERN
from .limits import RATE_LIMITED
from .store import Problem


class ResponseHeaders:
    # Pure ASGI: do not start another receiver competing with a parked wait.
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        async def start(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'no-store'
                headers['X-Content-Type-Options'] = 'nosniff'
                headers['Referrer-Policy'] = 'same-origin'
                csp = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
                if scope['path'] == '/docs':
                    # FastAPI's Swagger bootstrap is inline. All assets are local.
                    csp += "; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
                headers['Content-Security-Policy'] = csp
                if message['status'] != 200 or scope.get('state', {}).get('close_connection'):
                    headers['Connection'] = 'close'
            await send(message)

        await self.app(scope, receive, start)


def check_target(request: Request):
    # Neither percent-encoded aliases nor unsigned query parameters are operations.
    path = request.scope['route'].path.encode()
    if request.scope.get('raw_path', path) != path or request.scope['query_string']:
        raise HTTPException(404)


async def node(request: Request) -> Endpoints:
    return request.app.state.endpoints


class FrameRequest(Request):
    """Let FastAPI validate a bounded frame without reading the ASGI stream again."""

    def __init__(self, request, raw, *, address=None, data=None):
        super().__init__(request.scope, request.receive)
        self.address = address
        self.raw, self.data = raw, data

    async def body(self):
        return self.raw

    async def json(self):
        return self.data


class JsonRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request: Request):
            # FastAPI reads the body before dependencies. Enforce admission first.
            endpoints = request.app.state.endpoints
            check_target(request)
            address, trusted = endpoints.source(request)
            raw, data = await endpoints.json_input(self.name, request, address, trusted)
            return await handle(FrameRequest(request, raw, address=address, data=data))

        return checked


Node = Annotated[Endpoints, Depends(node)]


async def guest(request: FrameRequest, endpoints: Node) -> Endpoints:
    if not endpoints.guest_limits.allow(request.address):
        raise Problem(RATE_LIMITED['error'], RATE_LIMITED['hint'], 429)
    return endpoints


Guest = Annotated[Endpoints, Depends(guest)]
public = APIRouter(prefix='/v1', tags=['public'], route_class=JsonRoute)


@public.post('/protocol')
async def protocol(data: contract.Empty, endpoints: Guest) -> contract.Protocol:
    """Discover wire limits, signing parameters and continuation conventions. No credentials required."""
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


@public.post('/guest-article', name='guest-article', response_model_exclude_unset=True)
async def article(data: contract.ArticleQuery, endpoints: Guest) -> contract.GuestArticle:
    """Append body chunks until next_offset is absent. Each read rechecks guest access."""
    return await endpoints.guest_read('guest-article', data)


proof = APIKeyHeader(name='Authorization', scheme_name='MemberProof', auto_error=False,
                     description='Single-use signed member request')
bearer = HTTPBearer(scheme_name='ReadSession', auto_error=False, description='Short-lived read session only')


async def member_proof(value: Annotated[str | None, Security(proof)]) -> str | None:
    if value and value.startswith(contract.PROOF_SCHEME + ' '):
        return value
    return None


async def session_header(token: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]) -> str | None:
    if token is not None and token.scheme == 'Bearer':
        return 'Bearer ' + token.credentials
    return None


Proof = Annotated[str | None, Depends(member_proof)]
Session = Annotated[str | None, Depends(session_header)]


Key = Annotated[contract.WriteKey, Header(alias='Idempotency-Key',
                                          description='Reuse only for retries with identical input')]
RelayKey = Annotated[contract.RelayKey, Header(alias='Idempotency-Key',
                                               description='Volatile control, not a durable receipt')]


async def required_proof(auth: Proof) -> str:
    if not auth:
        raise Problem('unauthorized', 'expected signed member request', 401)
    return auth


SignedProof = Annotated[str, Depends(required_proof)]


async def signed(request: Request, endpoints: Node, key: Key, auth: SignedProof) -> Member:
    return await endpoints.authenticate(request.scope['route'].name, request, auth, key)


async def relay(request: Request, endpoints: Node, key: RelayKey, auth: SignedProof) -> Member:
    return await endpoints.authenticate('relay', request, auth, key)


async def read(request: Request, endpoints: Node, auth: Proof, session: Session) -> Member:
    return await endpoints.authenticate(request.scope['route'].name, request, auth or session)


async def logout(data: contract.Empty, request: Request, endpoints: Node, auth: Session) -> contract.Empty:
    """Revoke the current bearer token and wake its pending waits."""
    if not auth or len(request.headers.getlist('Authorization')) != 1 or 'Idempotency-Key' in request.headers:
        raise Problem('unauthorized', 'expected a read session', 401)
    if endpoints.sessions.resolve(auth[7:], discard=True) is None:
        raise Problem('invalid_token', 'sign a fresh read', 401)
    endpoints.waits.notify()
    return {}


def member_endpoint(action, authorize):
    """Bind both annotations before FastAPI inspects this operation's signature."""
    request_type = contract.request_model(action)
    result_type = response_model(action)

    async def invoke(data: request_type, request: Request, endpoints: Node,
                     member: Annotated[Member, Depends(authorize)]) -> result_type:
        try:
            status, result = await endpoints.member_post(action, request, data, member)
        except ConnectionError:
            return Response(status_code=400)  # disconnected long poll
        if status != 200:
            return JSONResponse(result, status)
        return result

    return invoke


class BinaryResponse(Response):
    media_type = BINARY


class BinaryRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request: Request):
            check_target(request)
            try:
                raw = await request.app.state.endpoints.binary_input(self.name, request)
            except Problem as exc:
                return BinaryResponse(status_code=exc.status)
            except ValueError:
                return BinaryResponse(status_code=400)
            return await handle(FrameRequest(request, raw))

        return checked


EmptyFrame = Annotated[bytes, Body(media_type=BINARY, max_length=0)]
RpcFrame = Annotated[bytes, Body(media_type=BINARY, min_length=33, max_length=rpc.MAX_FRAME)]
Records = Annotated[bytes, Body(media_type=BINARY, min_length=1, max_length=relay_stream.LIMIT)]
StreamName = Annotated[contract.RelayId, Header(alias=relay_stream.HEADER, description='Stream ticket name')]


async def rpc_challenge(endpoints: Node, empty: EmptyFrame = b'') -> BinaryResponse:
    """Send an empty application/octet-stream POST without Origin. Receive a 32-byte single-use challenge."""
    nonce = await asyncio.to_thread(endpoints.receiver.challenge)
    return BinaryResponse(nonce, 200 if nonce else 503, headers={'Connection': 'close'})


async def encrypted_frame(request: Request, endpoints: Node, frame: RpcFrame) -> BinaryResponse:
    """Exchange one encrypted member request without Origin.

    Prefix the challenge to HPKE (ML-KEM-768, HKDF-SHA256, AES-256-GCM;
    info=request_domain || challenge) over a fresh 32-byte reply key followed by UTF-8 JSON
    `[proof,operationId,input,key]`. Use the JSON service's operation IDs, schemas and `protocol` defaults.
    Response: 12-byte nonce followed by AES-256-GCM ciphertext and tag over `[status,result]`,
    AAD=response_domain || challenge. Domain strings are UTF-8.
    """
    status, body = await endpoints.encrypted_post(frame, request)
    return BinaryResponse(body, status, headers={'Connection': 'close'})


async def relay_stream_frame(endpoints: Node, name: StreamName, records: Records) -> BinaryResponse:
    """Exchange TLS 1.3 records on a scoped relay stream.

    Use the private key for the signed stream_key to unwrap the external PSK
    (HPKE info=relay_domain || name), identity `relay`. After the handshake send one
    newline-terminated JSON operation per exchange. Reopen after a lost reply or 409/410.
    """
    status, body = await endpoints.streams.stream_post(name, records)
    return BinaryResponse(body, status)


def binary_router(encrypted):
    router = APIRouter(route_class=BinaryRoute, default_response_class=BinaryResponse,
                       responses={'default': {'description': 'Rejected frame (empty body)'}})
    stream = '/rpc/stream' if encrypted else '/v1/relay-stream'
    router.post(stream, name='rpc-stream' if encrypted else 'relay-stream', tags=['relay'],
                response_description='TLS records for this exchange',
                responses={409: {'description': 'Stream busy; reopen'},
                           410: {'description': 'Stream expired or unknown; reopen'}})(relay_stream_frame)
    if encrypted:
        nonce = {'type': 'string', 'format': 'binary', 'minLength': 32, 'maxLength': 32}
        router.post('/rpc/challenge', name='rpc-challenge', tags=['encrypted'],
                    response_description='Single-use challenge in raw bytes',
                    responses={200: {'content': {BINARY: {'schema': nonce}}}})(rpc_challenge)
        router.post('/rpc', name='rpc', tags=['encrypted'],
                    response_description='Encrypted [status, result]; check the inner status')(encrypted_frame)
    return router


# FastAPI includes these descriptions and the same error schema on each operation.
JSON_ERRORS = {
    400: 'Invalid framing, JSON, headers or input fields',
    403: 'Origin or access denied',
    404: 'Operation or requested resource unavailable',
    413: 'Request exceeds the JSON frame limit',
    429: 'Rate or concurrency limit reached; retry later',
    500: 'Unexpected result; do not assume the operation failed to commit',
    503: 'Temporarily unavailable',
    'default': 'Other error; inspect error, not hint',
}
MEMBER_ERRORS = JSON_ERRORS | {
    401: 'Proof rejected or session invalid; sign again with a fresh challenge',
    409: 'Conflict; inspect error before retrying',
    410: 'Resource expired or withdrawn',
}


def error_responses(descriptions):
    return {status: {'model': contract.Error, 'description': text} for status, text in descriptions.items()}


def member_router():
    router = APIRouter(prefix='/v1', route_class=JsonRoute)
    router.post('/end-session', name='end-session', tags=['session'])(logout)
    for action in sorted(BY_ACTION):
        if action in READ_ACTIONS:
            authorize, tag = read, 'read'
        elif action == 'relay':
            authorize, tag = relay, 'relay'
        else:
            authorize, tag = signed, 'write'
        router.add_api_route('/' + action, member_endpoint(action, authorize), methods=['POST'], name=action,
                             tags=[tag], summary=action.replace('-', ' ').capitalize(),
                             description=contract.DESCRIPTIONS.get(action))
    return router


def create_app(endpoints=None, *, encrypted=False) -> FastAPI:
    app = FastAPIOffline(title='Yonder', version='1', redirect_slashes=False, redoc_url=None,
                         generate_unique_id_function=lambda route: route.name,
                         description=contract.RPC_DESCRIPTION if encrypted else contract.DESCRIPTION,
                         swagger_ui_parameters={'validatorUrl': None})
    if not encrypted:
        app.add_middleware(CORSMiddleware, allow_origin_regex=WEB_ORIGIN_PATTERN, allow_methods=['POST'],
                           allow_headers=['Authorization', 'Content-Type', 'Idempotency-Key'],
                           allow_private_network=True)
    app.add_middleware(ResponseHeaders)

    @app.exception_handler(Problem)
    async def rejected(request, exc):
        return JSONResponse({'error': exc.code, 'hint': exc.hint}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if isinstance(request.scope['route'], BinaryRoute):
            return BinaryResponse(status_code=400)
        # Do not distinguish an invalid article ID from an unavailable article.
        if (request.scope['route'].endpoint is article and isinstance(exc.body, dict) and 'article_id' in exc.body
                and all(error['loc'] == ('body', 'article_id') for error in exc.errors())):
            return JSONResponse({'error': 'not_found', 'hint': 'article unavailable'}, 404)
        return JSONResponse(contract.INVALID_FIELDS, 400)

    @app.exception_handler(ResponseValidationError)
    async def invalid_response(request, exc):
        # Validation errors can include private originals. Never log the input.
        return JSONResponse(contract.INVALID_RESPONSE, 500)

    @app.exception_handler(HTTPException)
    async def unmatched(request, exc):
        if request.method != 'POST':
            return PlainTextResponse('Method not allowed', 405, {'Allow': 'POST'})
        if encrypted or isinstance(request.scope.get('route'), BinaryRoute):
            return BinaryResponse(status_code=400)
        if request.scope['path'].startswith('/v1/') and request.headers.get('authorization', '').startswith('Bearer '):
            return JSONResponse({'error': 'unauthorized', 'hint': 'expected signed member request'}, 401)
        return JSONResponse({'error': 'not_found', 'hint': 'see /openapi.json'}, 404)

    app.state.endpoints = endpoints
    app.include_router(binary_router(encrypted))
    if not encrypted:
        app.include_router(public, responses=error_responses(JSON_ERRORS))
        app.include_router(member_router(), responses=error_responses(MEMBER_ERRORS))
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rpc', action='store_true', help='export the encrypted-only service instead')
    json.dump(create_app(encrypted=parser.parse_args().rpc).openapi(), sys.stdout, sort_keys=True)
