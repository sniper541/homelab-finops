"""Bound HTTP request bodies before authentication, parsing or database access."""
import asyncio

from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 1024 * 1024
BODY_READ_TIMEOUT = 10


class RequestBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared_size = int(value)
                except ValueError:
                    response = JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
                    return await response(scope, receive, send)
                if declared_size > MAX_BODY_BYTES:
                    response = JSONResponse({"detail": "Request body too large"}, status_code=413)
                    return await response(scope, receive, send)

        body = bytearray()
        try:
            async with asyncio.timeout(BODY_READ_TIMEOUT):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > MAX_BODY_BYTES:
                        response = JSONResponse({"detail": "Request body too large"}, status_code=413)
                        return await response(scope, receive, send)
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            response = JSONResponse({"detail": "Request body read timed out"}, status_code=408)
            return await response(scope, receive, send)

        buffered = {"type": "http.request", "body": bytes(body), "more_body": False}
        del body, message, chunk

        async def replay():
            nonlocal buffered
            if buffered is not None:
                request, buffered = buffered, None
                return request
            return await receive()

        await self.app(scope, replay, send)
