"""FastAPI routes. Export either public contract without opening a guild or loading keys."""

import argparse
import json
import sys

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi_offline import FastAPIOffline
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException

from . import contract
from .endpoints import Endpoints
from .httpd import BINARY, WEB_ORIGIN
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


async def public(request: Request, endpoints: Endpoints = Depends(node)):
    action = request.scope['route'].name
    address, trusted = endpoints.source(request)
    data = await endpoints.json_input(action, request, address, trusted)
    if action == 'challenge':
        if data != {}:
            raise Problem('invalid_fields', 'send an empty object')
        nonce = endpoints.challenges.challenge()
        if nonce is None:
            raise Problem('busy', 'retry later', 503)
        return {'challenge': nonce.hex()}
    if not endpoints.guest_limits.allow(address):
        return JSONResponse(RATE_LIMITED, 429)
    return await endpoints.guest_read(action, data)


async def invoke(request: Request, endpoints: Endpoints = Depends(node)) -> Response:
    route = request.scope['route']
    try:
        status, media, body = await endpoints.post(route.name, request)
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
        app.add_middleware(CORSMiddleware, allow_origins=[WEB_ORIGIN], allow_methods=['POST'],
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
    for action, path in contract.routes(encrypted):
        model = contract.PUBLIC.get(action)
        app.add_api_route(path, public if model else invoke, methods=['POST'], name=action, operation_id=action,
                          response_class=JSONResponse if model else Response, response_model=model,
                          response_model_exclude_unset=True, openapi_extra=contract.operation(action))

    # Signed inputs must survive unchanged (including missing fields); using a
    # coercing body model before verification would also lose duplicate keys.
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
