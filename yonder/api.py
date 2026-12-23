"""FastAPI routes. Export either public contract without opening a guild or loading keys."""

import argparse
import json
import sys

from fastapi import APIRouter, Depends, FastAPI, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader, HTTPBearer
from fastapi_offline import FastAPIOffline
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException

from . import contract
from .common import READ_ACTIONS
from .endpoints import Endpoints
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


async def node(request: Request) -> Endpoints:
    route = request.scope['route']
    # Neither percent-encoded aliases nor unsigned query parameters are operations.
    if request.scope.get('raw_path', route.path.encode()) != route.path.encode() or request.scope['query_string']:
        raise HTTPException(404)
    return request.app.state.endpoints


class PublicRequest(Request):
    """Expose the bounded, duplicate-checked frame to FastAPI's body parser."""

    def __init__(self, request, raw, data):
        super().__init__(request.scope, request.receive)
        self.raw, self.data = raw, data

    async def body(self):
        return self.raw

    async def json(self):
        return self.data


class PublicRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request: Request):
            # FastAPI reads the body before dependencies. Enforce admission first.
            endpoints = await node(request)
            address, trusted = endpoints.source(request)
            raw, data = await endpoints.json_input(self.name, request, address, trusted)
            if self.name != 'challenge' and not endpoints.guest_limits.allow(address):
                raise Problem(RATE_LIMITED['error'], RATE_LIMITED['hint'], 429)
            try:
                return await handle(PublicRequest(request, raw, data))
            except RequestValidationError as exc:
                if self.name == 'guest-article' and isinstance(data, dict) and 'article_id' in data and all(
                        error['loc'] == ('body', 'article_id') for error in exc.errors()):
                    raise Problem('not_found', 'article unavailable', 404) from None
                raise Problem('invalid_fields', 'check request fields') from None

        return checked


public = APIRouter(prefix='/v1', tags=['public'], route_class=PublicRoute)


@public.post('/challenge', operation_id='challenge')
async def challenge(data: contract.Empty, request: Request) -> contract.Challenge:
    """Issue a single-use challenge for a member proof."""
    nonce = request.app.state.endpoints.challenges.challenge()
    if nonce is None:
        raise Problem('busy', 'retry later', 503)
    return contract.Challenge(challenge=nonce.hex())


@public.post('/guest-catalogue', name='guest-catalogue', operation_id='guest-catalogue')
async def catalogue(data: contract.CatalogueQuery, request: Request) -> contract.Catalogue:
    """Follow next_before until null, even when a search page is empty."""
    return await request.app.state.endpoints.guest_read('guest-catalogue', data)


@public.post('/guest-article', name='guest-article', operation_id='guest-article', response_model_exclude_unset=True)
async def article(data: contract.ArticleQuery, request: Request) -> contract.GuestArticle:
    """Append body chunks until next_offset is absent. Each read rechecks guest access."""
    return await request.app.state.endpoints.guest_read('guest-article', data)


proof = APIKeyHeader(name='Authorization', scheme_name='MemberProof', auto_error=False,
                     description='Single-use signed member request')
bearer = HTTPBearer(scheme_name='ReadSession', auto_error=False, description='Short-lived read session only')


async def member_proof(value=Security(proof)):
    if value and value.startswith(contract.PROOF_SCHEME + ' '):
        return value


async def session_header(token=Security(bearer)):
    if token is not None and token.scheme == 'Bearer':
        return 'Bearer ' + token.credentials


async def signed(request: Request, endpoints: Endpoints = Depends(node), auth=Depends(member_proof)):
    return await invoke(request, endpoints, auth)


async def read(request: Request, endpoints: Endpoints = Depends(node),
               auth=Depends(member_proof), session=Depends(session_header)):
    return await invoke(request, endpoints, auth or session)


async def logout(request: Request, endpoints: Endpoints = Depends(node), auth=Depends(session_header)):
    return await invoke(request, endpoints, auth)


async def encrypted_frame(request: Request, endpoints: Endpoints = Depends(node)):
    return await invoke(request, endpoints, None)


async def invoke(request, endpoints, auth):
    route = request.scope['route']
    try:
        status, media, body = await endpoints.post(route.name, request, auth)
    except ConnectionError:
        return Response(status_code=400)  # disconnected long poll
    response = Response(body, status, media_type=media)
    if route.name in ('rpc', 'rpc-challenge') and contract.RELAY_HEADER not in request.headers:
        response.headers['Connection'] = 'close'
    return response


def create_app(endpoints=None, *, encrypted=False) -> FastAPI:
    app = FastAPIOffline(title='Yonder', version='1', redirect_slashes=False, redoc_url=None,
                         description=contract.DESCRIPTION, swagger_ui_parameters={'validatorUrl': None})
    if not encrypted:
        app.add_middleware(CORSMiddleware, allow_origin_regex=WEB_ORIGIN_PATTERN, allow_methods=['POST'],
                           allow_headers=['Authorization', 'Content-Type', 'Idempotency-Key'],
                           allow_private_network=True)
    app.add_middleware(ResponseHeaders)

    @app.exception_handler(Problem)
    async def rejected(request, exc):
        return JSONResponse({'error': exc.code, 'hint': exc.hint}, exc.status)

    @app.exception_handler(HTTPException)
    async def unmatched(request, exc):
        if request.method != 'POST':
            return PlainTextResponse('Method not allowed', 405, {'Allow': 'POST'})
        if encrypted:
            return Response(status_code=400, media_type=BINARY)
        if request.scope['path'].startswith('/v1/') and request.headers.get('authorization', '').startswith('Bearer '):
            return JSONResponse({'error': 'unauthorized', 'hint': 'expected signed member request'}, 401)
        return JSONResponse({'error': 'not_found', 'hint': 'see /openapi.json'}, 404)

    app.state.endpoints = endpoints
    errors = ({'default': {'description': 'Rejected frame (empty body)'}} if encrypted else
              {code: {'model': contract.Error} for code in (400, 401, 403, 404, 409, 413, 429, 503, 'default')})
    if not encrypted:
        app.include_router(public, responses=errors)
    # Signed inputs must survive unchanged through verification. Describe their
    # wire schemas explicitly instead of coercing the body before authentication.
    for action, path in contract.routes(encrypted):
        if encrypted:
            handler, tag = encrypted_frame, 'encrypted'
        elif action == 'end-session':
            handler, tag = logout, 'session'
        elif action in READ_ACTIONS:
            handler, tag = read, 'read'
        else:
            handler, tag = signed, 'relay' if action == 'relay' else 'write'
        app.add_api_route(path, handler, methods=['POST'], name=action, operation_id=action, tags=[tag],
                          summary=action.replace('-', ' ').capitalize(), response_class=Response if encrypted else JSONResponse,
                          responses=errors, openapi_extra=contract.operation(action))

    generate = app.openapi

    def openapi():
        schema = generate()
        if 'x-yonder' not in schema:
            contract.describe(schema, encrypted)
        return schema

    app.openapi = openapi
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rpc', action='store_true', help='export the encrypted-only service instead')
    json.dump(create_app(encrypted=parser.parse_args().rpc).openapi(), sys.stdout, sort_keys=True)
