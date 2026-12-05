"""Phase 6: the web app (ARCHITECTURE sections 5.6, 8 and 11).

    python -m app.main                # http://127.0.0.1:8000   (make serve)
    ALLOW_NO_LLM=true make serve      # answer from the stored facts only, no Groq key needed

    POST /api/chat    {"message": "..."} -> ChatResponse   (rate limited; stateless, no cookies)
    GET  /api/meta    the copy, the link allowlist and the personal-data patterns the page needs
    GET  /api/health  ok, degraded or unhealthy, with what each part is doing
    GET  /            the chat page (``public/``), mounted last so the API routes win

Privacy: nothing a user types is logged (the pipeline logs the kind of reply and timings), client
addresses are neither logged nor kept beyond the rate-limit window, and uvicorn's access log, which
prints addresses, is switched off. Every response says not to be cached or framed, and the page may
load nothing from outside this origin (the Content-Security-Policy below).

This module does not use ``from __future__ import annotations``: FastAPI reads the handlers'
annotations, and the chat handler's body type is built from the settings when the app is created.
"""

import argparse
import ipaddress
import secrets
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.ratelimit import SlidingWindowLimiter
from app.runtime import Runtime, build_runtime
from app.schemas import (
    ChatResponse,
    CorpusEntry,
    HealthResponse,
    MetaResponse,
    PiiPatternOut,
    PiiReply,
    UiTexts,
    chat_request_model,
)
from common.errors import StartupError
from common.logging import log_event, request_id
from common.models import SourceRef
from config.settings import PROJECT_ROOT, Settings, get_settings
from ingest.sources import SOURCES
from rag.guardrails import PII_PATTERNS

# The chat page. "public" is where Vercel looks for static files, so the page is served by its
# CDN there; everywhere else this app serves it itself.
STATIC_DIR = PROJECT_ROOT / "public"
CHAT_PATH = "/api/chat"
# A chat request is JSON holding a message of at most MAX_QUERY_CHARS characters. JSON writes a
# character in at most 12 bytes (two \uXXXX escapes for one outside the basic plane), so 16 bytes a
# character and a kilobyte for the rest is more than any acceptable request needs; anything larger
# is not a question and is not read.
BODY_BYTES_PER_CHAR = 16
BODY_EXTRA_BYTES = 1024

# The page loads only its own files: no inline script or style, no outside fonts, no analytics.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",  # data: for the small icons in the style sheet
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
# FastAPI can record every request, validation failure (with the values that failed) and exception
# message through OpenTelemetry. Nothing here is exported, but the rule is that nothing a user types
# is recorded anywhere, so it is switched off for good. (With opentelemetry-api 1.46 it also fails
# on every request: it mistakes a deferred logger provider for a configured one.)
TELEMETRY_OFF = {"tracing": False, "metrics": False, "logs": False, "operation_spans": False}
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityHeaders:
    """Adds the headers above to every response, and ``Cache-Control: no-store`` to the API's."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if is_api:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def body_limit(max_chars: int) -> int:
    """The most bytes a chat request may have, for messages of up to ``max_chars`` characters."""
    return BODY_BYTES_PER_CHAR * max_chars + BODY_EXTRA_BYTES


class ChatGuard:
    """For every POST to ``/api/chat``, before the framework reads the body: give the request its
    id (every log line made for it carries it), apply the rate limit, and read the body, at most
    ``max_body`` bytes of it. Doing this ahead of the framework means a malformed request counts
    against the limit too, and that an oversized one is refused without being held in memory (a
    declared length is only an early refusal: what arrives is counted, so a chunked upload gets
    no further). A request that is turned away never reaches the app."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: SlidingWindowLimiter,
        reject: Callable[[int], Response],
        reject_large: Callable[[], Response],
        max_body: int,
        client_header: str | None = None,
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.reject = reject  # retry_after_s -> the 429 reply
        self.reject_large = reject_large  # -> the 413 reply
        self.max_body = max_body
        self.client_header = client_header

    def _client(self, scope: Scope) -> str:
        """Who the rate limit counts a request against. The connection's address, unless the host
        names a header that its own proxy sets (``CLIENT_IP_HEADER``, for Vercel
        ``x-vercel-forwarded-for``) and it holds an address. A header that is not configured is
        never believed, and a value that is not an address is ignored, so neither can be used to
        get a fresh allowance."""
        if self.client_header:
            value = Headers(scope=scope).get(self.client_header, "").split(",")[0].strip()
            try:
                return str(ipaddress.ip_address(value))
            except ValueError:
                pass
        return scope["client"][0] if scope.get("client") else "unknown"

    async def _body(self, scope: Scope, receive: Receive) -> bytes | None:
        """The whole request body, or None when it is larger than ``max_body``."""
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > self.max_body:
            return None
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()  # a disconnect has no body and no more_body: it ends the loop
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.max_body:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        return b"".join(chunks)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != CHAT_PATH:
            await self.app(scope, receive, send)
            return
        request_id.set(secrets.token_hex(6))
        decision = self.limiter.check(self._client(scope))
        if not decision.allowed:
            log_event("api.rejected", reason="rate_limited", retry_after_s=decision.retry_after_s)
            await self.reject(decision.retry_after_s)(scope, receive, send)
            return
        body = await self._body(scope, receive)
        if body is None:
            log_event("api.rejected", reason="too_large")
            await self.reject_large()(scope, receive, send)
            return
        delivered = False

        async def replay() -> Message:
            """The body that was read, as one message; afterwards the real ``receive`` again (the
            app may still ask whether the client has gone)."""
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


