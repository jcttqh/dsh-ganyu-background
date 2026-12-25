"""One playback clock for both clients. The latest readable final reply wins."""
from collections import deque
import json
import math
import os
from pathlib import Path
import threading
import time

from sources import Harness, LocalEvents, Tail, private_home
from voice_common import mood, sentences

PREVIEW = "你好呀，我是甘雨。今天的工作，也让我来帮忙吧。"
AUDIO_VERSION = "native-phrase-v1"


def backend_for(device):
    if device == "mlx":
        from mlx_backend import MLXBackend
        return MLXBackend()
    from torch_backend import TorchBackend
    return TorchBackend(device)


class Controller:
    def __init__(self, device="mlx", *, audio=None, harness=None, factory=backend_for, directory=None):
        self.folder = directory or private_home()
        self.config = self.folder / "preferences.json"
        try:
            prefs = json.loads(self.config.read_text("utf-8"))
            if not isinstance(prefs, dict):
                prefs = {}
        except (OSError, ValueError):
            prefs = {}
        # Never inherit automatic playback from a previous audio pipeline.
        self.muted = prefs.get("audio_version") != AUDIO_VERSION or prefs.get("muted") is not False
        self.audio_fault = threading.Event()
        self.meter_enabled = prefs.get("meter") is not False
        self.session = None
        self.tail = None
        self.local = LocalEvents()
        self.completed = deque(maxlen=80)
        if audio is None:
            from audio_out import AudioOut
            audio = AudioOut()
        self.audio = audio
        self.link = harness or Harness()
        self.owner, self.view = "none", 0
        self.harness_epoch = 0
        self.mode, self.mood, self.since = "idle", "neutral", 0
        self.active = {}  # source -> (pending turn, arrival time)
        self.reading = None  # (source, turn) currently synthesizing or playing
        self.error = ""
        self.error_at = 0
        self.request = None
        self.change = threading.Condition()
        self.ticket = 0
        self.closed = self.ready = self.failed = False
        self.backend = device
        self.played = self.first = 0
        self.last_measure = self.next_pose = 0
        self.stats = {}
        self.process = None
        self.session_problem = False
        if isinstance(prefs.get("session"), str):
            self.session_problem = not self.bind(prefs["session"])
        self.worker = threading.Thread(target=self._work, args=(device, factory),
                                       daemon=True, name="ganyu-synthesis")
        self.worker.start()

    def _save(self):
        data = dict(muted=self.muted, meter=self.meter_enabled, session=self.session,
                    audio_version=AUDIO_VERSION)
        try:
            temp = self.config.with_suffix(".tmp")
            temp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temp, self.config)
        except OSError:
            self._error("设置暂时无法保存")

    def bind(self, path):
        events = LocalEvents()
        try:
            tail = Tail(path, events.append)
        except (OSError, ValueError, RuntimeError):
            return False
        self._unbind("codex")
        if self.tail:
            self.tail.close()
        self.tail, self.local = tail, events
        self.session = str(tail.path)
        self.session_problem = False
        self._save()
        return True

    def _error(self, reason):
        self.error_at, self.error = time.monotonic(), reason

    def _work(self, device, factory):
        try:
            engine = factory(device)
            self.backend = engine.name
            # Compile kernels and prime the converter before the first request.
            # A queued live turn takes precedence over unfinished warm-up.
            engine.synth("嗯，我在。", lambda x: None,
                         lambda: self.closed or self.request is not None)
            self.ready = True
        except Exception as exc:
            self._error("启动失败 · " + type(exc).__name__ + " · 请运行自检")
            self.failed = True
            return
        while True:
            with self.change:
                self.change.wait_for(lambda: self.closed or self.request is not None)
                if self.closed:
                    return
                token, generation, parts = self.request
                self.request = None
            def cancelled(token=token):
                return self.closed or token != self.ticket
            try:
                for phrase in parts:
                    if cancelled():
                        break
                    question = "？" in phrase or "?" in phrase
                    # Bind this request even if a backend has a late callback
                    # after the synthesis loop has moved to a different turn.
                    def emit(samples, cancelled=cancelled, generation=generation, question=question):
                        if not cancelled():
                            try:
                                self.audio.push(samples, question=question, generation=generation)
                            except Exception:
                                if not cancelled():
                                    self.audio_fault.set()
                                raise
                    engine.synth(phrase, emit, cancelled)
            except Exception as exc:
                if not cancelled():
                    if isinstance(exc, ValueError):
                        # Includes invalid PCM rejected upstream of the output queue.
                        self.audio_fault.set()
                    self._error("合成失败 · " + type(exc).__name__)
            finally:
                if not cancelled():
                    try:
                        self.audio.finish(generation=generation)
                    except Exception:
                        if not cancelled():
                            self.audio_fault.set()

    def _mode(self, value):
        if self.mode != value:
            self.mode, self.since = value, time.monotonic()
            self.next_pose = 0

    def _rest(self):
        if self.active:
            self._mode("thinking")
            self.mood = "focused"
        else:
            self._mode("idle")
            self.mood = "neutral"

    def _cancel_audio(self):
        with self.change:
            self.ticket += 1
            self.request = None
        self.audio.stop()
        self.reading = None
        self._rest()

    def _unbind(self, source):
        pending = self.active.pop(source, None)
        if self.reading and self.reading[0] == source:
            self._cancel_audio()
        elif pending and not self.reading:
            self._rest()

    def stop(self):
        self.active.clear()
        self._cancel_audio()

    def set_muted(self, value):
        self.muted = bool(value)
        if self.muted:
            self.stop()
        self._save()

    def set_meter(self, value):
        self.meter_enabled = bool(value)
        self._save()

    def _silence_fault(self):
        self.audio_fault.clear()
        self.set_muted(True)
        self._error("音频异常，已静音 · 请退出甘雨并运行自检")

    def preview(self):
        self._play(sentences(PREVIEW), ("preview", "preview"))

    def _play(self, parts, key):
        if self.failed or not parts or self.muted:
            return
        self._cancel_audio()
        try:
            generation = self.audio.begin()
        except Exception:
            self._error("无法打开当前音频输出")
            return
        self.error = ""
        self.reading = key
        self.mood = mood("".join(parts))
        self._mode("thinking")
        self.began = False
        with self.change:
            self.request = (self.ticket, generation, parts)
            self.change.notify()

    def _event(self, source, event):
        kind, turn, text = event
        key = (source, turn)
        pending = self.active.get(source)
        matches = pending is not None and pending[0] == turn
        if kind == "Interrupt":
            if matches:
                self.active.pop(source)
            if key == self.reading:
                self._cancel_audio()
            elif matches and not self.reading:
                self._rest()
            if key not in self.completed:
                self.completed.append(key)
            return
        if key in self.completed:
            return
        if kind == "UserPromptSubmit":
            if matches:
                return
            if pending:
                self.completed.append((source, pending[0]))
            self.active[source] = (turn, time.monotonic())
            if self.reading and self.reading[0] == source:
                self._cancel_audio()
            elif not self.reading:
                self._rest()
        elif kind == "Stop":
            if matches:
                self.active.pop(source)
                if not self.reading:
                    self._rest()
            # An empty or fully filtered answer cannot claim the device.
            parts = sentences(text) if isinstance(text, str) and text.strip() else []
            if not parts:
                return
            self.completed.append(key)
            self._play(parts, key)

    def _meter(self, now):
        if not self.meter_enabled or not self.view:
            return None
        if now - self.last_measure > 1:
            self.last_measure = now
            try:
                import psutil
                if not self.process:
                    self.process = psutil.Process()
                self.stats = dict(ramBytes=self.process.memory_info().rss,
                                  cpuPercent=self.process.cpu_percent()/(os.cpu_count() or 1))
            except Exception:
                self.stats = {}
        state = ("error" if self.failed else "muted" if self.muted else "starting" if not self.ready
                 else "playing" if self.mode == "speaking" else "loading" if self.reading else "standby")
        return dict(enabled=True, state=state, firstMs=self.first, **self.stats)

    def tick(self, owner):
        now = time.monotonic()
        if self.audio_fault.is_set():
            self._silence_fault()
        focus, incoming = self.local.take(self.link)
        if focus != self.harness_epoch:
            self._unbind("harness")
            self.harness_epoch = focus
        # Foreground changes only decide which surface receives animation.
        view = -1 if owner == "codex" else focus if owner == "harness" else 0
        if view != self.view:
            self.view = view
            self.next_pose = 0
        self.owner = owner
        for source, event in incoming:
            self._event(source, event)
        if self.failed and (self.reading or self.active):
            self.stop()
        for source, (_, since) in list(self.active.items()):
            if now - since > 1200:
                del self.active[source]
                if not self.reading:
                    self._rest()
        try:
            pose = self.audio.pose()
        except Exception:
            self._silence_fault()
            pose = {}
        if self.reading:
            if pose["firstMs"] >= 0 and not self.began:
                self.played += 1
                self.first = pose["firstMs"]
                self.began = True
            if pose["done"]:
                self.reading = None
                self._mode("done")
            elif pose["playing"]:
                self._mode("speaking")
            elif self.mode == "speaking":
                self._mode("thinking")
        if self.mode == "done" and now-self.since > 1.7:
            self._rest()
        speaking = self.mode == "speaking"
        elapsed = max(0, now-self.since)
        nod = .68*math.sin(elapsed*math.pi/.79)**2 if speaking and elapsed < .79 else 0.
        frame = dict(type="dsh-ganyu-voice", mode=self.mode, mood=self.mood,
                     mouth=float(pose["mouth"]) if speaking else 0,
                     form=float(pose["form"]) if speaking else 0,
                     nod=nod, question=bool(speaking and pose["question"]), meter=self._meter(now))
        if view > 0 and now >= self.next_pose:
            self.link.publish(view, frame)
            self.next_pose = now + (.028 if speaking else .10)
        return frame

    def status(self):
        if self.failed or self.error and time.monotonic()-self.error_at < 10:
            return self.error
        if self.muted:
            return "已静音"
        if not self.ready:
            return "语音模型预热中…"
        if self.reading:
            source = {"codex": "Codex", "harness": "Harness", "preview": "试音"}[self.reading[0]]
            where = source + (" 朗读中" if self.mode == "speaking" else " 准备朗读")
        elif self.active:
            where = " / ".join("Codex" if s == "codex" else "Harness" for s in self.active) + " 思考中"
        elif self.owner == "harness" and not self.view:
            return "请进入 Harness 主对话并启用聊天动态背景"
        elif self.owner == "codex" and (not self.tail or not self.tail.ready):
            return "请绑定一个 Codex 会话，可先试音"
        else:
            where = "待机"
        timing = f" · 首音 {self.first} ms" if self.first else ""
        return f"{where} · {self.backend}{timing}"

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop()
        with self.change:
            self.change.notify()
        if self.tail:
            self.tail.close()
        self.link.close()
        self.audio.close()
        self.worker.join(3)
