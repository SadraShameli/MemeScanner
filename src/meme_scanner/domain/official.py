lazy from collections.abc import Mapping
lazy from dataclasses import dataclass
lazy from urllib.parse import SplitResult, urlsplit

lazy from langcodes import tag_is_valid

_WWW = "www."


def _split(raw: str) -> SplitResult:
    parts = urlsplit(raw)
    return parts if parts.netloc else urlsplit(f"//{raw}")


@dataclass(frozen=True, slots=True)
class HostAliases:
    canonical: Mapping[str, str]

    @classmethod
    def of(cls, groups: Mapping[str, tuple[str, ...]]) -> HostAliases:
        return cls({alias.lower(): host.lower() for host, names in groups.items() for alias in names})

    def resolve(self, raw: str) -> str:
        host = raw.lower().rstrip(".")
        host = self.canonical.get(host, host).removeprefix(_WWW)
        return self.canonical.get(host, host)


@dataclass(frozen=True, slots=True)
class LinkTarget:
    host: str
    segments: tuple[str, ...]

    @classmethod
    def parse(cls, raw: str, aliases: HostAliases) -> LinkTarget:
        parts = _split(raw)
        segments = tuple(p.lower().removeprefix("@") for p in parts.path.split("/") if p)
        return cls(host=aliases.resolve(parts.hostname or ""), segments=segments)

    def within(self, domain: str) -> bool:
        return self.host == domain or self.host.endswith(f".{domain}")

    def under(self, page: LinkTarget) -> bool:
        if self.host != page.host:
            return False
        size = len(page.segments)
        unlocalised = self.segments[1:] if self.segments and tag_is_valid(self.segments[0]) else self.segments
        return page.segments in {self.segments[:size], unlocalised[:size]}


@dataclass(frozen=True, slots=True)
class OfficialPresence:
    domains: frozenset[str]
    pages: tuple[LinkTarget, ...]
    aliases: HostAliases

    @classmethod
    def build(
        cls, domains: tuple[str, ...], pages: tuple[str, ...], aliases: Mapping[str, tuple[str, ...]]
    ) -> OfficialPresence:
        resolved = HostAliases.of(aliases)
        return cls(
            domains=frozenset(resolved.resolve(d) for d in domains),
            pages=tuple(LinkTarget.parse(p, resolved) for p in pages),
            aliases=resolved,
        )

    def owns(self, link: str) -> bool:
        target = LinkTarget.parse(link, self.aliases)
        return any(target.within(d) for d in self.domains) or any(target.under(p) for p in self.pages)
