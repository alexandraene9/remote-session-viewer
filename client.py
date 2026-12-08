import io
import os
import socket
import threading
import time
import tkinter as tk
from queue import Empty, Queue
from tkinter import messagebox, scrolledtext, ttk

import mss
from PIL import Image, ImageTk

from config import (
    DEFAULT_UPDATE_INTERVAL_MS,
    FRAME_FORMAT,
    MAX_FRAME_SIZE,
    MAX_UPDATE_INTERVAL_MS,
    MAX_USERNAME_LENGTH,
    MIN_UPDATE_INTERVAL_MS,
    SAVE_DIR,
    SERVER_CONNECT_HOST,
    SERVER_PORT,
)
from protocol import recv_packet, send_packet


class RemoteDesktopClient:
    def __init__(self) -> None:
        self.sock = None
        self.send_lock = threading.Lock()
        self.connected = False
        self.username = ""

        self.users: set[str] = set()
        self.shared_viewers: set[str] = set()
        self.current_target = None
        self.last_photo = None
        self.ui_events: Queue[tuple] = Queue()

        self.stream_workers: dict[str, tuple[threading.Event, threading.Thread]] = {}
        self.frame_counter = 0

        self.screenshot_dir = SAVE_DIR
        os.makedirs(self.screenshot_dir, exist_ok=True)

        self.root = tk.Tk()
        self.root.title("Remote Session Viewer - Retele")
        self.root.geometry("1240x820")
        self.root.minsize(980, 680)
        self.root.configure(bg="#0f172a")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.interval_var = tk.IntVar(value=DEFAULT_UPDATE_INTERVAL_MS)
        self.status_var = tk.StringVar(value="Neconectat")
        self.preview_var = tk.StringVar(value="Niciun flux activ")

        self.configure_style()
        self.build_ui()
        # Tkinter trebuie actualizat doar din thread-ul principal.
        self.root.after(50, self.process_ui_events)
        self.log("Client pornit. Introdu un nume unic si apasa Connect.")

    def enqueue_ui(self, callback, *args) -> None:
        self.ui_events.put((callback, args))

    def process_ui_events(self) -> None:
        # Preluam evenimentele din thread-uri de retea/captura si le executam in UI thread.
        while True:
            try:
                callback, args = self.ui_events.get_nowait()
            except Empty:
                break
            callback(*args)
        self.root.after(50, self.process_ui_events)

    def configure_style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Panel.TFrame", background="#111827")
        style.configure("Card.TFrame", background="#1f2937")
        style.configure("Title.TLabel", background="#111827", foreground="#f8fafc", font=("Segoe UI Semibold", 16))
        style.configure("Subtitle.TLabel", background="#1f2937", foreground="#cbd5e1", font=("Segoe UI", 10))
        style.configure("Primary.TButton", font=("Segoe UI Semibold", 10))

    def build_ui(self) -> None:
        root_frame = ttk.Frame(self.root, style="Panel.TFrame", padding=14)
        root_frame.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(root_frame, style="Panel.TFrame")
        header.pack(fill=tk.X)
        ttk.Label(header, text="Vizualizare sesiune la distanta", style="Title.TLabel").pack(anchor="w")

        top_card = ttk.Frame(root_frame, style="Card.TFrame", padding=12)
        top_card.pack(fill=tk.X, pady=(0, 12))

        ttk.Label(top_card, text="Nume utilizator", style="Subtitle.TLabel").grid(row=0, column=0, sticky="w")
        self.name_entry = ttk.Entry(top_card, width=24)
        self.name_entry.grid(row=1, column=0, padx=(0, 10), pady=(4, 0), sticky="w")

        self.connect_btn = ttk.Button(top_card, text="Connect", style="Primary.TButton", command=self.connect)
        self.connect_btn.grid(row=1, column=1, padx=(0, 6), pady=(4, 0), sticky="w")

        self.disconnect_btn = ttk.Button(top_card, text="Disconnect", command=self.disconnect, state=tk.DISABLED)
        self.disconnect_btn.grid(row=1, column=2, pady=(4, 0), sticky="w")

        ttk.Label(top_card, text="Interval update (ms)", style="Subtitle.TLabel").grid(row=0, column=3, sticky="w", padx=(16, 0))
        self.interval_spin = ttk.Spinbox(
            top_card,
            from_=MIN_UPDATE_INTERVAL_MS,
            to=MAX_UPDATE_INTERVAL_MS,
            textvariable=self.interval_var,
            width=8,
            increment=100,
        )
        self.interval_spin.grid(row=1, column=3, padx=(16, 0), pady=(4, 0), sticky="w")

        ttk.Label(top_card, text="Status", style="Subtitle.TLabel").grid(row=0, column=4, sticky="w", padx=(16, 0))
        ttk.Label(top_card, textvariable=self.status_var, style="Subtitle.TLabel").grid(row=1, column=4, padx=(16, 0), pady=(4, 0), sticky="w")

        body = ttk.Frame(root_frame, style="Panel.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left_card = ttk.Frame(body, style="Card.TFrame", padding=12)
        left_card.grid(row=0, column=0, sticky="ns", padx=(0, 12))

        ttk.Label(left_card, text="Utilizatori conectati", style="Subtitle.TLabel").pack(anchor="w")
        self.user_list = tk.Listbox(
            left_card,
            width=32,
            height=24,
            bg="#0b1220",
            fg="#e2e8f0",
            selectbackground="#1d4ed8",
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        self.user_list.pack(fill=tk.Y, pady=(8, 8))

        self.select_btn = ttk.Button(left_card, text="Selecteaza utilizator", command=self.select_target, state=tk.DISABLED)
        self.select_btn.pack(fill=tk.X, pady=(0, 6))
        self.stop_btn = ttk.Button(left_card, text="Stop vizualizare", command=self.stop_viewing, state=tk.DISABLED)
        self.stop_btn.pack(fill=tk.X)

        right_side = ttk.Frame(body, style="Panel.TFrame")
        right_side.grid(row=0, column=1, sticky="nsew")
        right_side.rowconfigure(0, weight=3)
        right_side.rowconfigure(1, weight=2)
        right_side.columnconfigure(0, weight=1)

        preview_card = ttk.Frame(right_side, style="Card.TFrame", padding=12)
        preview_card.grid(row=0, column=0, sticky="nsew")
        preview_card.rowconfigure(1, weight=1)

        ttk.Label(preview_card, text="Preview sesiune", style="Subtitle.TLabel").grid(row=0, column=0, sticky="w")
        self.preview_label = ttk.Label(preview_card, text="Astept selectarea unui utilizator", anchor="center")
        self.preview_label.grid(row=1, column=0, sticky="nsew", pady=(8, 8))
        ttk.Label(preview_card, textvariable=self.preview_var, style="Subtitle.TLabel").grid(row=2, column=0, sticky="w")

        log_card = ttk.Frame(right_side, style="Card.TFrame", padding=12)
        log_card.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        log_card.rowconfigure(1, weight=1)
        log_card.columnconfigure(0, weight=1)

        ttk.Label(log_card, text="Jurnal activitate", style="Subtitle.TLabel").grid(row=0, column=0, sticky="w")
        self.log_text = scrolledtext.ScrolledText(
            log_card,
            wrap=tk.WORD,
            bg="#0b1220",
            fg="#e2e8f0",
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        self.log_text.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.log_text.configure(state=tk.DISABLED)

    def log(self, message: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.enqueue_ui(self.log, message)
            return

        timestamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"[{timestamp}] {message}\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def connect(self) -> None:
        if self.connected:
            return

        name = self.name_entry.get().strip()
        if not name:
            messagebox.showwarning("Nume invalid", "Introdu un nume de utilizator.")
            return
        if len(name) > MAX_USERNAME_LENGTH:
            messagebox.showwarning(
                "Nume invalid",
                f"Numele poate avea maximum {MAX_USERNAME_LENGTH} de caractere.",
            )
            return

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.connect((SERVER_CONNECT_HOST, SERVER_PORT))
            send_packet(sock, {"type": "connect", "name": name})

            response, _ = recv_packet(sock)
            if response.get("type") != "connect_ok":
                reason = response.get("reason", "Conectare refuzata")
                sock.close()
                messagebox.showerror("Conectare refuzata", reason)
                self.log(f"Conectare refuzata pentru {name}: {reason}")
                return

            user_list_msg, _ = recv_packet(sock)
            if user_list_msg.get("type") != "user_list":
                sock.close()
                raise ConnectionError("Serverul nu a trimis lista utilizatorilor")

            self.sock = sock
            self.connected = True
            self.username = name

            self.users = set(user_list_msg.get("users", []))
            self.refresh_user_list()

            self.connect_btn.configure(state=tk.DISABLED)
            self.disconnect_btn.configure(state=tk.NORMAL)
            self.select_btn.configure(state=tk.NORMAL)
            self.name_entry.configure(state=tk.DISABLED)
            self.update_connection_status()
            self.log(f"Conectat la server ca {self.username}. Utilizatori curenti: {sorted(self.users)}")

            threading.Thread(target=self.receive_loop, daemon=True).start()

        except Exception as exc:
            messagebox.showerror("Eroare conectare", str(exc))
            self.log(f"Eroare la conectare: {exc}")

    def disconnect(self) -> None:
        if not self.connected:
            return

        self.log("Se inchide conexiunea...")
        self.stop_all_stream_workers()

        if self.sock is not None:
            try:
                self.send({"type": "disconnect"})
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass

        self.sock = None
        self.connected = False
        self.username = ""
        self.current_target = None
        self.shared_viewers.clear()
        self.users.clear()
        self.refresh_user_list()

        self.connect_btn.configure(state=tk.NORMAL)
        self.disconnect_btn.configure(state=tk.DISABLED)
        self.select_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.DISABLED)
        self.name_entry.configure(state=tk.NORMAL)
        self.status_var.set("Neconectat")
        self.preview_var.set("Niciun flux activ")
        self.preview_label.configure(image="", text="Astept selectarea unui utilizator")

    def receive_loop(self) -> None:
        try:
            while self.connected and self.sock is not None:
                header, payload = recv_packet(self.sock)
                msg_type = header.get("type")

                if msg_type == "user_join":
                    self.enqueue_ui(self.handle_user_join, str(header.get("name", "")))
                elif msg_type == "user_leave":
                    self.enqueue_ui(self.handle_user_leave, str(header.get("name", "")))
                elif msg_type == "select_ok":
                    self.enqueue_ui(self.handle_select_ok, str(header.get("target", "")))
                elif msg_type == "select_deny":
                    self.enqueue_ui(self.handle_select_deny, str(header.get("reason", "Selectare refuzata")))
                elif msg_type == "select_pending":
                    self.enqueue_ui(self.log, f"Se asteapta acordul utilizatorului {header.get('target', '?')}.")
                elif msg_type == "unselect_ok":
                    self.enqueue_ui(self.handle_unselect_ok)
                elif msg_type == "consent_request":
                    viewer = str(header.get("viewer", ""))
                    self.enqueue_ui(self.request_stream_consent, viewer)
                elif msg_type == "consent_cancel":
                    self.enqueue_ui(self.log, f"Cererea de vizualizare pentru {header.get('viewer', '?')} a fost anulata.")
                elif msg_type == "start_stream":
                    viewer = str(header.get("viewer", ""))
                    interval_ms = int(header.get("interval_ms", DEFAULT_UPDATE_INTERVAL_MS))
                    self.enqueue_ui(self.start_stream_worker, viewer, interval_ms)
                elif msg_type == "stop_stream":
                    viewer = str(header.get("viewer", ""))
                    self.enqueue_ui(self.stop_stream_worker, viewer)
                elif msg_type == "frame":
                    source = str(header.get("source", ""))
                    if source == self.current_target:
                        # Randam doar cadrele care apartin targetului selectat in acel moment.
                        self.enqueue_ui(self.render_frame, header, payload)
                elif msg_type == "error":
                    self.enqueue_ui(self.log, f"Eroare server: {header.get('reason', 'fara detalii')}")
        except (ConnectionError, OSError):
            pass
        finally:
            if self.connected:
                self.enqueue_ui(self.handle_unexpected_disconnect)

    def handle_select_ok(self, target: str) -> None:
        self.current_target = target
        self.stop_btn.configure(state=tk.NORMAL)
        self.preview_var.set(f"Vizualizezi: {target}")
        self.log(f"Selectare confirmata: {target}")

    def handle_select_deny(self, reason: str) -> None:
        self.log(f"Selectare refuzata: {reason}")
        messagebox.showinfo("Selectare refuzata", reason)

    def request_stream_consent(self, viewer: str) -> None:
        if not self.connected or not viewer:
            return

        accepted = messagebox.askyesno(
            "Cerere de partajare a ecranului",
            f"{viewer} solicita sa iti vizualizeze ecranul.\n\nPermiti capturarea si transmiterea ecranului?",
        )
        if not self.connected:
            return

        try:
            self.send({"type": "consent_response", "viewer": viewer, "accepted": accepted})
        except OSError as exc:
            self.log(f"Nu s-a putut trimite raspunsul la cererea de vizualizare: {exc}")
            return

        self.log(
            f"Ai acceptat cererea de vizualizare a lui {viewer}."
            if accepted
            else f"Ai refuzat cererea de vizualizare a lui {viewer}."
        )

    def handle_unselect_ok(self) -> None:
        self.current_target = None
        self.stop_btn.configure(state=tk.DISABLED)
        self.preview_var.set("Niciun flux activ")
        self.log("Vizualizarea a fost oprita.")

    def handle_user_join(self, username: str) -> None:
        if not username:
            return
        self.users.add(username)
        self.refresh_user_list()
        self.log(f"Join: {username}")

    def handle_user_leave(self, username: str) -> None:
        if not username:
            return
        self.users.discard(username)
        self.refresh_user_list()
        self.log(f"Leave: {username}")
        if self.current_target == username:
            self.current_target = None
            self.stop_btn.configure(state=tk.DISABLED)
            self.preview_var.set("Target deconectat")
            self.preview_label.configure(image="", text="Utilizatorul selectat s-a deconectat")

    def handle_unexpected_disconnect(self) -> None:
        if self.connected:
            self.log("Conexiune inchisa neasteptat de server.")
            messagebox.showwarning("Conexiune pierduta", "Serverul a inchis conexiunea.")
            self.disconnect()

    def refresh_user_list(self) -> None:
        self.user_list.delete(0, tk.END)
        for user in sorted(self.users):
            self.user_list.insert(tk.END, user)

    def update_connection_status(self) -> None:
        if not self.connected:
            self.status_var.set("Neconectat")
            return

        status = f"Conectat ca {self.username}"
        if self.shared_viewers:
            status += " | Partajezi ecranul cu: " + ", ".join(sorted(self.shared_viewers))
        self.status_var.set(status)

    def select_target(self) -> None:
        if not self.connected:
            return

        selection = self.user_list.curselection()
        if not selection:
            messagebox.showinfo("Selectare", "Alege un utilizator din lista.")
            return

        target = self.user_list.get(selection[0])
        if target == self.username:
            messagebox.showinfo("Selectare invalida", "Nu te poti selecta pe tine insuti.")
            return

        interval_ms = max(MIN_UPDATE_INTERVAL_MS, min(MAX_UPDATE_INTERVAL_MS, int(self.interval_var.get())))
        self.interval_var.set(interval_ms)

        self.send({"type": "select", "target": target, "interval_ms": interval_ms})
        self.log(f"Cerere selectare pentru {target} la {interval_ms} ms")

    def stop_viewing(self) -> None:
        if not self.connected:
            return
        self.send({"type": "unselect"})

    def start_stream_worker(self, viewer: str, interval_ms: int) -> None:
        if not viewer:
            return

        self.stop_stream_worker(viewer)
        self.shared_viewers.add(viewer)
        self.update_connection_status()

        stop_event = threading.Event()
        thread = threading.Thread(target=self.stream_frames_to_viewer, args=(viewer, interval_ms, stop_event), daemon=True)
        self.stream_workers[viewer] = (stop_event, thread)
        thread.start()
        self.log(f"Pornit stream catre {viewer} la {interval_ms} ms")

    def stop_stream_worker(self, viewer: str) -> None:
        worker = self.stream_workers.pop(viewer, None)
        if worker is not None:
            stop_event, _ = worker
            stop_event.set()
            self.log(f"Oprit stream catre {viewer}")
        if viewer in self.shared_viewers:
            self.shared_viewers.discard(viewer)
            self.update_connection_status()

    def handle_stream_worker_finished(self, viewer: str) -> None:
        if viewer not in self.stream_workers and viewer in self.shared_viewers:
            self.shared_viewers.discard(viewer)
            self.update_connection_status()

    def stop_all_stream_workers(self) -> None:
        for viewer in list(self.stream_workers.keys()):
            self.stop_stream_worker(viewer)

    def stream_frames_to_viewer(self, viewer: str, interval_ms: int, stop_event: threading.Event) -> None:
        interval_sec = max(MIN_UPDATE_INTERVAL_MS, min(MAX_UPDATE_INTERVAL_MS, interval_ms)) / 1000.0
        sequence = 0

        try:
            with mss.mss() as sct:
                monitor = sct.monitors[1]
                while self.connected and not stop_event.is_set():
                    # Captura ecran local si trimitere periodica catre viewer prin server.
                    shot = sct.grab(monitor)
                    frame = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    frame.thumbnail(MAX_FRAME_SIZE)

                    buffer = io.BytesIO()
                    frame.save(buffer, format=FRAME_FORMAT)
                    payload = buffer.getvalue()

                    sequence += 1
                    self.send(
                        {
                            "type": "frame",
                            "to": viewer,
                            "format": FRAME_FORMAT.lower(),
                            "width": frame.width,
                            "height": frame.height,
                            "timestamp": time.time(),
                            "sequence": sequence,
                        },
                        payload,
                    )

                    stop_event.wait(interval_sec)

        except Exception as exc:
            self.log(f"Eroare stream catre {viewer}: {exc}")
        finally:
            worker = self.stream_workers.get(viewer)
            if worker is not None and worker[0] is stop_event:
                self.stream_workers.pop(viewer, None)
                self.enqueue_ui(self.handle_stream_worker_finished, viewer)

    def render_frame(self, header: dict, payload: bytes) -> None:
        try:
            image = Image.open(io.BytesIO(payload))
            image.thumbnail((850, 520))
            photo = ImageTk.PhotoImage(image)
            self.last_photo = photo

            self.preview_label.configure(image=photo, text="")

            self.frame_counter += 1
            source = header.get("source", "?")
            timestamp = float(header.get("timestamp", time.time()))
            frame_time = time.strftime("%H:%M:%S", time.localtime(timestamp))
            self.preview_var.set(
                f"Target: {source} | Cadru: {self.frame_counter} | {image.width}x{image.height} | {len(payload)} bytes | {frame_time}"
            )

            filename = os.path.join(self.screenshot_dir, f"frame_{source}_{self.frame_counter:04d}.png")
            image.save(filename)

        except Exception as exc:
            self.log(f"Cadru invalid primit: {exc}")

    def send(self, header: dict, payload: bytes = b"") -> None:
        if not self.connected or self.sock is None:
            return
        with self.send_lock:
            send_packet(self.sock, header, payload)

    def on_close(self) -> None:
        try:
            self.disconnect()
        finally:
            self.root.destroy()


if __name__ == "__main__":
    app = RemoteDesktopClient()
    app.root.mainloop()