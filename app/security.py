"""Public-facing security guardrails (zero external dependencies, frictionless in local dev):
1. Optional demo passcode (LLM_DEMO_PASSCODE): protects LLM mode in public deployments while keeping demo mode open.
2. In-memory sliding-window IP rate limiter + global daily quota circuit breaker: prevents LLM API bill exhaustion.
3. Concurrency cap: limits active in-flight LLM diagnostic runs to mitigate slow-request DoS.
4. HTTP security middleware: enforces request body size limits (413) and injects standard browser security headers.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import hmac
import logging
import math
import threading
import time
from typing import Iterator

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import (
    llm_demo_passcode,
    llm_global_daily_limit,
    llm_max_concurrency,
    llm_rate_limit_exempt_local,
    llm_rate_limit_per_day,
    llm_rate_limit_per_minute,
    max_request_body_bytes,
    remediation_rate_limit_per_minute,
    trust_proxy_headers,
)

logger = logging.getLogger("devops_agent.security")

# Loopback addresses exempted by default so local evaluation scripts (30 cases) are not self-throttled.
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
# Hard ceiling on distinct tracked IPs to prevent random-IP flood attacks from exhausting memory.
_MAX_TRACKED_IPS = 10_000
_ONE_MINUTE = 60.0
_ONE_DAY = 86_400.0


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter with bounded memory and active-concurrency tracking."""

    def __init__(self) -> None:
        # Shared across FastAPI's synchronous worker threadpool; guard all mutations with a lock.
        self._lock = threading.Lock()
        # Map client IP -> monotonically increasing timestamps within each sliding window (oldest on left).
        self._llm_ip_minute: dict[str, deque[float]] = {}
        self._llm_ip_day: dict[str, deque[float]] = {}
        # Global 24-hour request timestamps shared across all IPs as a hard daily spend cap.
        self._llm_global_day: deque[float] = deque()
        # Per-IP 1-minute request timestamps for /remediation/* endpoints.
        self._remediation_ip_minute: dict[str, deque[float]] = {}
        # Number of currently running LLM diagnostic requests.
        self._active_llm_requests: int = 0

    def reset(self) -> None:
        """Clear all rate-limit buckets and active concurrency counters (primarily for test isolation)."""
        with self._lock:
            self._llm_ip_minute.clear()
            self._llm_ip_day.clear()
            self._llm_global_day.clear()
            self._remediation_ip_minute.clear()
            self._active_llm_requests = 0

    @staticmethod
    def _prune(bucket: deque[float], cutoff: float) -> None:
        """Drop timestamps older than the sliding window cutoff from the left of the deque."""
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    @staticmethod
    def _evict_if_needed(store: dict[str, deque[float]], cutoff: float) -> None:
        """Reclaim memory when tracked IP count reaches the cap to prevent IP-flooding OOM.

        First sweeps fully expired IP entries; if still at capacity, evicts the oldest inserted key (FIFO).
        """
        if len(store) < _MAX_TRACKED_IPS:
            return
        stale_keys = [
            key for key, bucket in store.items()
            if not bucket or bucket[-1] <= cutoff
        ]
        for key in stale_keys:
            store.pop(key, None)
        if len(store) >= _MAX_TRACKED_IPS:
            # Python dicts preserve insertion order, so the first key is the oldest entry.
            oldest_key = next(iter(store))
            store.pop(oldest_key, None)

    def check_and_record_llm(
        self,
        client_ip: str,
        *,
        per_minute: int,
        per_day: int,
        global_per_day: int,
        now: float | None = None,
    ) -> dict[str, str]:
        """Validate and record an LLM-mode request across global daily, per-IP minute, and per-IP daily limits.

        Raises HTTP 429 with Retry-After if any limit is exceeded. Timestamps are only recorded after
        all checks pass so rejected requests never consume quota. Returns X-RateLimit-* response headers.
        """
        # Use monotonic clock rather than wall-clock time so NTP adjustments cannot skew windows.
        ts = time.monotonic() if now is None else now
        minute_cutoff = ts - _ONE_MINUTE
        day_cutoff = ts - _ONE_DAY

        with self._lock:
            # 1. Global daily circuit breaker (protects API budget against distributed abuse).
            if global_per_day > 0:
                self._prune(self._llm_global_day, day_cutoff)
                if len(self._llm_global_day) >= global_per_day:
                    # Wait until the oldest timestamp ages out of the 24h window.
                    retry_after = max(1, math.ceil(_ONE_DAY - (ts - self._llm_global_day[0])))
                    logger.warning("security_global_daily_quota_exceeded limit=%d", global_per_day)
                    raise HTTPException(
                        status_code=429,
                        detail=(
                            f"今日全站 LLM 演示额度（{global_per_day} 次/天）已用尽，"
                            "请切换为 mode='demo' 体验完整离线诊断，或明日再试。"
                        ),
                        headers={"Retry-After": str(retry_after)},
                    )

            # 2. Per-IP 1-minute sliding window check.
            ip_min_bucket = self._llm_ip_minute.get(client_ip)
            if ip_min_bucket is not None:
                self._prune(ip_min_bucket, minute_cutoff)
                if not ip_min_bucket:
                    # Remove empty buckets eagerly to keep memory usage small.
                    self._llm_ip_minute.pop(client_ip, None)
                    ip_min_bucket = None

            if per_minute > 0 and ip_min_bucket is not None and len(ip_min_bucket) >= per_minute:
                retry_after = max(1, math.ceil(_ONE_MINUTE - (ts - ip_min_bucket[0])))
                logger.warning("security_ip_minute_rate_limited ip=%s limit=%d", client_ip, per_minute)
                raise HTTPException(
                    status_code=429,
                    detail=f"请求过于频繁（单 IP 限流 {per_minute} 次/分钟），请在 {retry_after} 秒后重试，或切换为 mode='demo'。",
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(per_minute),
                        "X-RateLimit-Remaining": "0",
                    },
                )

            # 3. Per-IP 24-hour sliding window check.
            ip_day_bucket = self._llm_ip_day.get(client_ip)
            if ip_day_bucket is not None:
                self._prune(ip_day_bucket, day_cutoff)
                if not ip_day_bucket:
                    self._llm_ip_day.pop(client_ip, None)
                    ip_day_bucket = None

            if per_day > 0 and ip_day_bucket is not None and len(ip_day_bucket) >= per_day:
                retry_after = max(1, math.ceil(_ONE_DAY - (ts - ip_day_bucket[0])))
                logger.warning("security_ip_daily_rate_limited ip=%s limit=%d", client_ip, per_day)
                raise HTTPException(
                    status_code=429,
                    detail=f"当前 IP 今日 LLM 演示额度（{per_day} 次/天）已用尽，请切换为 mode='demo' 体验或明日再试。",
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(per_day),
                        "X-RateLimit-Remaining": "0",
                    },
                )

            # 4. Commit timestamps only after every rate-limit dimension succeeds.
            if per_minute > 0:
                if ip_min_bucket is None:
                    self._evict_if_needed(self._llm_ip_minute, minute_cutoff)
                    ip_min_bucket = deque()
                    self._llm_ip_minute[client_ip] = ip_min_bucket
                ip_min_bucket.append(ts)

            if per_day > 0:
                if ip_day_bucket is None:
                    self._evict_if_needed(self._llm_ip_day, day_cutoff)
                    ip_day_bucket = deque()
                    self._llm_ip_day[client_ip] = ip_day_bucket
                ip_day_bucket.append(ts)

            if global_per_day > 0:
                self._llm_global_day.append(ts)

            # Expose standard per-minute quota headers to callers.
            headers: dict[str, str] = {}
            if per_minute > 0 and ip_min_bucket is not None:
                headers["X-RateLimit-Limit"] = str(per_minute)
                headers["X-RateLimit-Remaining"] = str(max(0, per_minute - len(ip_min_bucket)))
            return headers

    def check_and_record_remediation(
        self,
        client_ip: str,
        *,
        per_minute: int,
        now: float | None = None,
    ) -> None:
        """Apply per-IP minute rate limiting on /remediation/* endpoints.

        Protects in-memory MemorySaver state and the append-only JSONL audit log from spam.
        """
        if per_minute <= 0:
            return
        ts = time.monotonic() if now is None else now
        cutoff = ts - _ONE_MINUTE
        with self._lock:
            bucket = self._remediation_ip_minute.get(client_ip)
            if bucket is not None:
                self._prune(bucket, cutoff)
                if not bucket:
                    self._remediation_ip_minute.pop(client_ip, None)
                    bucket = None
            if bucket is not None and len(bucket) >= per_minute:
                retry_after = max(1, math.ceil(_ONE_MINUTE - (ts - bucket[0])))
                logger.warning("security_remediation_rate_limited ip=%s limit=%d", client_ip, per_minute)
                raise HTTPException(
                    status_code=429,
                    detail=f"受控变更接口请求过于频繁（{per_minute} 次/分钟），请在 {retry_after} 秒后重试。",
                    headers={"Retry-After": str(retry_after)},
                )
            if bucket is None:
                self._evict_if_needed(self._remediation_ip_minute, cutoff)
                bucket = deque()
                self._remediation_ip_minute[client_ip] = bucket
            bucket.append(ts)

    def acquire_llm_slot(self, max_concurrency: int) -> None:
        """Reserve an active LLM execution slot; fail fast with HTTP 429 if at capacity."""
        with self._lock:
            if self._active_llm_requests >= max_concurrency:
                logger.warning("security_llm_concurrency_exceeded max=%d", max_concurrency)
                raise HTTPException(
                    status_code=429,
                    detail=f"当前并发 LLM 诊断请求已达上限（{max_concurrency}），请稍后重试或使用 mode='demo'。",
                    headers={"Retry-After": "3"},
                )
            self._active_llm_requests += 1

    def release_llm_slot(self) -> None:
        """Release an active LLM execution slot (must be called in a finally block)."""
        with self._lock:
            self._active_llm_requests = max(0, self._active_llm_requests - 1)