def payload(reply: ChatResponse) -> dict[str, Any]:
    """The JSON for a reply: every field, and ``debug`` only when there is something to show."""
    data = reply.model_dump(mode="json")
    if data.get("debug") is None:
        data.pop("debug", None)
    return data


def respond(reply: ChatResponse, status: int = 200, **headers: str) -> JSONResponse:
    return JSONResponse(payload(reply), status_code=status, headers=headers or None)


def cited_pages(runtime: Runtime) -> list[CorpusEntry]:
    """Every URL a reply may cite: the five pages, and a factsheet link a page itself carries
    (none does today; the link configuration can ask for one). The page shows no other link."""
    entries = []
    for source_id in SOURCES:
        info = runtime.corpus[source_id]
        entries.append(
            CorpusEntry(
                source_id=info.source_id,
                title=info.title,
                url=info.url,
                last_updated=info.scraped_at,
            )
        )
        if info.factsheet_url:
            entries.append(
                CorpusEntry(
                    source_id=info.source_id,
                    title=f"{info.title} factsheet",
                    url=info.factsheet_url,
                    last_updated=info.scraped_at,
                )
            )
    return entries


def build_meta(runtime: Runtime) -> MetaResponse:
    """What the page needs to render itself and to check what it is about to send or show."""
    messages = runtime.composer.messages
    pii_page = runtime.composer.links.source_for("pii", runtime.corpus)
    return MetaResponse(
        welcome=messages.welcome,
        examples=list(messages.examples),
        disclaimer=messages.disclaimer,
        last_updated_label=messages.last_updated,
        corpus=cited_pages(runtime),
        pii_patterns=[PiiPatternOut(**pattern.as_dict()) for pattern in PII_PATTERNS],
        pii_block=PiiReply(
            message=messages.pii_blocked,
            kinds=dict(messages.kinds),
            source=SourceRef(title=pii_page.title, url=pii_page.url),
            last_updated=pii_page.scraped_at,
        ),
        texts=UiTexts(
            error=messages.error,
            network_error=messages.network_error,
            maintenance=messages.maintenance,
            stale_note=messages.stale_note,
        ),
        max_query_chars=runtime.settings.max_query_chars,
    )


