lazy import asyncio
lazy import hashlib
lazy import logging
lazy import time
lazy from collections.abc import Mapping
lazy from dataclasses import dataclass
lazy from datetime import UTC, datetime, timedelta
lazy from email.utils import parsedate_to_datetime
lazy from enum import IntEnum, StrEnum
lazy from http import HTTPStatus
lazy from types import MappingProxyType, TracebackType
lazy from typing import override
lazy from urllib.parse import quote, urlencode

lazy import httpx
lazy from pydantic import BaseModel, TypeAdapter, ValidationError
lazy from tenacity import (
    AsyncRetrying,
    RetryCallState,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
lazy from tenacity.wait import wait_base

lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.ports import NO_HEADERS, JsonFetcher
lazy from meme_scanner.storage.responses import ResponseArchive

logger = logging.getLogger(__name__)

JSON_CONTENT: Mapping[str, str] = MappingProxyType({"Content-Type": "application/json"})


class EdgeStatus(IntEnum):
    ORIGIN_ERROR = 520
    ORIGIN_DOWN = 521
    CONNECTION_TIMED_OUT = 522
    ORIGIN_UNREACHABLE = 523
    ORIGIN_TIMEOUT = 524


RETRYABLE_STATUSES = frozenset(
    {
        HTTPStatus.REQUEST_TIMEOUT,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.INTERNAL_SERVER_ERROR,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.SERVICE_UNAVAILABLE,
        HTTPStatus.GATEWAY_TIMEOUT,
        *EdgeStatus,
    }
)


class HttpGatewayError(Exception):
    pass


class UpstreamStatusError(HttpGatewayError):
    def __init__(self, url: str, status: int) -> None:
        super().__init__(f"{url} answered HTTP {status}")
        self.status = status


LIST_SAFE = ","


def api_path(*segments: str) -> str:
    return "/" + "/".join(quote(segment, safe=LIST_SAFE) for segment in segments)


class UpstreamPayloadError(HttpGatewayError):
    def __init__(self, url: str, error: ValidationError) -> None:
        super().__init__(
            f"{url} returned a payload that does not match its schema: {error.error_count()} errors"
        )


class OfflineMissError(HttpGatewayError):
    def __init__(self, url: str) -> None:
        super().__init__(f"{url} was never fetched, so it cannot be replayed offline")


class UpstreamUnavailableError(HttpGatewayError):
    def __init__(self, url: str, attempts: int, last_failure: str) -> None:
        super().__init__(f"{url} failed after {attempts} attempts: {last_failure}")


class RetryableResponseError(HttpGatewayError):
    def __init__(self, url: str, status: int, retry_after: float | None) -> None:
        super().__init__(f"{url} answered HTTP {status}")
        self.retry_after = retry_after


class ServerRequestedWait(wait_base):
    def __init__(self, fallback: wait_base, cap: timedelta) -> None:
        self._fallback = fallback
        self._cap = cap.total_seconds()

    @override
    def __call__(self, retry_state: RetryCallState) -> float:
        outcome = retry_state.outcome
        failure = outcome.exception() if outcome is not None else None
        if isinstance(failure, RetryableResponseError) and failure.retry_after is not None:
            return min(failure.retry_after, self._cap)
        return self._fallback(retry_state)


class RateLimiter:
    def __init__(self, budget: HostBudget) -> None:
        self._interval = 60.0 / budget.requests_per_minute
        self._next_slot = 0.0
        self._lock = asyncio.Lock()
        self._concurrency = asyncio.Semaphore(budget.max_concurrency)

    async def __aenter__(self) -> None:
        await self._concurrency.acquire()
        try:
            await self._wait_for_slot()
        except BaseException:
            self._concurrency.release()
            raise

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._concurrency.release()

    def defer(self, pause: float) -> None:
        self._next_slot = max(self._next_slot, time.monotonic() + pause)

    async def _wait_for_slot(self) -> None:
        async with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self._interval
        if slot > now:
            await asyncio.sleep(slot - now)


class RetryAnnouncer:
    def __init__(self, url: httpx.URL, limiter: RateLimiter) -> None:
        self._url = url
        self._limiter = limiter

    def __call__(self, retry_state: RetryCallState) -> None:
        outcome = retry_state.outcome
        action = retry_state.next_action
        if outcome is None or action is None:
            return
        failure = outcome.exception()
        if isinstance(failure, RetryableResponseError):
            self._limiter.defer(action.sleep)
        logger.warning("%s on %s, retrying in %.1fs", failure, self._url.host, action.sleep)


NO_CREDENTIALS: Mapping[ApiHost, Mapping[str, str]] = MappingProxyType({})


class HttpMethod(StrEnum):
    GET = "GET"
    POST = "POST"


@dataclass(frozen=True, slots=True)
class OutboundRequest:
    method: HttpMethod
    url: httpx.URL
    headers: Mapping[str, str]
    body: bytes | None

    async def send(self, client: httpx.AsyncClient, secret_params: Mapping[str, str]) -> httpx.Response:
        url = self.url.copy_merge_params(dict(secret_params)) if secret_params else self.url
        return await client.request(self.method.value, url, headers=self.headers, content=self.body)


class HttpGateway(JsonFetcher):
    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: HttpSettings,
        archive: ResponseArchive,
        *,
        credentials: Mapping[ApiHost, Mapping[str, str]] = NO_CREDENTIALS,
        secret_params: Mapping[ApiHost, Mapping[str, str]] = NO_CREDENTIALS,
    ) -> None:
        self._client = client
        self._settings = settings
        self._archive = archive
        self._credentials = credentials
        self._secret_params = secret_params
        self._limiters = {host: RateLimiter(budget) for host, budget in settings.budgets.items()}

    @override
    async def get[T](
        self,
        host: ApiHost,
        path: str,
        params: Mapping[str, str],
        ttl: timedelta,
        schema: TypeAdapter[T],
        *,
        headers: Mapping[str, str] = NO_HEADERS,
    ) -> T:
        url = httpx.URL(f"{host.base_url}{path}", params=dict(params))
        key = str(url.copy_with(fragment=urlencode(sorted(headers.items())))) if headers else str(url)
        request = OutboundRequest(
            HttpMethod.GET, url, {**headers, **self._credentials.get(host, NO_HEADERS)}, None
        )
        return await self._cached(host, key, ttl, schema, request)

    @override
    async def post[T](
        self, host: ApiHost, path: str, payload: BaseModel, ttl: timedelta, schema: TypeAdapter[T]
    ) -> T:
        body = payload.model_dump_json(by_alias=True).encode()
        url = httpx.URL(f"{host.base_url}{path}")
        key = str(url.copy_with(fragment=hashlib.sha256(body).hexdigest()))
        headers = {**JSON_CONTENT, **self._credentials.get(host, NO_HEADERS)}
        return await self._cached(
            host, key, ttl, schema, OutboundRequest(HttpMethod.POST, url, headers, body)
        )

    async def _cached[T](
        self, host: ApiHost, key: str, ttl: timedelta, schema: TypeAdapter[T], request: OutboundRequest
    ) -> T:
        archived = await self._archive.lookup(key, ttl)
        if archived is not None:
            try:
                return schema.validate_json(archived)
            except ValidationError as error:
                if self._archive.offline:
                    raise UpstreamPayloadError(key, error) from error
                logger.warning("archived response for %s no longer parses, fetching again", key)
        if self._archive.offline:
            raise OfflineMissError(key)
        payload = await self._fetch(host, request)
        try:
            parsed = schema.validate_json(payload)
        except ValidationError as error:
            raise UpstreamPayloadError(key, error) from error
        await self._archive.record(key, host.value, payload)
        return parsed

    async def _fetch(self, host: ApiHost, request: OutboundRequest) -> bytes:
        limiter = self._limiters[host]
        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._settings.max_attempts),
            wait=ServerRequestedWait(
                wait_exponential(multiplier=self._settings.backoff_base.total_seconds()),
                self._settings.max_retry_after,
            ),
            retry=retry_if_exception_type((httpx.TransportError, RetryableResponseError)),
            before_sleep=RetryAnnouncer(request.url, limiter),
        )
        try:
            return await retrying(self._attempt, limiter, host, request)
        except RetryError as error:
            failure = error.last_attempt.exception()
            raise UpstreamUnavailableError(
                str(request.url), self._settings.max_attempts, f"{type(failure).__name__}: {failure}"
            ) from failure

    async def _attempt(self, limiter: RateLimiter, host: ApiHost, request: OutboundRequest) -> bytes:
        async with limiter:
            response = await request.send(self._client, self._secret_params.get(host, NO_HEADERS))
        if response.status_code == HTTPStatus.OK:
            return response.content
        if response.status_code in RETRYABLE_STATUSES:
            raise RetryableResponseError(str(request.url), response.status_code, self._retry_after(response))
        raise UpstreamStatusError(str(request.url), response.status_code)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        raw = response.headers.get("retry-after")
        if raw is None:
            return None
        try:
            return max(float(raw), 0.0)
        except ValueError:
            pass
        try:
            moment = parsedate_to_datetime(raw)
        except TypeError, ValueError:
            logger.warning("ignoring unparseable Retry-After header %r", raw)
            return None
        return max((moment - datetime.now(UTC)).total_seconds(), 0.0)
