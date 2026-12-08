import socket
import struct
import unittest

from config import MAX_HEADER_BYTES, MAX_PAYLOAD_BYTES
from protocol import ProtocolError, recv_packet, send_packet


class ProtocolTests(unittest.TestCase):
    def test_round_trip_packet(self):
        sender, receiver = socket.socketpair()
        try:
            send_packet(sender, {"type": "frame"}, b"image")
            header, payload = recv_packet(receiver)
        finally:
            sender.close()
            receiver.close()

        self.assertEqual(header, {"type": "frame"})
        self.assertEqual(payload, b"image")

    def test_rejects_oversized_outgoing_payload(self):
        sender, receiver = socket.socketpair()
        try:
            receiver.setblocking(False)
            with self.assertRaises(ProtocolError):
                send_packet(sender, {"type": "frame"}, b"x" * (MAX_PAYLOAD_BYTES + 1))
            with self.assertRaises(BlockingIOError):
                receiver.recv(1)
        finally:
            sender.close()
            receiver.close()

    def test_rejects_oversized_incoming_lengths_before_reading_body(self):
        sender, receiver = socket.socketpair()
        try:
            sender.sendall(struct.pack("!II", MAX_HEADER_BYTES + 1, 0))
            with self.assertRaises(ProtocolError):
                recv_packet(receiver)
        finally:
            sender.close()
            receiver.close()

        sender, receiver = socket.socketpair()
        try:
            sender.sendall(struct.pack("!II", 2, MAX_PAYLOAD_BYTES + 1))
            with self.assertRaises(ProtocolError):
                recv_packet(receiver)
        finally:
            sender.close()
            receiver.close()


if __name__ == "__main__":
    unittest.main()