def create_app(
    runtime: Runtime | None = None,
    *,
    settings: Settings | None = None,
    static_dir: Path | None = None,
    limiter: SlidingWindowLimiter | None = None,
) -> FastAPI:
    """The app. Without a ``runtime`` it builds one at start-up (and refuses to start when it
    must); tests and ``main`` pass one in (tests also pass a limiter with a clock they control)."""
    settings = settings or (runtime.settings if runtime else get_settings())
    limiter = limiter or SlidingWindowLimiter(settings.rate_limit_per_min)
    ChatBody = chat_request_model(settings.max_query_chars)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.runtime is None:
            app.state.runtime = build_runtime(settings)  # raises StartupError: the app will not run
        yield

    app = FastAPI(
        title="HDFC Mutual Fund FAQ assistant",
        lifespan=lifespan,
        openapi_url=None,  # no schema, so no /docs or /redoc either: they load scripts from a CDN
        telemetry=TELEMETRY_OFF,
    )
    app.state.runtime = runtime
    app.state.limiter = limiter

    def too_many_requests(retry_after_s: int) -> JSONResponse:
        current = app.state.runtime
        reply = current.composer.failure("rate_limited") if current else _bare_error()
        return respond(reply, 429, **{"Retry-After": str(retry_after_s)})

    def too_large() -> JSONResponse:
        current = app.state.runtime
        reply = (
            current.composer.failure("invalid", max_chars=settings.max_query_chars)
            if current
            else _bare_error()
        )
        return respond(reply, 413)

    # the last one added is the outermost, so the security headers also cover a 429 and a 413
    app.add_middleware(
        ChatGuard,
        limiter=limiter,
        reject=too_many_requests,
        reject_large=too_large,
        max_body=body_limit(settings.max_query_chars),
        client_header=settings.client_ip_header,
    )
    app.add_middleware(SecurityHeaders)

    def runtime_of(request: Request) -> Runtime:
        current = request.app.state.runtime
        if current is None:  # the app was used without its start-up having run
            raise RuntimeError("the app has not started")
        return current

    # --- one reply for every way a request can fail --------------------------------------

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        # exc.errors() holds what was sent: neither logged nor returned
        log_event("api.rejected", reason="invalid")
        reply = runtime_of(request).composer.failure("invalid", max_chars=settings.max_query_chars)
        return respond(reply, 422)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log_event("api.error", error=type(exc).__name__)  # the class only, never the message
        current = request.app.state.runtime
        reply = current.composer.error() if current else _bare_error()
        return respond(reply, 500)

    # --- the API -------------------------------------------------------------------------

    @app.post(CHAT_PATH)
    def chat(body: ChatBody, request: Request) -> JSONResponse:  # type: ignore[valid-type]
        current = runtime_of(request)
        if current.pipeline is None:
            log_event("api.rejected", reason="maintenance")
            return respond(current.composer.failure("maintenance"), 503)
        try:
            reply = current.pipeline.answer(body.message)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - the pipeline does not raise; this is a net
            log_event("api.error", error=type(exc).__name__)
            return respond(current.composer.error(), 500)
        return respond(reply, 500 if reply.type == "error" else 200)

    @app.get("/api/meta", response_model=MetaResponse)
    def meta(request: Request) -> MetaResponse:
        return build_meta(runtime_of(request))

    @app.get("/api/health", response_model=HealthResponse)
    def health(request: Request, response: Response) -> dict[str, Any]:
        report = runtime_of(request).health()
        if report["status"] == "unhealthy":
            response.status_code = 503  # a monitor that reads only the status code still notices
        return report

    # The page. Mounted last: a route registered above always wins over a file of the same name.
    page = static_dir or STATIC_DIR
    if page.is_dir():
        app.mount("/", StaticFiles(directory=page, html=True), name="static")
    else:  # a host that serves the page itself (Vercel's CDN) may not ship the folder to the app
        log_event("app.no_static", folder=str(page))
    return app


def _bare_error() -> ChatResponse:
    """The generic error when not even the composer exists (the app never finished starting)."""
    from rag.compose import load_messages

    return ChatResponse(type="error", message=load_messages().error, source=None, last_updated=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.main", description="Serve the API and the chat page."
    )
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--port", type=int, default=8000, help="port to listen on")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="answer from the stored facts only, even if a Groq key is set",
    )
    args = parser.parse_args(argv)

    try:
        if args.no_llm:
            facts_only = get_settings().model_copy(update={"allow_no_llm": True})
            runtime = build_runtime(facts_only, llm=None)
        else:
            runtime = build_runtime()
    except StartupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    health = runtime.health()
    if health["status"] == "unhealthy":
        print(
            f"warning: starting without an index ({runtime.problem}); "
            "the page will show a maintenance message",
            file=sys.stderr,
        )
    uvicorn.run(
        create_app(runtime),
        host=args.host,
        port=args.port,
        access_log=False,  # the access log prints each visitor's address
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
