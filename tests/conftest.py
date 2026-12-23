"""No test may depend on today's news or on the network."""

import socket

import pytest

from acenews import publication


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    connect = socket.socket.connect

    def refuse(self, address):
        if self.family == socket.AF_UNIX or address[0] in ("127.0.0.1", "::1", "localhost"):
            return connect(self, address)
        raise AssertionError(f"A test reached for the network: {address}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    # An edition also reads the complete lists of more outlets.
    monkeypatch.setattr(publication.Run, "further", lambda self: [])
