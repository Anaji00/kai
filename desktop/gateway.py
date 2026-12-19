"""
Unified Local ASGI Gateway for KAI Sanctuary CRM Desktop.

Runs on a single free loopback port (http://127.0.0.1:<app_port>) and routes:
- /__desktop/status -> instant readiness telemetry for the desktop shell
- /api/v1/*, /api/auth/*, /docs, /redoc, /openapi.json -> FastAPI backend IN-PROCESS
- All other paths (/portal/*, /_next/*, /api/portal/*, public pages, static assets)
  -> transparent streaming proxy to the local Next.js standalone server

Because the desktop WebView2 window talks to a single origin for both UI and API,
HttpOnly session cookies, CSRF double-submit tokens, and SameSite=Lax work
identically to production with zero CORS or port-collision issues.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Iterable, Tuple
import httpx

logger = logging.getLogger("kai_desktop.gateway")

_HOP_BY_HOP_HEADERS = frozenset({
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailers",
    b"transfer-encoding",
    b"upgrade",
})

_BACKEND_PREFIXES = (
    "/api/v1",
    "/api/auth",
)
_BACKEND_EXACT = frozenset({
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
})


class DesktopGatewayApp:
    """ASGI 3.0 wrapper combining the in-process FastAPI backend and Next.js proxy."""

    def __init__(
        self,
        backend_app: Any,
        next_host: str,
        next_port: int,
        app_host: str,
        app_port: int,
        is_next_ready: Callable[[], bool],
    ) -> None:
        self.backend_app = backend_app
        self.next_host = next_host
        self.next_port = next_port
        self.next_origin = f"http://{next_host}:{next_port}"
        self.app_host = app_host
        self.app_port = app_port
        self.app_origin = f"http://{app_host}:{app_port}"
        self._is_next_ready = is_next_ready
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.next_origin,
                follow_redirects=False,
                timeout=httpx.Timeout(120.0, connect=10.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=30),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    def _is_backend_path(self, path: str) -> bool:
        if path in _BACKEND_EXACT:
            return True
        for prefix in _BACKEND_PREFIXES:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        return False

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        scope_type = scope.get("type")

        if scope_type == "lifespan":
            async def _wrapped_receive():
                message = await receive()
                if message.get("type") == "lifespan.shutdown":
                    await self.close()
                return message

            await self.backend_app(scope, _wrapped_receive, send)
            return

        if scope_type != "http":
            await self.backend_app(scope, receive, send)
            return

        path = scope.get("path", "")

        if path == "/__desktop/status":
            payload = json.dumps({
                "backend": "ok",
                "frontend": "ok" if self._is_next_ready() else "starting",
                "appOrigin": self.app_origin,
            }).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            })
            await send({"type": "http.response.body", "body": payload, "more_body": False})
            return

        if self._is_backend_path(path):
            await self.backend_app(scope, receive, send)
            return

        await self._proxy_to_next(scope, receive, send)

    async def _read_request_body(self, receive: Callable) -> bytes:
        chunks = []
        while True:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.request":
                body = message.get("body", b"")
                if body:
                    chunks.append(body)
                if not message.get("more_body", False):
                    break
            elif msg_type == "http.disconnect":
                break
        return b"".join(chunks)

    def _build_upstream_headers(self, raw_headers: Iterable[Tuple[bytes, bytes]]) -> list[Tuple[bytes, bytes]]:
        out: list[Tuple[bytes, bytes]] = []
        for k, v in raw_headers:
            kl = k.lower()
            if kl in _HOP_BY_HOP_HEADERS or kl in (b"host", b"accept-encoding", b"content-length"):
                continue
            out.append((k, v))
        out.append((b"host", f"{self.next_host}:{self.next_port}".encode("ascii")))
        out.append((b"x-forwarded-host", f"{self.app_host}:{self.app_port}".encode("ascii")))
        out.append((b"x-forwarded-proto", b"http"))
        # Request identity encoding on loopback so Content-Length and raw streaming always align cleanly.
        out.append((b"accept-encoding", b"identity"))
        return out

    def _rewrite_response_headers(self, raw_headers: Iterable[Tuple[bytes, bytes]]) -> list[Tuple[bytes, bytes]]:
        out: list[Tuple[bytes, bytes]] = []
        next_prefix_1 = f"http://{self.next_host}:{self.next_port}".encode("ascii")
        next_prefix_2 = f"http://localhost:{self.next_port}".encode("ascii")
        app_prefix = self.app_origin.encode("ascii")

        for k, v in raw_headers:
            kl = k.lower()
            if kl in _HOP_BY_HOP_HEADERS:
                continue
            if kl == b"location":
                if v.startswith(next_prefix_1):
                    v = app_prefix + v[len(next_prefix_1):]
                elif v.startswith(next_prefix_2):
                    v = app_prefix + v[len(next_prefix_2):]
            out.append((k, v))
        return out

    async def _proxy_to_next(self, scope: dict, receive: Callable, send: Callable) -> None:
        method = scope.get("method", "GET")
        raw_path: bytes = scope.get("raw_path") or scope.get("path", "/").encode("utf-8")
        query_string: bytes = scope.get("query_string", b"")
        target_path = raw_path.decode("latin-1")
        if query_string:
            target_path = f"{target_path}?{query_string.decode('latin-1')}"

        headers = self._build_upstream_headers(scope.get("headers", []))
        body = await self._read_request_body(receive) if method not in ("GET", "HEAD") else b""

        client = self._get_client()
        try:
            async with client.stream(
                method=method,
                url=target_path,
                headers=headers,
                content=body if body else None,
            ) as upstream:
                resp_headers = self._rewrite_response_headers(upstream.headers.raw)
                await send({
                    "type": "http.response.start",
                    "status": upstream.status_code,
                    "headers": resp_headers,
                })
                async for chunk in upstream.aiter_raw():
                    if chunk:
                        await send({
                            "type": "http.response.body",
                            "body": chunk,
                            "more_body": True,
                        })
                await send({"type": "http.response.body", "body": b"", "more_body": False})
        except httpx.HTTPError as exc:
            logger.warning("Upstream Next.js proxy error on %s %s: %s", method, target_path, exc)
            msg = (
                "KAI Sanctuary CRM UI server is still initializing or temporarily unavailable. "
                "Please refresh in a moment."
            ).encode("utf-8")
            await send({
                "type": "http.response.start",
                "status": 503,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(msg)).encode("ascii")),
                    (b"retry-after", b"1"),
                ],
            })
            await send({"type": "http.response.body", "body": msg, "more_body": False})
