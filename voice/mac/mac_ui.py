"""Cocoa menu and click-through WebKit avatar. Call run_ui on the main thread."""

import json
import math
import re
import sys
import threading
import time
from pathlib import Path


BACKGROUND = Path(__file__).resolve().parents[2] / "background.html"
MODES = ("idle", "thinking", "speaking", "done")
MOODS = ("neutral", "warm", "focused")
METER_FIELDS = ("firstMs", "ramBytes", "vramBytes", "cpuPercent", "gpuPercent")

# Injected only into this app's local WKWebView. Keep the original page, model,
# gestures and meter intact. Reserve headroom for the meter above the canvas.
_STYLE = """
(() => {
  const css = document.createElement('style');
  css.textContent = [
    'html,body{background:transparent!important;overflow:hidden;pointer-events:none!important}',
    'body:not(.clean){opacity:0!important}',
    'body.clean #stage{position:absolute!important;inset:80px 0 0!important;height:auto!important;min-height:0!important}',
    'body.clean canvas{opacity:.8;-webkit-mask-image:linear-gradient(black 84%,transparent)}',
    'body.clean #voice-cost{top:4px;right:50%;transform:translateX(50%)}',
    '@media(max-width:215px){body.clean canvas{opacity:.57}}'
  ].join(' ');
  document.head.appendChild(css);
  const demo = document.getElementById('demo');
  if (demo?.getAttribute('aria-pressed') === 'true') demo.click();
  for (const el of document.querySelectorAll('#cam,#mic,#demo')) el.disabled = true;
})();
"""


def _owner(bundle, name):
    app_id = (bundle or "").casefold()
    label = re.sub(r"[\s._-]+", "", (name or "").casefold())
    if app_id == "com.openai.codex" or label in ("codex", "openaicodex"):
        return "codex"
    if label in ("deepseek", "deepseekharness", "deepseekharnesspreview") or app_id in (
        "com.deepseek.harness", "com.deepseek.dsh", "com.deepseek.desktop"
    ):
        return "harness"
    return "none"


def _rect(frame):
    return frame.origin.x, frame.origin.y, frame.size.width, frame.size.height


def _intersect(rect, screen):
    x, y, w, h = rect
    sx, sy, sw, sh = screen
    left, bottom = max(x, sx), max(y, sy)
    return left, bottom, max(0, min(x+w, sx+sw)-left), max(0, min(y+h, sy+sh)-bottom)


def _codex_bounds(rows, pid, primary_top, screens):
    """CGWindow coordinates start at the top of screen 0. AppKit starts below it.

    None means metadata is missing. () means the host is minimized or too small.
    Window titles, pixels, Accessibility and Apple Events are never needed.
    """
    if not rows or not any("kCGWindowOwnerPID" in row for row in rows):
        return None
    for row in rows:
        if row.get("kCGWindowOwnerPID") != pid or row.get("kCGWindowLayer") != 0:
            continue
        if row.get("kCGWindowAlpha", 1) <= 0:
            continue
        box = row.get("kCGWindowBounds")
        if not box:
            return None
        x, y, w, h = (float(box[k]) for k in ("X", "Y", "Width", "Height"))
        if w < 320 or h < 320:
            continue
        host = x, primary_top-y-h, w, h
        parts = [_intersect(host, screen) for screen in screens]
        parts = [part for part in parts if part[2] >= 320 and part[3] >= 320]
        if parts:
            # Prefer the host's right edge if the window spans monitors.
            return max(parts, key=lambda r: r[0]+r[2])
    return ()


def _placement(host):
    x, y, width, height = host
    side = round(min(280, max(204, (width-960)*.5), height*.49))
    bottom = min(height*.26, 165, height-side-80-16)
    return round(x+width-side-12), round(y+bottom), side, side+80


def _finite(value):
    return isinstance(value, (float, int)) and math.isfinite(value)


