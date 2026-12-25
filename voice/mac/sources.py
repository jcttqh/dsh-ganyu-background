"""Single-user Unix socket for Harness and a live, explicitly bound Codex file."""
from collections import deque
import json
import os
from pathlib import Path
import socket
import stat
import threading
import time

HOME = Path.home() / ".ganyu"
LIMIT = 512 * 1024


def private_home():
    HOME.mkdir(mode=0o700, exist_ok=True)
    info = HOME.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("Invalid local voice directory")
    HOME.chmod(0o700)
    return HOME


def limited(kind, turn, content=""):
    if kind not in ("Stop", "UserPromptSubmit", "Interrupt"):
        return None
    if not isinstance(turn, str) or not 1 <= len(turn) <= 128:
        return None
    if kind == "Stop" and (not isinstance(content, str) or not content.strip()):
        return None
    return kind, turn, content[:32768] if kind == "Stop" else ""


def parse_codex(line):
    if len(line) > LIMIT or b'"event_msg"' not in line[:256]:
        return None
    try:
        row = json.loads(line)
        if row.get("type") != "event_msg":
            return None
        p = row.get("payload") or {}
        turn = p.get("turn_id")
        if p.get("root_turn_id") and p["root_turn_id"] != turn:
            return None
        kind = {"task_started": "UserPromptSubmit", "task_complete": "Stop",
                "turn_aborted": "Interrupt"}.get(p.get("type"))
        return limited(kind, turn, p.get("last_agent_message"))
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


class Tail:
    """Never choose a conversation by guessing from recent file activity."""
    def __init__(self, file, receive):
        self.path = Path(file).expanduser().resolve(strict=True)
        if self.path.suffix != ".jsonl" or not self.path.name.startswith("rollout-") or not self.path.is_file():
            raise ValueError("Select one Codex rollout JSONL")
        self.receive = receive
        self.end = threading.Event()
        self.ready = False
        self.initial = self.path.stat().st_size
        self.thread = threading.Thread(target=self._loop, name="codex-tail", daemon=True)
        self.thread.start()

    def _loop(self):
        offset = self.initial
        inode = None
        while not self.end.is_set():
            try:
                with self.path.open("rb") as file:
                    meta = os.fstat(file.fileno())
                    if (inode is not None and meta.st_ino != inode) or offset > meta.st_size:
                        offset = meta.st_size
                    inode = meta.st_ino
                    file.seek(offset)
                    self.ready = True
                    buf, skip = b"", False
                    while not self.end.is_set():
                        piece = file.readline(LIMIT + 1)
                        if not piece:
                            meta = self.path.stat()
                            if meta.st_ino != inode or meta.st_size < file.tell():
                                break
                            self.end.wait(.05)
                            continue
                        if not skip:
                            buf += piece
                            if len(buf) > LIMIT:
                                skip, buf = True, b""
                        if piece.endswith(b"\n"):
                            event = parse_codex(buf) if not skip else None
                            if event and not self.end.is_set():
                                self.receive(event)
                            buf, skip, offset = b"", False, file.tell()
            except OSError:
                self.ready = False
                self.end.wait(1)

    def close(self):
        self.end.set()
        self.thread.join(.3)


class Harness:
    """One owner. The socket carries requests in, and bounded animation frames out."""
    def __init__(self, path=None):
        self.path = Path(path) if path else private_home() / "voice.sock"
        self.lock = threading.Lock()
        self.inbox = deque(maxlen=48)
        self.epoch = self.focus = 0
        self.connected = False
        self.latest = None
        self.end = threading.Event()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # The application acquires a per-user lock before calling this constructor.
        if self.path.exists() and stat.S_ISSOCK(self.path.lstat().st_mode):
            self.path.unlink()
        self.server.bind(str(self.path))
        if os.name == "posix":
            self.path.chmod(0o600)
        self.server.listen(2)
        self.server.settimeout(.3)
        self.thread = threading.Thread(target=self._serve, name="ganyu-harness", daemon=True)
        self.thread.start()

    def _focus(self, active):
        self.epoch += 1
        self.focus = self.epoch if active else 0
        self.inbox.clear()
        self.latest = None

    def _packet(self, line):
        data = json.loads(line)
        if not isinstance(data, dict):
            return
        with self.lock:
            if data.get("type") == "Focus":
                self._focus(data.get("active") is True)
            elif self.focus:
                event = limited(data.get("type"), data.get("turn"), data.get("text"))
                if event:
                    self.inbox.append(event)

    def _serve(self):
        while not self.end.is_set():
            try:
                peer, _ = self.server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                with peer:
                    peer.settimeout(.02)
                    self.connected = True
                    buf = b""
                    while not self.end.is_set():
                        try:
                            b = peer.recv(16384)
                            if not b:
                                break
                            rows = (buf + b).split(b"\n")
                            buf = rows.pop()
                            if len(buf) > 202500:
                                break
                            for row in rows:
                                if row and len(row) <= 202500:
                                    self._packet(row)
                        except TimeoutError:
                            pass
                        with self.lock:
                            frame, self.latest = self.latest, None
                        if frame is not None:
                            peer.sendall(json.dumps(frame, ensure_ascii=True, allow_nan=False).encode("ascii")+b"\n")
            except (OSError, TypeError, ValueError, RecursionError):
                pass
            finally:
                with self.lock:
                    self.connected = False
                    self._focus(False)

    def take(self):
        with self.lock:
            out = list(self.inbox)
            self.inbox.clear()
            return self.focus, out

    def publish(self, focus, pose):
        with self.lock:
            if focus and self.focus == focus:
                self.latest = pose

    def close(self):
        self.end.set()
        self.server.close()
        self.thread.join(.5)
        if self.path.exists() and stat.S_ISSOCK(self.path.lstat().st_mode):
            self.path.unlink(missing_ok=True)
