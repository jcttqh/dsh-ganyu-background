"""Offline menu, geometry and dispatch checks. No PyObjC, GUI or model required."""

import json
from pathlib import Path
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

import mac_ui as ui


def screen(x, y, w, h):
    rect = Obj(origin=Obj(x=x, y=y), size=Obj(width=w, height=h))
    return Obj(frame=lambda: rect, visibleFrame=lambda: rect)


def window(pid, x, y, w, h):
    return dict(kCGWindowOwnerPID=pid, kCGWindowLayer=0,
                kCGWindowBounds=dict(X=x, Y=y, Width=w, Height=h))


class Geometry(unittest.TestCase):
    def test_owner(self):
        self.assertEqual(ui._owner("com.openai.codex", "ChatGPT"), "codex")
        self.assertEqual(ui._owner(None, "Codex"), "codex")
        self.assertEqual(ui._owner(None, "DeepSeek Harness"), "harness")
        self.assertEqual(ui._owner(None, "DeepSeek"), "harness")
        self.assertEqual(ui._owner("com.openai.chat", "ChatGPT"), "none")
        self.assertEqual(ui._owner("", "Codex notes"), "none")
        self.assertEqual(ui._owner(None, None), "none")

    def test_geometry(self):
        monitors = [(0, 0, 1400, 870), (-1200, -300, 1200, 900), (0, 900, 1400, 900)]
        rows = [window(5, 0, 0, 1400, 900), window(4, -1180, 360, 1100, 840)]
        self.assertEqual(ui._codex_bounds(rows, 4, 900, monitors), (-1180, -300, 1100, 840))
        self.assertEqual(ui._codex_bounds([window(4, 0, -930, 1250, 900)], 4, 900, monitors),
                         (0, 930, 1250, 870))
        self.assertEqual(ui._codex_bounds([window(4, 1120, 0, 800, 900)], 4, 900, monitors), ())
        self.assertIsNone(ui._codex_bounds([], 4, 900, monitors))
        for host in monitors + [(0, 0, 320, 320)]:
            rect = ui._placement(host)
            self.assertEqual(ui._intersect(rect, host), rect)
            self.assertEqual(rect[0]+rect[2]+12, host[0]+host[2])

    def test_controls_only(self):
        data = ui._packet(dict(mode="speaking", text="private", mouth=2, form=-5,
                               question=True, meter={"state": "playing", "text": "private",
                                                     "cpuPercent": float("nan")}), True)
        self.assertEqual((data["mouth"], data["form"], data["question"]), (1, -1, True))
        self.assertNotIn("private", json.dumps(data, allow_nan=False))
        self.assertIsNone(ui._packet(data, False)["meter"])


