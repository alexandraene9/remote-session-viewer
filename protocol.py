import json
import socket
import struct
from typing import Any

from config import MAX_HEADER_BYTES, MAX_PAYLOAD_BYTES


class ProtocolError(Exception):
    pass


def recv_exact(sock: socket.socket, size: int) -> bytes:
    # Citim exact numarul de bytes cerut; recv poate intoarce bucati partiale.
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("Connection closed while receiving data")
        data.extend(chunk)
    return bytes(data)


def send_packet(sock: socket.socket, header: dict[str, Any], payload: bytes = b"") -> None:
    # Format pachet: [header_len(4)][payload_len(4)][header_json][payload_binar]
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if not header_bytes or len(header_bytes) > MAX_HEADER_BYTES:
        raise ProtocolError("Header size exceeds the protocol limit")
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ProtocolError("Payload size exceeds the protocol limit")

    packet = struct.pack("!II", len(header_bytes), len(payload)) + header_bytes + payload
    sock.sendall(packet)


def recv_packet(sock: socket.socket) -> tuple[dict[str, Any], bytes]:
    # Citim antetul fix (8 bytes) care descrie dimensiunile pachetului.
    lengths = recv_exact(sock, 8)
    header_len, payload_len = struct.unpack("!II", lengths)

    if header_len <= 0 or header_len > MAX_HEADER_BYTES:
        raise ProtocolError("Invalid header length")
    if payload_len > MAX_PAYLOAD_BYTES:
        raise ProtocolError("Payload size exceeds the protocol limit")

    header_bytes = recv_exact(sock, header_len)
    payload = recv_exact(sock, payload_len) if payload_len > 0 else b""

    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Invalid JSON header") from exc

    if not isinstance(header, dict):
        raise ProtocolError("Header must be a JSON object")

    return header, payload
