"""Telegram method gateway. Never accept a destination from an update."""
import asyncio
from contextlib import suppress
import json
import os
import random
import re
import signal
from pathlib import Path

import httpx
from telegram.error import Conflict, Forbidden, InvalidToken, NetworkError, RetryAfter, TimedOut
from telegram.request import BaseRequest

ORIGIN = "https://telegram-api-proxy.sniper28-06-541.workers.dev"
BOT_ID = 8805054654
HEARTBEAT = Path("/run/finops/poll")
POLL = 45


class Worker(BaseRequest):
    read_timeout = 65

    def __init__(self, origin, secret, transport=None):
        if origin != ORIGIN or not re.fullmatch("[0-9a-f]{64}", secret):
            raise ValueError("Invalid Worker configuration")
        self._secret = secret
        self._transport = transport
        self.client = None

    async def initialize(self):
        if self.client is None:
            self.client = httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=self._transport,
                timeout=httpx.Timeout(20, connect=8, pool=5),
            )

    async def shutdown(self):
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def do_request(self, url, method, request_data=None, **kwargs):
        try:
            return await self._send(url, method, request_data)
        except RetryAfter as exc:
            # Only a definitive rejection can be retried for non-idempotent methods.
            wait = delay_for(exc, 1)
            if url.endswith("/getUpdates") or wait > 20 or (request_data and request_data.contains_files):
                raise
            await asyncio.sleep(wait)
            return await self._send(url, method, request_data)

    async def _send(self, url, method, request_data):
        if not re.fullmatch(re.escape(ORIGIN) + r"/[A-Za-z][A-Za-z0-9]*", url) or method not in ("GET", "POST"):
            raise NetworkError("Unsupported Worker request")
        params = request_data.json_parameters if request_data else {}
        files = request_data.multipart_data if request_data else None
        if method == "GET":
            body = {"params": params}
        elif files:
            body = {"files": files, "data": params}
        elif request_data and url.endswith("/getUpdates"):
            body = {"json": request_data.parameters}
        else:
            body = {"data": params}
        endpoint = url.rsplit("/", 1)[1]
        headers = {"Authorization": "Bearer " + self._secret}
        # Isolate long polls and replies on this route. Keep one shared SDK client.
        isolated = endpoint in {"getUpdates", "sendMessage", "answerCallbackQuery", "editMessageText"}
        if isolated:
            headers["Connection"] = "close"
        try:
            res = await self.client.request(
                method, url, headers=headers,
                timeout=httpx.Timeout(20, read=65 if url.endswith("/getUpdates") else 20,
                                      connect=8, pool=5, write=40), **body)
        except httpx.TimeoutException as exc:
            print("Worker timeout", endpoint if isolated else "method", type(exc).__name__, flush=True)
            raise TimedOut() from None
        except httpx.HTTPError:
            raise NetworkError("Worker connection failed") from None
        code = res.status_code
        if code != 200:
            print("Worker status", code, flush=True)
        if code == 429:
            try:
                delay = int(res.json()["parameters"]["retry_after"])
            except (KeyError, ValueError, TypeError):
                header = res.headers.get("Retry-After", "")
                delay = int(header) if re.fullmatch("[0-9]{1,8}", header) else 300
            raise RetryAfter(max(1, delay))
        if code == 200:
            try:
                result = res.json()
                if isinstance(result, dict) and result.get("ok") is True and "result" in result:
                    return code, res.content
            except ValueError:
                pass
            raise NetworkError("Invalid Worker response")
        # Pass only fixed edit statuses that let the bot safely choose whether to send a new screen.
        description = f"Gateway HTTP {code}"
        if code == 400 and endpoint == "editMessageText":
            try:
                reason = res.json().get("description")
            except (ValueError, AttributeError):
                reason = None
            if reason == "Bad Request: message to edit not found":
                description = "message to edit not found"
            elif reason == "Bad Request: message can't be edited":
                description = "message can't be edited"
            elif isinstance(reason, str) and reason.startswith("Bad Request: message is not modified"):
                description = "message is not modified"
        return code, json.dumps({"ok": False, "description": description}).encode()


def delay_for(exc, failures):
    if isinstance(exc, RetryAfter):
        seconds = exc.retry_after
        return float(seconds.total_seconds() if hasattr(seconds, "total_seconds") else seconds) + random.random()
    if isinstance(exc, (InvalidToken, Forbidden, Conflict)):
        return 300 + random.uniform(0, 30)
    return min(180, 2 ** min(failures, 8)) * random.uniform(0.8, 1.2)


async def poll(app, stop, ready=None):
    offset = None
    initialized = False
    failures = 0
    while not stop.is_set():
        try:
            if not initialized:
                await app.initialize()
                if app.bot.id != BOT_ID or app.bot.username != "sniper541_finops_bot":
                    raise InvalidToken("Unexpected bot identity")
                if (await app.bot.get_webhook_info()).url:
                    raise Conflict("Webhook active")
                initialized = True
                if ready is not None:
                    ready.set()
                print("Worker identity verified, polling started", flush=True)
            updates = await app.bot.get_updates(
                offset=offset, timeout=POLL, read_timeout=65, limit=20,
                allowed_updates=["message", "callback_query"])
            if failures or not HEARTBEAT.exists():
                print("Polling successful", flush=True)
            failures = 0
            HEARTBEAT.touch()
            for update in updates:
                if stop.is_set():
                    break
                if offset is not None and update.update_id < offset:
                    continue
                await app.process_update(update)
                print("Update dispatched" if not update.callback_query else "Callback dispatched", flush=True)
                offset = update.update_id + 1
                HEARTBEAT.touch()
        except Exception as exc:
            failures += 1
            HEARTBEAT.unlink(missing_ok=True)
            delay = delay_for(exc, failures)
            print("Polling paused", type(exc).__name__, int(delay), flush=True)
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except asyncio.TimeoutError:
                pass


async def serve(build, background=None):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    worker = Worker(os.environ["TELEGRAM_API_URL"], os.environ["TELEGRAM_PROXY_SECRET"])
    app = build(worker)
    HEARTBEAT.unlink(missing_ok=True)
    ready = asyncio.Event()
    task = asyncio.create_task(background(app.bot, ready)) if background else None
    try:
        await poll(app, stop, ready)
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        HEARTBEAT.unlink(missing_ok=True)
        await app.shutdown()
        await worker.shutdown()
