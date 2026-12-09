lazy import hashlib
lazy import zlib
lazy from collections.abc import Callable
lazy from datetime import UTC, datetime, timedelta

lazy from sqlalchemy import select
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import ResponseBody, ResponseFetch


def utc_now() -> datetime:
    return datetime.now(UTC)


class ResponseArchive:
    def __init__(
        self,
        database: Database,
        *,
        offline: bool,
        refresh: bool,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._database = database
        self._offline = offline
        self._refresh = refresh
        self._clock = clock or utc_now

    @property
    def offline(self) -> bool:
        return self._offline

    async def lookup(self, url: str, ttl: timedelta) -> bytes | None:
        if self._refresh and not self._offline:
            return None
        query = (
            select(ResponseBody.body)
            .join(ResponseFetch, ResponseFetch.digest == ResponseBody.digest)
            .where(ResponseFetch.url == url)
        )
        if not self._offline:
            query = query.where(ResponseFetch.fetched_at >= self._clock() - ttl)
        query = query.order_by(ResponseFetch.fetched_at.desc()).limit(1)
        async with self._database.transaction() as session:
            body = await session.scalar(query)
            return None if body is None else zlib.decompress(body)

    async def record(self, url: str, host: str, body: bytes) -> None:
        digest = hashlib.sha256(body).hexdigest()
        async with self._database.transaction() as session:
            await session.execute(
                insert(ResponseBody)
                .values({ResponseBody.digest: digest, ResponseBody.body: zlib.compress(body)})
                .on_conflict_do_nothing(index_elements=[ResponseBody.digest])
            )
            session.add(ResponseFetch(url=url, host=host, fetched_at=self._clock(), digest=digest))