# Process-wide singleton limiter (for multi-replica production deployments, back this with Redis).
rate_limiter = InMemoryRateLimiter()


def get_client_ip(request: Request) -> str:
    """Resolve client IP safely without trusting spoofable headers by default.

    Proxy headers (CF-Connecting-IP, X-Forwarded-For, X-Real-IP) are only honored when
    TRUST_PROXY_HEADERS=true is explicitly configured behind a trusted reverse proxy or CDN.
    """
    if trust_proxy_headers():
        # Prefer Cloudflare's edge-verified client IP header when present.
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
        # Standard proxy chain header ("client_ip, proxy1, proxy2"): take the leftmost origin IP.
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            first_hop = xff.split(",")[0].strip()
            if first_hop:
                return first_hop
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _extract_passcode(request: Request) -> str:
    """Extract optional demo passcode from X-Demo-Passcode or Authorization: Bearer headers."""
    header_code = request.headers.get("x-demo-passcode", "").strip()
    if header_code:
        return header_code
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


def verify_llm_passcode(request: Request) -> None:
    """Validate optional LLM_DEMO_PASSCODE using constant-time comparison to resist timing attacks.

    When LLM_DEMO_PASSCODE is unset, returns immediately for frictionless local development.
    """
    expected = llm_demo_passcode()
    if not expected:
        return
    provided = _extract_passcode(request)
    if not provided or not hmac.compare_digest(provided, expected):
        logger.warning("security_passcode_rejected ip=%s path=%s", get_client_ip(request), request.url.path)
        raise HTTPException(
            status_code=401,
            detail="LLM 模式需要有效的演示口令（请填写演示口令或通过请求头 X-Demo-Passcode 传入，或切换为 mode='demo' 免费体验）。",
            headers={"WWW-Authenticate": "Bearer"},
        )


