"""Controller and event protocol tests with private, synthetic fixtures only."""
from collections import deque
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controller import Controller
from sources import Harness, LIMIT, LocalEvents, Tail, limited, parse_codex


def wait_for(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out awaiting synthetic event")
        time.sleep(0.005)


def line(kind, turn, text="", root=None):
    payload = dict(type=kind, turn_id=turn, root_turn_id=root or turn, last_agent_message=text)
    return (json.dumps(dict(type="event_msg", payload=payload), ensure_ascii=False) + "\n").encode()


class MemoryLink(Harness):
    """Use Harness parsing, epochs and frame handling without opening a socket."""
    def __init__(self):
        self.lock = threading.Lock()
        self.inbox = deque(maxlen=48)
        self.epoch = self.focus = 0
        self.latest = None
        self.closed = False

    def send(self, kind, **data):
        self._packet(json.dumps(dict(type=kind, **data)).encode())

    def close(self):
        self.closed = True


class MemoryAudio:
    """Hold simulated audio on the playback clock until explicitly drained."""
    def __init__(self):
        self.generation = 0
        self.chunks = []
        self.finished = []
        self.closed = self.fail = False
        self.stop()

    def begin(self):
        if self.fail:
            raise RuntimeError("fixture device")
        self.stop()
        self.generation += 1
        self.done = False
        return self.generation

    def stop(self):
        self.question = self.playing = False
        self.done = True
        self.first_ms = -1

    def push(self, samples, question=False, *, generation):
        if generation != self.generation or self.done:
            return False
        self.chunks.append((generation, samples))
        self.playing = True
        self.question = question
        self.first_ms = 42
        return True

    def finish(self, *, generation):
        if generation == self.generation and not self.playing:
            self.done = True
        self.finished.append(generation)

    def pose(self):
        return dict(mouth=.65, form=-.2, playing=self.playing, question=self.question,
                    firstMs=self.first_ms, done=self.done, underruns=0)

    def close(self):
        self.stop()
        self.closed = True


class MemoryEngine:
    name = "fixture"

    def __init__(self):
        self.started = threading.Event()
        self.resume = threading.Event()
        self.cancelled = threading.Event()
        self.calls = []
        self.callbacks = []
        self.warmed = False
        self.delay = self.fail = False

    def synth(self, phrase, emit, cancelled):
        if not self.warmed:
            self.warmed = True
            return
        self.calls.append(phrase)
        self.callbacks.append(emit)
        if self.delay:
            self.delay = False
            self.started.set()
            self.resume.wait(3)
            if cancelled():
                self.cancelled.set()
        if self.fail:
            raise RuntimeError("unpublished engine detail")
        # Intentionally emit even on cancellation to probe the worker guard.
        emit((len(self.calls),))


class ControllerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.audio = MemoryAudio()
        self.link = MemoryLink()
        self.engine = MemoryEngine()
        self.c = Controller(device="fixture", audio=self.audio, harness=self.link,
                            factory=lambda _: self.engine, directory=self.root)
        self.addCleanup(self.c.close)
        self.addCleanup(self.engine.resume.set)
        self.c.set_muted(False)
        self.c.set_meter(False)
        wait_for(lambda: self.c.ready)

    def test_background_playback_and_visual_focus(self):
        c, link = self.c, self.link
        c.local.append(("Stop", "a", "后台。"))
        c.tick("none")
        wait_for(lambda: self.audio.finished == [1])
        c.local.append(("Stop", "a", "重复。"))
        link.send("Focus", active=True)
        for owner in ["codex", "harness", "none", "codex", "none"]:
            self.assertEqual(c.tick(owner)["mode"], "speaking")
            self.assertIn("Codex 朗读中", c.status())
            self.assertEqual(c.reading, ("codex", "a"))
            self.assertEqual(self.audio.generation, 1)
        link.send("Stop", turn="a", text="你好，今天好吗？")
        c.tick("codex")
        wait_for(lambda: self.audio.finished == [1, 2])
        frame = c.tick("harness")
        first_view = c.view
        self.assertEqual(frame["mode"], "speaking")
        self.assertEqual(frame["mood"], "warm")
        self.assertEqual(frame["mouth"], .65)
        self.assertTrue(frame["question"])
        self.assertEqual(c.played, 2)
        self.assertEqual(c.first, 42)
        self.assertNotIn("text", link.latest)
        self.assertNotIn("turn", link.latest)
        link.send("Stop", turn="a", text="重复。")
        for owner in ["codex", "none", "harness"]:
            c.tick(owner)
            self.assertEqual(self.audio.generation, 2)
            self.assertIn("Harness 朗读中", c.status())
        link.send("Focus", active=True)
        self.assertEqual(c.tick("harness")["mouth"], 0)
        self.assertNotEqual(first_view, c.view)
        self.assertTrue(self.audio.done)
        link.send("Focus", active=False)
        link.send("Stop", turn="b", text="未绑定。")
        c.tick("harness")
        self.assertEqual(c.view, 0)
        self.assertEqual(self.engine.calls, ["后台。", "你好，今天好吗？"])

    def test_controls_only_cancel_their_source(self):
        c, link = self.c, self.link
        link.send("Focus", active=True)
        c.local.append(("Stop", "a", "甲。"))
        c.tick("harness")
        wait_for(lambda: self.audio.playing)
        link.send("UserPromptSubmit", turn="q")
        link.send("Interrupt", turn="q")
        link.send("Stop", turn="filtered", text="~~~\ncode\n~~~")
        link.send("Stop", turn="blank", text="   ")
        self.assertEqual(c.tick("none")["mode"], "speaking")
        self.assertEqual(c.reading, ("codex", "a"))
        link.send("Focus", active=False)
        c.tick("none")
        link.send("Focus", active=True)
        link.send("UserPromptSubmit", turn="b")
        c.tick("harness")
        self.assertEqual(c.reading, ("codex", "a"))
        link.send("Stop", turn="b", text="乙。")
        c.tick("none")
        wait_for(lambda: self.audio.playing)
        c.local.extend([("UserPromptSubmit", "c", ""), ("Interrupt", "c", ""),
                        ("Stop", "d", ""), ("Stop", "e", "<think>ignore</think>")])
        self.assertEqual(c.tick("codex")["mode"], "speaking")
        self.assertEqual(c.reading, ("harness", "b"))
        # Rebinding Codex from its own UI must not stop Harness.
        path = self.root / "rollout-rebind.jsonl"
        path.touch()
        self.assertTrue(c.bind(path))
        self.assertTrue(self.audio.playing)
        link.send("UserPromptSubmit", turn="f")
        self.assertEqual(c.tick("none")["mode"], "thinking")
        self.assertTrue(self.audio.done)
        link.send("Stop", turn="f", text="丙。")
        c.tick("codex")
        wait_for(lambda: self.audio.playing)
        link.send("Interrupt", turn="f")
        c.tick("none")
        self.assertTrue(self.audio.done)
        self.assertEqual(self.engine.calls, ["甲。", "乙。", "丙。"])

    def test_parallel_pending_turns_and_no_replay(self):
        c, link = self.c, self.link
        link.send("Focus", active=True)
        link.send("UserPromptSubmit", turn="1")
        c.local.append(("UserPromptSubmit", "1", ""))
        c.tick("none")
        link.send("Stop", turn="1", text="第一句。")
        c.tick("codex")
        wait_for(lambda: self.audio.finished == [1])
        self.assertEqual(c.reading, ("harness", "1"))
        c.local.append(("Stop", "1", "第二句。"))
        c.tick("harness")
        wait_for(lambda: self.audio.finished == [1, 2])
        link.send("Stop", turn="1", text="重复。")
        link.send("Interrupt", turn="1")
        c.tick("none")
        self.assertEqual(c.reading, ("codex", "1"))
        self.assertEqual(self.engine.calls, ["第一句。", "第二句。"])

    def test_same_tick_order_both_directions(self):
        c, link = self.c, self.link
        link.send("Focus", active=True)
        # A late Codex event must win even if the UI drains the socket first.
        link.send("Stop", turn="h1", text="甲。")
        c.local.append(("Stop", "c1", "乙。"))
        c.tick("harness")
        self.assertEqual(c.reading, ("codex", "c1"))
        wait_for(lambda: self.audio.playing)
        # And the inverse order, without any foreground window.
        c.local.append(("Stop", "c2", "丙。"))
        link.send("Stop", turn="h2", text="丁。")
        c.tick("none")
        self.assertEqual(c.reading, ("harness", "h2"))
        wait_for(lambda: self.audio.playing)
        self.assertEqual(self.engine.calls[-1], "丁。")
        link.send("Focus", active=False)
        c.tick("codex")
        self.assertIsNone(c.reading)
        self.assertTrue(self.audio.done)

    def test_switch_during_generation(self):
        c = self.c
        self.engine.delay = True
        c.local.append(("Stop", "same", "之前的内容。"))
        c.tick("codex")
        self.assertTrue(self.engine.started.wait(2))
        self.link.send("Focus", active=True)
        for owner in ("none", "harness", "codex"):
            c.tick(owner)
            self.assertEqual(c.reading, ("codex", "same"))
        self.link.send("Stop", turn="same", text="新的内容。")
        c.tick("harness")
        self.engine.resume.set()
        wait_for(lambda: self.audio.finished == [2])
        self.assertTrue(self.engine.cancelled.is_set())
        self.engine.callbacks[0]((99,))
        self.assertEqual(self.audio.chunks, [(2, (2,))])
        self.assertEqual(c.tick("harness")["mode"], "speaking")
        self.assertEqual(c.tick("none")["mode"], "speaking")
        self.assertFalse(self.audio.done)
        c.tick("harness")
        self.assertEqual(self.audio.generation, 2)

    def test_interrupt_new_turn_and_done(self):
        c = self.c
        c.local.extend([("UserPromptSubmit", "a", ""), ("Stop", "a", "正在播放。")])
        c.tick("codex")
        wait_for(lambda: self.audio.playing)
        c.local.append(("UserPromptSubmit", "b", ""))
        self.assertEqual(c.tick("codex")["mode"], "thinking")
        self.assertTrue(self.audio.done)
        c.local.extend([("Stop", "a", "重复。"), ("Interrupt", "b", ""), ("Stop", "b", "已取消。")])
        self.assertEqual(c.tick("codex")["mode"], "idle")
        self.assertEqual(self.audio.generation, 1)
        c.local.append(("Stop", "c", "完成了。"))
        c.tick("codex")
        wait_for(lambda: 2 in self.audio.finished)
        self.assertEqual(c.tick("codex")["mode"], "speaking")
        self.audio.playing = False
        self.audio.done = True
        self.assertEqual(c.tick("codex")["mode"], "done")
        c.since -= 2
        self.assertEqual(c.tick("codex")["mode"], "idle")

    def test_mute_preview_and_output_error(self):
        c = self.c
        c.tick("none")
        c.set_muted(True)
        c.preview()
        c.tick("codex")
        c.local.append(("Stop", "muted", "静音。"))
        c.tick("codex")
        c.set_muted(False)
        c.tick("codex")
        self.assertEqual(self.audio.generation, 0)
        self.audio.fail = True
        c.preview()
        self.assertIn("音频输出", c.status())
        self.audio.fail = False
        c.preview()
        wait_for(lambda: self.audio.playing)
        c.set_muted(True)
        self.assertTrue(self.audio.done)
        self.assertTrue(json.loads(c.config.read_text("utf-8"))["muted"])
        c.close()
        self.assertFalse(c.worker.is_alive())
        self.assertTrue(self.audio.closed and self.link.closed)

    def test_first_start_upgrade_and_explicit_opt_in(self):
        folder = self.root / "migrated"
        folder.mkdir()
        def launch():
            return Controller(audio=MemoryAudio(), harness=MemoryLink(),
                              factory=lambda _: MemoryEngine(), directory=folder)
        for old in (None, {"muted": False, "meter": False}):
            if old:
                (folder / "preferences.json").write_text(json.dumps(old), encoding="utf-8")
            c = launch()
            try:
                self.assertTrue(c.muted)
                c.local.append(("Stop", "a", "静音。"))
                c.tick("none")
                self.assertEqual(c.audio.generation, 0)
                if old:
                    self.assertFalse(c.meter_enabled)
                    c.set_muted(False)
            finally:
                c.close()
        c = launch()
        try:
            self.assertFalse(c.muted)
        finally:
            c.close()

    def test_invalid_pcm_mutes_both_sources(self):
        def reject(*args, **kwargs):
            raise ValueError("invalid PCM")
        self.audio.push = reject
        c = self.c
        c.local.append(("Stop", "a", "测试。"))
        c.tick("codex")
        self.assertTrue(c.audio_fault.wait(2))
        self.link.send("Focus", active=True)
        self.link.send("Stop", turn="b", text="第二条。")
        self.assertEqual(c.tick("harness")["mouth"], 0)
        self.assertTrue(c.muted)
        self.assertEqual(self.audio.generation, 1)
        self.assertTrue(json.loads(c.config.read_text("utf-8"))["muted"])

    def test_native_error_mutes(self):
        def fail():
            raise RuntimeError("native player")
        self.audio.pose = fail
        self.c.preview()
        self.assertEqual(self.c.tick("codex")["mouth"], 0)
        self.assertTrue(self.c.muted)
        self.assertIn("自检", self.c.status())

    def test_synthesis_failure_and_recovery(self):
        self.engine.fail = True
        self.c.local.append(("Stop", "1", "测试失败。"))
        self.c.tick("codex")
        wait_for(lambda: self.audio.finished == [1])
        self.assertIn("RuntimeError", self.c.status())
        self.assertNotIn("unpublished", self.c.status())
        self.engine.fail = False
        self.c.local.append(("Stop", "2", "正常。"))
        self.c.tick("codex")
        wait_for(lambda: self.audio.finished == [1, 2])
        self.assertEqual(self.c.tick("codex")["mode"], "speaking")

    def test_bind_and_rebind(self):
        c = self.c
        a, b = self.root / "rollout-a.jsonl", self.root / "rollout-b.jsonl"
        a.write_bytes(line("task_complete", "past", "旧记录。"))
        b.write_bytes(line("task_complete", "older", "更早。"))
        self.assertTrue(c.bind(a))
        tail = c.tail
        self.assertFalse(c.bind(self.root / "preferences.json"))
        self.assertIs(c.tail, tail)
        with a.open("ab") as f:
            f.write(line("task_complete", "a", "正确。"))
        wait_for(lambda: len(c.local) > 0)
        c.tick("codex")
        wait_for(lambda: self.audio.playing)
        self.assertTrue(c.bind(b))
        self.assertTrue(self.audio.done)
        self.assertFalse(tail.thread.is_alive())
        with a.open("ab") as f:
            f.write(line("task_complete", "retired", "不应读取。"))
        with b.open("ab") as f:
            f.write(line("task_complete", "b", "新绑定。"))
        wait_for(lambda: len(c.local) > 0)
        c.tick("codex")
        wait_for(lambda: 2 in self.audio.finished)
        self.assertEqual(self.engine.calls, ["正确。", "新绑定。"])


class SourceTests(unittest.TestCase):
    def test_two_producers_during_queue_drain(self):
        link, local = MemoryLink(), LocalEvents()
        link.send("Focus", active=True)
        # A strict alternating handoff makes the expected global order known
        # regardless of which producer is scheduled during each UI drain.
        gates = [threading.Event(), threading.Event()]
        gates[0].set()
        # Stay below the socket's defensive limit even on a busy runner
        # that schedules both writers to completion before the first drain.
        count = 80

        def producer(parity):
            for n in range(parity, count, 2):
                if not gates[parity].wait(2):
                    return
                gates[parity].clear()
                if parity:
                    link.send("Stop", turn=str(n), text="test")
                else:
                    local.append(("Stop", str(n), "test"))
                gates[1 - parity].set()

        workers = [threading.Thread(target=producer, args=(i,)) for i in (0, 1)]
        for thread in workers:
            thread.start()
        seen = []
        while any(thread.is_alive() for thread in workers):
            seen.extend(local.take(link)[1])
            time.sleep(0)
        seen.extend(local.take(link)[1])
        self.assertEqual([(source, int(event[1])) for source, event in seen],
                         [("harness" if i % 2 else "codex", i) for i in range(count)])

    def test_framing_with_simulated_peer(self):
        # Exercise the same receive loop on Windows without opening a listener.
        link = MemoryLink()
        link.end = threading.Event()
        sent = []
        observed = []
        reply = '{"type":"Stop","turn":"a","text":"测试"}\n'.encode()
        split = reply.index("测".encode()) + 1
        chunks = deque([b'{"type":"Focus","active":true}\n' + reply[:split],
                        reply[split:] + b'{"type":"Interrupt","turn":"b"}\n'])
        frame = dict(type="dsh-ganyu-voice", mode="idle", mouth=0)

        class Peer:
            polled = False

            def __enter__(self):
                return self

            def __exit__(self, *_):
                link.end.set()

            def settimeout(self, _):
                pass

            def recv(self, _):
                if chunks:
                    return chunks.popleft()
                if not self.polled:
                    self.polled = True
                    epoch, batch = link.take()
                    observed.extend(batch)
                    link.publish(epoch, frame)
                    raise TimeoutError()
                return b""

            def sendall(self, data):
                sent.append(data)

        class Server:
            def accept(self):
                return Peer(), None

        link.server = Server()
        link._serve()
        self.assertEqual(observed, [("Stop", "a", "测试"), ("Interrupt", "b", "")])
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0].endswith(b"\n"))
        self.assertEqual(json.loads(sent[0]), frame)
        self.assertEqual(link.take(), (0, []))
        self.assertFalse(link.connected)

    def test_tail_history_partial_lines_and_scope(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "rollout-test.jsonl"
            file.write_bytes(line("task_complete", "old", "历史。"))
            events = []
            tail = Tail(file, events.append)
            try:
                wait_for(lambda: tail.ready)
                with file.open("ab", buffering=0) as f:
                    f.write(b"bad-json\n" + b"x" * (LIMIT + 64) + b"\n")
                    f.write(line("task_complete", "sub", "子任务。", root="top"))
                    f.write(line("agent_message", "progress", "中间步骤。"))
                    f.write(line("task_started", "new"))
                    reply = line("task_complete", "new", "新回复。")
                    split = reply.index("新".encode()) + 1
                    f.write(reply[:split])
                    wait_for(lambda: bool(events))
                    self.assertEqual(events, [("UserPromptSubmit", "new", "")])
                    f.write(reply[split:] + line("turn_aborted", "next"))
                    wait_for(lambda: len(events) >= 3)
                    self.assertEqual(events[1:], [("Stop", "new", "新回复。"), ("Interrupt", "next", "")])
            finally:
                tail.close()
            self.assertFalse(tail.thread.is_alive())

    def test_validation_and_epoch_queue(self):
        self.assertIsNone(parse_codex(b'{"type":"event_msg","payload":[]}\n'))
        self.assertIsNone(limited("Stop", "a", " "))
        self.assertIsNone(limited("Stop", "a" * 129, "test"))
        self.assertEqual(len(limited("Stop", "a", "x" * 40000)[2]), 32768)
        link = MemoryLink()
        link.send("Stop", turn="stale", text="inactive")
        link.send("Focus", active=True)
        first = link.focus
        link.send("Stop", turn="stale", text="old")
        link.send("Focus", active=True)
        link.publish(first, {"mode": "stale"})
        self.assertIsNone(link.latest)
        link.send("Stop", turn="ignored", text=42)
        link.send("Unknown", turn="unused")
        link.send("Interrupt", turn="ok", text="ignored")
        self.assertEqual(link.take(), (link.focus, [("Interrupt", "ok", "")]))
        for n in range(60):
            link.send("Stop", turn=str(n), text="test")
        _, events = link.take()
        self.assertEqual([e[1] for e in events], [str(i) for i in range(12, 60)])
        self.assertEqual(link.take()[1], [])

    @unittest.skipUnless(os.name == "posix" and hasattr(socket, "AF_UNIX"), "requires Unix sockets")
    def test_unix_frames_and_disconnect(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            path = Path(temp) / "fixture.sock"
            link = Harness(path)
            try:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    client.connect(str(path))
                    client.sendall(b'{"type":"Focus","active":true}\n{"type":"St')
                    client.sendall(b'op","turn":"t","text":"test"}\n')
                    wait_for(lambda: bool(link.inbox))
                    epoch, pending = link.take()
                    self.assertGreater(epoch, 0)
                    self.assertEqual(pending, [("Stop", "t", "test")])
                    frame = dict(type="dsh-ganyu-voice", mode="speaking", mouth=.4)
                    link.publish(epoch, frame)
                    with client.makefile("rb") as f:
                        self.assertEqual(json.loads(f.readline()), frame)
                wait_for(lambda: not link.connected)
                self.assertEqual(link.take(), (0, []))
            finally:
                link.close()
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