class Menu(unittest.TestCase):
    def setUp(self):
        clock = patch.object(ui.time, "monotonic", return_value=10.0)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.a, self.f, self.q, self.w = Mock(), Mock(), Mock(), Mock()
        self.a.NSMenu.alloc().initWithTitle_().addItemWithTitle_action_keyEquivalent_.side_effect = (
            lambda *_: Mock())
        self.f.NSMakeRect.side_effect = lambda *args: args
        self.a.NSScreen.screens.return_value = [screen(0, 0, 1440, 900)]
        self.a.NSScreen.mainScreen.return_value = self.a.NSScreen.screens()[0]
        self.q.kCGWindowListOptionOnScreenOnly = 1
        self.q.kCGWindowListExcludeDesktopElements = 16
        self.q.CGWindowListCopyWindowInfo.return_value = [window(777, 100, 80, 1200, 800)]
        self.controller = Mock(muted=False, meter_enabled=True)
        self.controller.status.return_value = "等待回复"
        self.controller.tick.return_value = {"mode": "speaking", "mouth": .8, "text": "private"}
        self.menu = ui._Menu(self.controller, Mock(), self.a, self.f, self.q, self.w)
        self.front = self.menu.workspace.frontmostApplication()
        self.front.processIdentifier.return_value = 777
        self.front.bundleIdentifier.return_value = ""
        self.menu.panel, self.menu.web = Mock(), Mock()
        self.menu.panel.isVisible.return_value = False
        self.menu.web.isLoading.return_value = False
        self.menu.loaded, self.menu.load_start = False, 10
        self.messages = []
        self.menu.web.evaluateJavaScript_completionHandler_.side_effect = self.receive

    def receive(self, script, complete):
        self.messages.append(script)
        complete(True, None)

    def tick(self, app):
        self.clock.return_value += .2
        self.front.localizedName.return_value = app
        self.menu.tick()

    def test_owner_switch_and_preview(self):
        self.menu.command("preview")
        self.tick("Finder")
        self.controller.preview.assert_not_called()
        self.tick("Codex")
        self.controller.tick.assert_called_with("codex")
        self.controller.preview.assert_called_once_with()
        self.menu.panel.orderFrontRegardless.assert_called_once()
        self.assertIn("dsh-ganyu-voice", self.messages[0])
        self.assertNotIn("private", self.messages[0])
        self.menu.panel.isVisible.return_value = True
        self.tick("DeepSeek Harness")
        self.controller.tick.assert_called_with("harness")
        self.menu.panel.orderOut_.assert_called_once()
        self.assertEqual(len(self.messages), 1)
        self.menu.command("preview")
        self.tick("DeepSeek")
        self.assertEqual(self.controller.preview.call_count, 2)

    def test_nonactivating_local_panel(self):
        self.a.NSWindowStyleMaskBorderless, self.a.NSWindowStyleMaskNonactivatingPanel = 0, 128
        self.a.NSWindowCollectionBehaviorCanJoinAllSpaces = 1
        self.a.NSWindowCollectionBehaviorFullScreenAuxiliary = 2
        self.a.NSWindowCollectionBehaviorIgnoresCycle = 4
        self.a.NSViewWidthSizable, self.a.NSViewHeightSizable = 2, 16
        self.f.NSURL.fileURLWithPath_.return_value = "local-file"
        with patch.object(Path, "is_file", return_value=True):
            self.menu._open()
        self.menu.panel.setIgnoresMouseEvents_.assert_called_once_with(True)
        self.menu.panel.setOpaque_.assert_called_once_with(False)
        self.menu.web.loadFileURL_allowingReadAccessToURL_.assert_called_once_with(
            "local-file", "local-file")
        self.assertIn("min-height:0!important", ui._STYLE)
        self.assertIn("#cam,#mic,#demo", ui._STYLE)

    def test_fallback_controls_and_close(self):
        self.q.CGWindowListCopyWindowInfo.side_effect = RuntimeError
        self.tick("Codex")
        self.assertEqual(self.menu.last_rect, ui._placement((0, 0, 1440, 900)))
        self.assertIn("屏幕右侧", self.menu.location)
        self.menu.command("show")
        self.tick("Codex")
        self.assertEqual(len(self.messages), 1)
        self.menu.command("meter")
        self.controller.set_meter.assert_called_once_with(False)
        self.menu.command("mute")
        self.controller.set_muted.assert_called_once_with(True)
        self.menu.command("stop")
        self.controller.stop.assert_called_once_with()
        self.menu.close()
        self.menu.close()
        self.controller.close.assert_called_once_with()

    def test_choose_one_file(self):
        chooser = self.a.NSOpenPanel.openPanel()
        chooser.runModal.return_value = self.a.NSModalResponseOK
        chooser.URL().path.return_value = "other.jsonl"
        self.menu.command("bind")
        self.controller.bind.assert_not_called()
        chooser.URL().path.return_value = "rollout-example.jsonl"
        self.menu.command("bind")
        self.controller.bind.assert_called_once_with(Path("rollout-example.jsonl"))


if __name__ == "__main__":
    unittest.main()
