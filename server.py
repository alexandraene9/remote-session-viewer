import logging
import socket
import threading
import time
from dataclasses import dataclass, field

from config import MAX_USERNAME_LENGTH, SERVER_BIND_HOST, SERVER_PORT
from protocol import ProtocolError, recv_packet, send_packet


logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")


@dataclass
class ClientSession:
    name: str
    sock: socket.socket
    addr: tuple[str, int]
    send_lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, header: dict, payload: bytes = b"") -> None:
        with self.send_lock:
            send_packet(self.sock, header, payload)


class RemoteDesktopServer:
    def __init__(self, host: str = SERVER_BIND_HOST, port: int = SERVER_PORT):
        self.host = host
        self.port = port

        # Structuri partajate intre thread-uri client.
        self.lock = threading.Lock()
        self.clients: dict[str, ClientSession] = {}
        self.viewer_to_target: dict[str, str] = {}
        self.target_to_viewers: dict[str, set[str]] = {}
        self.pending_selections: dict[str, tuple[str, int]] = {}

    def start(self) -> None:
        server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind((self.host, self.port))
        server_socket.listen(64)

        logging.info("Server started on %s:%s", self.host, self.port)

        while True:
            client_socket, addr = server_socket.accept()
            threading.Thread(target=self.handle_client, args=(client_socket, addr), daemon=True).start()

    def handle_client(self, client_socket: socket.socket, addr: tuple[str, int]) -> None:
        username = None
        registered = False

        try:
            header, _ = recv_packet(client_socket)
            if header.get("type") != "connect":
                send_packet(client_socket, {"type": "connect_deny", "reason": "First message must be connect"})
                return

            username = str(header.get("name", "")).strip()
            if not username:
                send_packet(client_socket, {"type": "connect_deny", "reason": "Username cannot be empty"})
                return
            if len(username) > MAX_USERNAME_LENGTH:
                send_packet(
                    client_socket,
                    {"type": "connect_deny", "reason": f"Username cannot exceed {MAX_USERNAME_LENGTH} characters"},
                )
                return

            with self.lock:
                if username in self.clients:
                    send_packet(client_socket, {"type": "connect_deny", "reason": "Username already used"})
                    return

                # Marcam sesiunea ca inregistrata doar dupa insert in dictionar.
                session = ClientSession(name=username, sock=client_socket, addr=addr)
                self.clients[username] = session
                registered = True
                users = sorted(self.clients.keys())
                others = [self.clients[name] for name in self.clients if name != username]

            session.send(
                {
                    "type": "connect_ok",
                    "server_time": time.time(),
                    "protocol": "rdp-lite-v2",
                }
            )
            session.send({"type": "user_list", "users": users})

            for other in others:
                self.safe_send(other, {"type": "user_join", "name": username})

            logging.info("Client connected: %s from %s", username, addr)

            while True:
                header, payload = recv_packet(client_socket)
                msg_type = header.get("type")

                if msg_type == "select":
                    self.handle_select(viewer=username, target=str(header.get("target", "")).strip(), interval_ms=int(header.get("interval_ms", 500)))
                elif msg_type == "unselect":
                    self.handle_unselect(viewer=username)
                elif msg_type == "consent_response":
                    self.handle_consent_response(
                        target=username,
                        viewer=str(header.get("viewer", "")).strip(),
                        accepted=header.get("accepted") is True,
                    )
                elif msg_type == "frame":
                    self.handle_frame(source=username, header=header, payload=payload)
                elif msg_type == "disconnect":
                    return
                elif msg_type == "ping":
                    self.send_to(username, {"type": "pong", "server_time": time.time()})
                else:
                    self.send_to(username, {"type": "error", "reason": f"Unknown message type: {msg_type}"})

        except (ConnectionError, OSError):
            pass
        except ProtocolError as exc:
            logging.warning("Protocol error from %s: %s", username or addr, exc)
        except Exception as exc:
            logging.exception("Unexpected error for %s: %s", username or addr, exc)
        finally:
            if username is not None and registered:
                self.cleanup_user(username)
            try:
                client_socket.close()
            except OSError:
                pass

    def handle_select(self, viewer: str, target: str, interval_ms: int) -> None:
        if not target:
            self.send_to(viewer, {"type": "select_deny", "reason": "Target cannot be empty"})
            return

        if viewer == target:
            self.send_to(viewer, {"type": "select_deny", "reason": "Cannot select yourself"})
            return

        interval_ms = max(100, min(interval_ms, 3000))
        stop_target = None
        cancelled_target = None
        target_session = None
        response_to_viewer = None
        start_existing_stream = False

        with self.lock:
            if viewer not in self.clients:
                return

            if target not in self.clients:
                response_to_viewer = {"type": "select_deny", "reason": "Target does not exist"}
            else:
                previous_target = self.viewer_to_target.get(viewer)
                if previous_target == target:
                    response_to_viewer = {"type": "select_ok", "target": target, "interval_ms": interval_ms}
                    start_existing_stream = True
                else:
                    pending = self.pending_selections.get(viewer)
                    if pending is not None and pending[0] == target:
                        self.pending_selections[viewer] = (target, interval_ms)
                        response_to_viewer = {"type": "select_pending", "target": target}
                    else:
                        if pending is not None:
                            cancelled_target = pending[0]
                            self.pending_selections.pop(viewer, None)

                        if previous_target:
                            viewers = self.target_to_viewers.get(previous_target)
                            if viewers is not None:
                                viewers.discard(viewer)
                                if not viewers:
                                    self.target_to_viewers.pop(previous_target, None)
                            self.viewer_to_target.pop(viewer, None)
                            stop_target = previous_target

                        self.pending_selections[viewer] = (target, interval_ms)
                        target_session = self.clients[target]
                        response_to_viewer = {"type": "select_pending", "target": target}

        if stop_target:
            self.send_to(stop_target, {"type": "stop_stream", "viewer": viewer, "reason": "viewer_changed_target"})

        if response_to_viewer is not None:
            self.send_to(viewer, response_to_viewer)
            if response_to_viewer.get("type") != "select_ok":
                if cancelled_target:
                    self.send_to(cancelled_target, {"type": "consent_cancel", "viewer": viewer})
                if target_session is not None:
                    self.safe_send(
                        target_session,
                        {"type": "consent_request", "viewer": viewer, "interval_ms": interval_ms},
                    )
                return

        if start_existing_stream:
            self.send_to(target, {"type": "start_stream", "viewer": viewer, "interval_ms": interval_ms})

        if start_existing_stream:
            logging.info("Viewer %s continued viewing target %s at %sms", viewer, target, interval_ms)

    def handle_consent_response(self, target: str, viewer: str, accepted: bool) -> None:
        with self.lock:
            pending = self.pending_selections.get(viewer)
            if pending is None or pending[0] != target:
                return

            self.pending_selections.pop(viewer, None)
            viewer_session = self.clients.get(viewer)
            target_session = self.clients.get(target)
            interval_ms = pending[1]

            if accepted and viewer_session is not None and target_session is not None:
                self.viewer_to_target[viewer] = target
                self.target_to_viewers.setdefault(target, set()).add(viewer)
            else:
                accepted = False

        if viewer_session is None:
            return

        if not accepted:
            self.safe_send(
                viewer_session,
                {"type": "select_deny", "reason": f"{target} declined the screen-sharing request"},
            )
            return

        self.safe_send(viewer_session, {"type": "select_ok", "target": target, "interval_ms": interval_ms})
        self.safe_send(
            target_session,
            {"type": "start_stream", "viewer": viewer, "interval_ms": interval_ms},
        )
        logging.info("Viewer %s received consent to view target %s", viewer, target)

    def handle_unselect(self, viewer: str) -> None:
        target = None
        pending_target = None
        with self.lock:
            target = self.viewer_to_target.pop(viewer, None)
            if target:
                viewers = self.target_to_viewers.get(target)
                if viewers is not None:
                    viewers.discard(viewer)
                    if not viewers:
                        self.target_to_viewers.pop(target, None)
            pending = self.pending_selections.pop(viewer, None)
            if pending:
                pending_target = pending[0]

        self.send_to(viewer, {"type": "unselect_ok", "target": target})

        if target:
            self.send_to(target, {"type": "stop_stream", "viewer": viewer, "reason": "viewer_stopped"})
            logging.info("Viewer %s stopped viewing %s", viewer, target)
        if pending_target:
            self.send_to(pending_target, {"type": "consent_cancel", "viewer": viewer})

    def handle_frame(self, source: str, header: dict, payload: bytes) -> None:
        viewer = str(header.get("to", "")).strip()
        if not viewer or not payload:
            return

        with self.lock:
            expected_target = self.viewer_to_target.get(viewer)
            viewer_session = self.clients.get(viewer)

        if expected_target != source or viewer_session is None:
            # Ignoram cadrele care nu respecta relatia viewer -> target validata de server.
            return

        forward_header = {
            "type": "frame",
            "source": source,
            "format": header.get("format", "png"),
            "width": int(header.get("width", 0)),
            "height": int(header.get("height", 0)),
            "timestamp": float(header.get("timestamp", time.time())),
            "sequence": int(header.get("sequence", 0)),
        }
        self.safe_send(viewer_session, forward_header, payload)

    def cleanup_user(self, username: str) -> None:
        sessions_to_notify: list[tuple[ClientSession, dict]] = []

        with self.lock:
            if username not in self.clients:
                return

            disconnected = self.clients.pop(username)

            for viewer, (pending_target, _) in list(self.pending_selections.items()):
                if viewer == username:
                    self.pending_selections.pop(viewer, None)
                    target_session = self.clients.get(pending_target)
                    if target_session:
                        sessions_to_notify.append(
                            (target_session, {"type": "consent_cancel", "viewer": username})
                        )
                elif pending_target == username:
                    self.pending_selections.pop(viewer, None)
                    viewer_session = self.clients.get(viewer)
                    if viewer_session:
                        sessions_to_notify.append(
                            (viewer_session, {"type": "select_deny", "reason": f"Target {username} disconnected"})
                        )

            target = self.viewer_to_target.pop(username, None)
            if target:
                viewers = self.target_to_viewers.get(target)
                if viewers:
                    viewers.discard(username)
                    if not viewers:
                        self.target_to_viewers.pop(target, None)
                target_session = self.clients.get(target)
                if target_session:
                    sessions_to_notify.append((target_session, {"type": "stop_stream", "viewer": username, "reason": "viewer_disconnected"}))

            viewers = self.target_to_viewers.pop(username, set())
            for viewer in viewers:
                if self.viewer_to_target.get(viewer) == username:
                    self.viewer_to_target.pop(viewer, None)
                viewer_session = self.clients.get(viewer)
                if viewer_session:
                    sessions_to_notify.append((viewer_session, {"type": "select_deny", "reason": f"Target {username} disconnected"}))

            for name, session in self.clients.items():
                if name != username:
                    sessions_to_notify.append((session, {"type": "user_leave", "name": username}))

        # Notificarile se trimit in afara lock-ului ca sa evitam blocari inutile.
        for session, msg in sessions_to_notify:
            self.safe_send(session, msg)

        try:
            disconnected.sock.close()
        except OSError:
            pass

        logging.info("Client disconnected: %s", username)

    def send_to(self, username: str, header: dict, payload: bytes = b"") -> None:
        with self.lock:
            session = self.clients.get(username)
        if session is None:
            return
        self.safe_send(session, header, payload)

    @staticmethod
    def safe_send(session: ClientSession, header: dict, payload: bytes = b"") -> None:
        try:
            session.send(header, payload)
        except OSError:
            pass


if __name__ == "__main__":
    RemoteDesktopServer().start()