def _packet(frame, meter_enabled):
    """Only forward animation controls, never the text of a reply or file names."""
    def number(key, low=0):
        value = frame.get(key)
        return max(low, min(value, 1)) if _finite(value) else 0

    meter = frame.get("meter")
    stats = None
    if meter_enabled and isinstance(meter, dict) and meter.get("enabled", True):
        state = meter.get("state", "idle")
        stats = {"enabled": True, "state": state if isinstance(state, str) and
                 re.fullmatch(r"[a-z_]{1,24}", state) else "idle"}
        for key in METER_FIELDS:
            value = meter.get(key)
            stats[key] = value if _finite(value) else None
    return {
        "type": "dsh-ganyu-voice",
        "mode": frame.get("mode") if frame.get("mode") in MODES else "idle",
        "mood": frame.get("mood") if frame.get("mood") in MOODS else "neutral",
        "mouth": number("mouth"), "form": number("form", -1), "nod": number("nod"),
        "question": frame.get("question") is True, "meter": stats,
    }


class _Menu:
    def __init__(self, controller, target, appkit, foundation, quartz, webkit):
        self.controller, self.target = controller, target
        self.A, self.F, self.Q, self.W = appkit, foundation, quartz, webkit
        self.app = appkit.NSApplication.sharedApplication()
        self.workspace = appkit.NSWorkspace.sharedWorkspace()
        self.bar = appkit.NSStatusBar.systemStatusBar()
        self.item = self.bar.statusItemWithLength_(appkit.NSVariableStatusItemLength)
        self.item.button().setTitle_("甘雨")
        self.menu = appkit.NSMenu.alloc().initWithTitle_("甘雨")
        self.menu.setAutoenablesItems_(False)
        self.item.setMenu_(self.menu)
        self.status_line = self._row("正在准备本机语音…")
        self.location_line = self._row("等待切回 Codex")
        self._row("只朗读回复 · 无需麦克风或摄像头")
        self._separator()
        self._row("选择 Codex 会话文件…", "bind")
        self._row("试说一句", "preview")
        self._row("停止朗读", "stop")
        self.mute_item = self._row("静音", "mute")
        self._separator()
        self.show_item = self._row("显示 Codex 悬浮层", "show")
        self.meter_item = self._row("显示语音开销", "meter")
        self._separator()
        self._row("退出甘雨", "quit")
        self.muted = bool(getattr(controller, "muted", False))
        self.meter = bool(getattr(controller, "meter_enabled", True))
        self.enabled = True
        self._checks()
        self.preview_until = self.message_until = self.next_status = 0
        self.next_position = self.next_send = self.busy_until = 0
        self.panel = self.web = self.timer = self.last_rect = None
        self.host_pid = self.serial = 0
        self.last_mode = self.message = self.web_issue = ""
        self.location = "等待切回 Codex"
        self.closed = self.picking = False

    def _row(self, title, action=None):
        item = self.menu.addItemWithTitle_action_keyEquivalent_(
            title, "command:" if action else None, "")
        if action:
            item.setTarget_(self.target)
            item.setRepresentedObject_(action)
        else:
            item.setEnabled_(False)
        return item

    def _separator(self):
        self.menu.addItem_(self.A.NSMenuItem.separatorItem())

    def _checks(self):
        self.show_item.setState_(int(self.enabled))
        self.meter_item.setState_(int(self.meter))
        self.mute_item.setState_(int(self.muted))

    def _notify(self, message):
        self.message, self.message_until = message, time.monotonic()+5
        self.status_line.setTitle_(message)
        self.item.button().setToolTip_(message)

    def _choose(self):
        panel = self.A.NSOpenPanel.openPanel()
        panel.setTitle_("选择要朗读的 Codex 会话")
        panel.setMessage_("选择一个 rollout-…jsonl 文件。仅跟随所选会话的新回复。")
        panel.setPrompt_("使用此会话")
        panel.setShowsHiddenFiles_(True)
        panel.setAllowsMultipleSelection_(False)
        panel.setCanChooseDirectories_(False)
        panel.setCanChooseFiles_(True)
        panel.setAllowedFileTypes_(["jsonl"])
        root = Path.home()/".codex"/"sessions"
        today = root / time.strftime("%Y/%m/%d")
        panel.setDirectoryURL_(self.F.NSURL.fileURLWithPath_(str(today if today.is_dir() else root)))
        self.picking = True
        self._hide()
        try:
            self.app.activateIgnoringOtherApps_(True)
            if panel.runModal() == self.A.NSModalResponseOK:
                path = Path(str(panel.URL().path()))
                if not re.fullmatch(r"rollout-.+\.jsonl", path.name):
                    self._notify("请选择 rollout-…jsonl 会话文件")
                elif self.controller.bind(path) is False:
                    self._notify("无法绑定此会话，请重新选择")
                else:
                    self._notify("已绑定会话，请切回 Codex")
        finally:
            self.picking = False

    def command(self, action):
        if self.closed:
            return
        if action == "quit":
            self.app.terminate_(None)
            return
        if action == "bind":
            self._choose()
        elif action == "preview":
            if self.muted:
                self._notify("请先取消静音，再试说")
            else:
                self.preview_until = time.monotonic()+15
                self._notify("请在 15 秒内切回 Codex 或 Harness 试听")
        elif action == "stop":
            self.preview_until = 0
            self.controller.stop()
        elif action == "mute":
            self.controller.set_muted(not self.muted)
            self.muted = not self.muted
            self.preview_until = 0
        elif action == "show":
            self.enabled = not self.enabled
            if not self.enabled:
                self._hide()
            else:
                self.web_issue = ""
        elif action == "meter":
            self.controller.set_meter(not self.meter)
            self.meter = not self.meter
            self.next_send = 0
        self._checks()
        self.next_status = 0

    def _open(self):
        A, W = self.A, self.W
        if not BACKGROUND.is_file():
            self.web_issue = "缺少项目根目录的 background.html"
            return
        rect = self.F.NSMakeRect(0, 0, 240, 320)
        flags = A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel
        panel = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, flags, A.NSBackingStoreBuffered, False)
        panel.setReleasedWhenClosed_(False)
        panel.setHidesOnDeactivate_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(A.NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setLevel_(A.NSFloatingWindowLevel)
        panel.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                     A.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                     A.NSWindowCollectionBehaviorIgnoresCycle)
        config = W.WKWebViewConfiguration.alloc().init()
        config.setWebsiteDataStore_(W.WKWebsiteDataStore.nonPersistentDataStore())
        script = W.WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            _STYLE, W.WKUserScriptInjectionTimeAtDocumentEnd, True)
        config.userContentController().addUserScript_(script)
        web = W.WKWebView.alloc().initWithFrame_configuration_(rect, config)
        if hasattr(web, "setUnderPageBackgroundColor_"):
            web.setUnderPageBackgroundColor_(A.NSColor.clearColor())
        # WebKit's macOS background switch is KVC-only on older SDKs.
        try:
            web.setValue_forKey_(False, "drawsBackground")
        except Exception:
            panel.close()
            self.web_issue = "当前 WebKit 无法透明显示，语音仍可使用"
            return
        web.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        panel.setContentView_(web)
        url = self.F.NSURL.fileURLWithPath_(str(BACKGROUND))
        web.loadFileURL_allowingReadAccessToURL_(url, url)
        self.panel, self.web = panel, web
        self.loaded = False
        self.load_start = time.monotonic()

    def _hide(self):
        if self.panel and self.panel.isVisible():
            self.panel.orderOut_(None)
        self.host_pid = 0
        self.next_position = self.next_send = 0
        self.last_rect = None

    def _position(self, pid):
        screens = list(self.A.NSScreen.screens())
        if not screens:
            return None
        host = None
        if self.Q:
            try:
                q = self.Q
                flags = q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements
                rows = q.CGWindowListCopyWindowInfo(flags, q.kCGNullWindowID)
                primary = _rect(screens[0].frame())
                host = _codex_bounds(rows, pid, primary[1]+primary[3],
                                     [_rect(screen.visibleFrame()) for screen in screens])
            except Exception:
                host = None
        if host is None:
            screen = self.A.NSScreen.mainScreen() or screens[0]
            host = _rect(screen.visibleFrame())
            self.location = "窗口位置不可用，已靠屏幕右侧显示"
        elif not host:
            self.location = "等待可见的 Codex 窗口"
            return None
        else:
            self.location = "跟随 Codex · 鼠标可穿透"
        return _placement(host)

    def _render(self, frame, now):
        if now < self.busy_until or self.web.isLoading():
            return
        if now < self.next_send and self.last_mode == frame.get("mode"):
            return
        packet = _packet(frame, self.meter)
        self.last_mode = packet["mode"]
        self.next_send = now + (.42 if self.last_mode != "speaking" else 0)
        self.busy_until = now+.35
        self.serial += 1
        serial = self.serial
        payload = json.dumps(packet, separators=(",", ":"), allow_nan=False)
        js = ("(() => {if (!window.__dshGanyuFrame) return false;"
              "window.postMessage(" + payload + ",'*');"
              "return !!document.getElementById('loading')?.hidden;})()")

        def finished(ready, error):
            if not self.closed and serial == self.serial:
                self.busy_until = 0
                self.loaded = bool(ready and not error)
        self.web.evaluateJavaScript_completionHandler_(js, finished)

    def tick(self):
        if self.closed:
            return
        now = time.monotonic()
        front = self.workspace.frontmostApplication()
        owner = _owner(front.bundleIdentifier(), front.localizedName()) if front and not self.picking else "none"
        if owner != "codex" or not self.enabled:
            self._hide()
            self.location = ("背景由 Harness 显示" if owner == "harness" else
                             "Codex 悬浮层已隐藏" if not self.enabled else "等待切回 Codex")
        frame = self.controller.tick(owner)
        if self.muted != self.controller.muted:
            self.muted = self.controller.muted
            self.preview_until = self.message_until = 0
            self._checks()
        if self.preview_until:
            if now > self.preview_until:
                self.preview_until = 0
            elif owner in ("codex", "harness"):
                self.preview_until = self.message_until = 0
                self.controller.preview()
        if owner == "codex" and self.enabled:
            pid = front.processIdentifier()
            if pid != self.host_pid or now >= self.next_position:
                self.host_pid, self.next_position = pid, now+.14
                rect = self._position(pid)
                if not rect:
                    self._hide()
                    self.next_position, self.host_pid = now+.25, pid
                else:
                    if not self.panel and not self.web_issue:
                        try:
                            self._open()
                        except Exception:
                            self.web_issue = "WebKit 启动失败，可重新开关悬浮层"
                    if self.panel and rect != self.last_rect:
                        self.panel.setFrame_display_(self.F.NSMakeRect(*rect), True)
                        self.last_rect = rect
                    if self.panel and not self.panel.isVisible():
                        self.panel.orderFrontRegardless()
            if self.last_rect and self.web:
                self._render(frame or {}, now)
                if not self.loaded:
                    self.location = ("正在载入甘雨…" if now-self.load_start < 35
                                     else "模型未就绪，请检查背景页和 WebGL 2")
            if self.web_issue:
                self.location = self.web_issue
        if now >= self.next_status:
            self.next_status = now+.5
            text = self.message if now < self.message_until else self.controller.status()
            self.status_line.setTitle_(text)
            self.location_line.setTitle_(self.location)
            self.item.button().setToolTip_(text + " · " + self.location)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.timer:
            self.timer.invalidate()
        if self.panel:
            self.panel.orderOut_(None)
            self.web.stopLoading()
            self.panel.close()
        self.bar.removeStatusItem_(self.item)
        self.controller.close()


