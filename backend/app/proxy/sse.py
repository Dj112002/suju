"""Small helpers for reading a response while it streams past, without changing it.

SSEParser    splits a byte stream into server-sent events ("event: ...\\ndata: ...\\n\\n")
make_decoder undoes gzip/deflate so we can read usage (the forwarded bytes stay as-is)
"""

from __future__ import annotations

import re
import zlib
from collections.abc import Callable
from dataclasses import dataclass

# An event ends with an empty line. Lines may end in \n, \r\n or \r (SSE spec).
# (A lone \r must not be followed by \n, or "\r\n" would count as two line ends.)
_EOL = rb"(?:\r\n|\r(?!\n)|\n)"
_BOUNDARY = re.compile(_EOL + _EOL)
_LINE = re.compile(r"\r\n|\r|\n")

# Safety limit: one event bigger than this is not parsed (but still forwarded).
MAX_EVENT_BYTES = 32 * 1024 * 1024


@dataclass
class RawEvent:
    raw: bytes  # the exact bytes, so they can be forwarded unchanged
    event: str | None = None  # the "event:" field
    data: str = ""  # all "data:" lines joined with "\n"
    parsed: bool = True  # False = bytes we could not parse (forward only)


def parse_event(raw: bytes) -> RawEvent:
    """Read the fields of one complete event."""
    event: str | None = None
    data_lines: list[str] = []
    for line in _LINE.split(raw.decode("utf-8", errors="replace")):
        if not line or line.startswith(":"):  # empty line or comment (e.g. keep-alive)
            continue
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "event":
            event = value
        elif name == "data":
            data_lines.append(value)
    return RawEvent(raw=raw, event=event, data="\n".join(data_lines))


class SSEParser:
    """Feed it bytes as they arrive; it returns each event once it is complete."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._scan_from = 0  # no boundary before this index (avoids re-scanning)
        self.given_up = False

    def feed(self, chunk: bytes) -> list[RawEvent]:
        if self.given_up:
            return [RawEvent(raw=chunk, parsed=False)] if chunk else []
        self._buf += chunk
        events: list[RawEvent] = []
        while True:
            match = _BOUNDARY.search(self._buf, max(self._scan_from - 3, 0))
            if match is None:
                break
            raw = bytes(self._buf[: match.end()])
            del self._buf[: match.end()]
            self._scan_from = 0
            events.append(parse_event(raw))
        self._scan_from = len(self._buf)
        if len(self._buf) > MAX_EVENT_BYTES:
            # Something odd: stop parsing, just hand the bytes back for forwarding.
            self.given_up = True
            events.append(RawEvent(raw=bytes(self._buf), parsed=False))
            self._buf.clear()
        return events

    def flush(self) -> RawEvent | None:
        """Whatever is left when the stream ends (an event without the final blank line)."""
        if not self._buf:
            return None
        raw = bytes(self._buf)
        self._buf.clear()
        return parse_event(raw) if not self.given_up else RawEvent(raw=raw, parsed=False)


def make_decoder(content_encoding: str | None) -> Callable[[bytes], bytes] | None:
    """A function that turns the raw response bytes into plain bytes, or None if we
    can't (e.g. brotli). The proxy asks for uncompressed responses, so this is a
    fallback in case a server compresses anyway."""
    encoding = (content_encoding or "identity").strip().lower()
    if encoding in ("", "identity"):
        return lambda data: data
    if encoding in ("gzip", "x-gzip", "deflate"):
        # wbits = MAX_WBITS | 32: accept both gzip and zlib headers automatically.
        return zlib.decompressobj(zlib.MAX_WBITS | 32).decompress
    return None
