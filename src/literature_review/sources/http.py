"""Polite HTTP access with retries and size limits."""

import json
import time

import httpx

from literature_review.models import Hits

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) litreview/0.1"
MAX_BYTES = 60_000_000


class SourceError(Exception):
    """A source could not answer."""


def get(url, params=None, headers=None, timeout=30.0, retries=2, redirects=True, limit=90.0):
    """GET a URL, retrying on timeouts, 429 and 5xx answers.

    The limit, in seconds, bounds each attempt even if the server sends data very slowly.
    Pass redirects=False when a header carries a key, so it never reaches another host.
    """
    problem = ""
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(2 * attempt)
        try:
            with httpx.Client(
                timeout=timeout,
                follow_redirects=redirects,
                headers={"User-Agent": USER_AGENT, **(headers or {})},
            ) as client, client.stream("GET", url, params=params) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    problem = f"HTTP {response.status_code}"
                    continue
                if response.status_code >= 300:
                    raise SourceError(f"HTTP {response.status_code}")
                body, started = bytearray(), time.monotonic()
                for chunk in response.iter_bytes():
                    body += chunk
                    if time.monotonic() - started > limit:
                        raise httpx.ReadTimeout("slow download")
                    if len(body) > MAX_BYTES:
                        raise SourceError("archivo demasiado grande")
                return Answer(bytes(body), str(response.url), response.encoding)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
            problem = type(error).__name__
    raise SourceError(problem)


def paged(page, limit: int, token=None) -> Hits:
    """Ask for pages until there are no more or the limit is reached.

    page(token) returns the papers, the number of raw entries, the total the source reports and
    the token of the next page. A failure after the first page keeps what was already received.
    """
    papers, fetched, total = [], 0, None
    while fetched < limit:
        try:
            batch, received, reported, token = page(token)
        except SourceError:
            if fetched:
                break
            raise
        papers += batch
        fetched += received
        total = reported if reported is not None else total
        if not received or token is None or (total is not None and fetched >= total):
            break
    return Hits(papers, total, fetched)


class Answer:
    """Body of a finished request."""

    def __init__(self, content: bytes, url: str, encoding: str | None):
        """Store the body and the final URL."""
        self.content, self.url, self.encoding = content, url, encoding

    @property
    def text(self) -> str:
        """Decode the body."""
        try:
            return self.content.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self):
        """Parse the body as JSON."""
        try:
            return json.loads(self.content)
        except ValueError as error:
            raise SourceError("respuesta no válida") from error