def run_ui(controller):
    """Own the main Cocoa event loop until the user exits via the menu."""
    if sys.platform != "darwin" or threading.current_thread() is not threading.main_thread():
        raise RuntimeError("请在 macOS 主线程启动甘雨菜单栏。")
    import AppKit as A
    import Foundation as F
    import WebKit as W
    import objc
    try:
        import Quartz as Q
    except ImportError:
        Q = None

    class GanyuMenuTarget(F.NSObject):
        @objc.IBAction
        def command_(self, sender):
            try:
                self.ui.command(sender.representedObject())
            except Exception:
                self.ui._notify("操作未完成，请检查本机语音状态")

        @objc.signature(b"v@:@")
        def frame_(self, _timer):
            try:
                self.ui.tick()
            except Exception:
                self.ui._hide()
                self.ui._notify("甘雨状态更新失败，请检查本机环境")

        @objc.signature(b"v@:@")
        def applicationWillTerminate_(self, _notification):
            self.ui.close()

    with objc.autorelease_pool():
        app = A.NSApplication.sharedApplication()
        app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
        target = GanyuMenuTarget.alloc().init()
        ui = target.ui = _Menu(controller, target, A, F, Q, W)
        app.setDelegate_(target)
        ui.timer = F.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            1/30, target, "frame:", None, True)
        F.NSRunLoop.mainRunLoop().addTimer_forMode_(ui.timer, F.NSRunLoopCommonModes)
        try:
            app.run()
        finally:
            ui.close()