def enforce_llm_access(request: Request) -> dict[str, str]:
    """Run LLM endpoint access controls: verify passcode first, then enforce IP and global quotas.

    Passcode verification runs before rate limiting so unauthorized probes do not consume quota.
    Loopback hosts are exempted by default to keep local benchmark runs smooth.
    """
    verify_llm_passcode(request)
    client_ip = get_client_ip(request)
    if llm_rate_limit_exempt_local() and client_ip in _LOOPBACK_HOSTS:
        return {}
    return rate_limiter.check_and_record_llm(
        client_ip,
        per_minute=llm_rate_limit_per_minute(),
        per_day=llm_rate_limit_per_day(),
        global_per_day=llm_global_daily_limit(),
    )


def enforce_remediation_rate_limit(request: Request) -> None:
    """Enforce per-IP rate limiting on controlled remediation endpoints (loopback exempted by default)."""
    client_ip = get_client_ip(request)
    if llm_rate_limit_exempt_local() and client_ip in _LOOPBACK_HOSTS:
        return
    rate_limiter.check_and_record_remediation(
        client_ip,
        per_minute=remediation_rate_limit_per_minute(),
    )


@contextmanager
def llm_concurrency_guard() -> Iterator[None]:
    """Context manager for synchronous /diagnose requests that guarantees slot release on exit."""
    rate_limiter.acquire_llm_slot(llm_max_concurrency())
    try:
        yield
    finally:
        rate_limiter.release_llm_slot()


class SecurityHardeningMiddleware(BaseHTTPMiddleware):
    """Global HTTP security middleware enforcing request body size limits and defensive headers."""

    async def dispatch(self, request: Request, call_next):
        max_bytes = max_request_body_bytes()

        # First check: reject oversized payloads early via Content-Length before buffering the body.
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": f"请求体过大，最大允许 {max_bytes} 字节。"},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"detail": "无效的 Content-Length 请求头。"},
                )

        # Second check: guard actual body size for chunked/headerless write requests.
        if request.method in {"POST", "PUT", "PATCH"}:
            body = await request.body()
            if len(body) > max_bytes:
                return JSONResponse(
                    status_code=413,
                    content={"detail": f"请求体过大，最大允许 {max_bytes} 字节。"},
                )

        response = await call_next(request)

        # Apply baseline browser defense-in-depth headers (setdefault allows per-route overrides).
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        # Restrict script/style/connect origins while permitting the self-contained inline UI script/styles.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
        )
        # Emit HSTS only when served over HTTPS (directly or behind a TLS-terminating proxy).
        forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
        if request.url.scheme == "https" or forwarded_proto == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

        return response
