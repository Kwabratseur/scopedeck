# SPDX-License-Identifier: GPL-3.0-or-later
"""SCPI over a plain TCP socket, the transport most LAN oscilloscopes offer."""

import socket
import threading
import time


class LinkError(Exception):
    """The instrument did not answer the way it should."""


class SocketLink:
    def __init__(self, host: str, port: int = 5555, timeout: float = 4.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.lock = threading.RLock()
        self._sock = None
        self._buf = b""

    def open(self) -> None:
        self.close()
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError as exc:
            self._sock = None
            raise LinkError(
                f"No connection to {self.host}:{self.port}. Check that the scope is on, "
                f"has a network cable, and that LAN remote control is enabled. ({exc})"
            ) from exc
        self._buf = b""

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def _fill(self) -> None:
        data = self._sock.recv(65536)
        if not data:
            raise LinkError("The scope closed the connection.")
        self._buf += data

    def _line(self) -> bytes:
        while b"\n" not in self._buf:
            self._fill()
        line, self._buf = self._buf.split(b"\n", 1)
        return line

    def _take(self, count: int) -> bytes:
        chunks, have = [self._buf], len(self._buf)
        while have < count:
            data = self._sock.recv(min(1 << 18, max(4096, count - have)))
            if not data:
                raise LinkError("The scope closed the connection.")
            chunks.append(data)
            have += len(data)
        blob = b"".join(chunks)
        self._buf = blob[count:]
        return blob[:count]

    def _guard(self, action, retry: bool):
        """Run an exchange. A failed one leaves stray bytes, so always reconnect after it."""
        with self.lock:
            for attempt in (0, 1):
                if self._sock is None:
                    self.open()
                try:
                    return action()
                except (OSError, LinkError, ValueError) as exc:
                    self.close()
                    if attempt or not retry:
                        raise LinkError(f"The scope stopped answering. ({exc})") from exc
                    time.sleep(0.1)

    def write(self, command: str) -> None:
        # Not retried: repeating a command such as :SINGle could re-arm a finished capture.
        self._guard(lambda: self._sock.sendall(command.encode("ascii") + b"\n"), retry=False)

    def query(self, command: str) -> str:
        def action():
            self._buf = b""
            self._sock.sendall(command.encode("ascii") + b"\n")
            return self._line().decode("ascii", "replace").strip()

        return self._guard(action, retry=True)

    def query_block(self, command: str, timeout: float = 15.0) -> bytes:
        """Read an IEEE 488.2 block: #<digits><length><data>\\n."""

        def action():
            self._buf = b""
            self._sock.settimeout(timeout)
            try:
                self._sock.sendall(command.encode("ascii") + b"\n")
                head = self._take(2)
                if head[:1] != b"#":
                    raise LinkError(f"Expected binary data, got {head!r}")
                size = int(self._take(int(head[1:2])))
                data = self._take(size)
                self._take(1)
                return data
            finally:
                if self._sock is not None:
                    self._sock.settimeout(self.timeout)

        return self._guard(action, retry=True)


def identify(host: str, port: int = 5555, timeout: float = 0.6):
    """Return the *IDN? answer of whatever listens there, or None."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(max(timeout, 1.0))
            sock.sendall(b"*IDN?\n")
            data = b""
            while b"\n" not in data and len(data) < 200:
                part = sock.recv(200)
                if not part:
                    break
                data += part
    except OSError:
        return None
    text = data.decode("ascii", "replace").strip()
    return text if text.count(",") >= 3 else None
