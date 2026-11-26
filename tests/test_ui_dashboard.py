"""Tests for Milestone 5 stage 3: the dashboard shell (ui/dashboard).

No window is opened: these check the web files and the Python bridge.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui.dashboard import app as dash  # noqa: E402

WEB = dash.WEB_DIR
HTML = (WEB / "index.html").read_text(encoding="utf-8")
CSS = (WEB / "styles.css").read_text(encoding="utf-8")
JS = (WEB / "app.js").read_text(encoding="utf-8")


class WebFilesTests(unittest.TestCase):

    def test_every_id_used_by_app_js_exists_in_index_html(self):
        html_ids = set(re.findall(r'\bid="([^"]+)"', HTML))
        used = set(re.findall(r"""(?:\$|setText|setChildren|setStrip)\(\s*'([a-z0-9-]+)'""", JS))
        for name in ("cpu", "ram", "disk", "battery"):          # setGauge builds g-<name>, -arc, -val
            used |= {f"g-{name}", f"g-{name}-arc", f"g-{name}-val"}
        self.assertTrue(used, "no ids found in app.js")
        self.assertEqual(sorted(used - html_ids), [], "app.js uses ids missing from index.html")

    def test_no_external_resources(self):
        for name, text in (("index.html", HTML), ("styles.css", CSS), ("app.js", JS)):
            self.assertIsNone(re.search(r"https?://", text), f"{name} references an external URL")
            self.assertNotIn("fonts.googleapis", text)

    def test_content_security_policy_is_strict(self):
        m = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', HTML)
        self.assertIsNotNone(m, "CSP meta tag missing")
        csp = m.group(1)
        for directive in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "object-src 'none'"):
            self.assertIn(directive, csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)

    def test_no_inline_scripts_or_styles(self):
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", HTML), "inline <script> found")
        self.assertNotIn("<style", HTML)
        self.assertIsNone(re.search(r'\sstyle="', HTML), "inline style attribute found (blocked by CSP)")
        self.assertIsNone(re.search(r"\son[a-z]+=", HTML), "inline event handler found")

    def test_app_js_never_parses_text_as_html(self):
        # Check code only: the file's comments name these APIs to warn against them.
        # (Safe to strip "//..." here because test_no_external_resources forbids URLs in app.js.)
        code = re.sub(r"//.*", "", JS)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(forbidden, code, f"app.js uses {forbidden}")

    def test_fonts_referenced_in_css_exist(self):
        refs = re.findall(r"url\('([^']+)'\)", CSS)
        self.assertTrue(refs)
        for ref in refs:
            path = WEB / ref.replace("%5B", "[").replace("%5D", "]")
            self.assertTrue(path.exists(), f"missing font {ref}")

    def test_input_and_mic_start_disabled_and_follow_online_state(self):
        # Disabled in the HTML (nothing to send to until Ekaash is known to be running);
        # app.js enables them in renderOnline() while Ekaash is online.
        self.assertRegex(HTML, r'<input id="cmd"[^>]*\bdisabled\b')
        self.assertRegex(HTML, r'<button class="mic"[^>]*\bdisabled\b')
        self.assertRegex(HTML, r'<input id="cmd"[^>]*maxlength="1000"')
        self.assertIn("node.disabled = !online || sending", JS)
        self.assertIn("callApi('send_text', text)", JS)
        self.assertIn("callApi('push_to_talk')", JS)


class _StubBuilder:
    def __init__(self, snap=None, error=None):
        self.snap, self.error = snap, error

    def build(self):
        if self.error:
            raise self.error
        return self.snap


class BridgeTests(unittest.TestCase):

    def test_empty_snapshot_shape_and_json_safe(self):
        snap = dash.empty_snapshot()
        self.assertEqual(tuple(snap.keys()), dash.SNAPSHOT_KEYS)
        json.dumps(snap)  # must be JSON-serialisable for the page
        self.assertFalse(snap["online"])
        self.assertEqual(snap["state"], "idle")
        self.assertEqual(set(snap["system"]), {"cpu", "ram", "disk", "battery", "charging"})
        self.assertEqual(set(snap["strip"]), {"wake_word", "mic", "stt", "llm", "last_reply_s", "memory_msgs"})

    def test_api_exposes_only_the_three_bridge_methods(self):
        public = [n for n in dir(dash.Api) if not n.startswith("_")]
        self.assertEqual(public, ["get_snapshot", "push_to_talk", "send_text"],
                         "everything public on Api is callable from the page")
        api = dash.Api(builder=_StubBuilder(dash.empty_snapshot()))
        self.assertEqual([n for n in vars(api) if not n.startswith("_")], [], "no public attributes")

    def test_builder_snapshot_is_passed_through_with_all_keys(self):
        partial = {"online": True, "state": "thinking", "transcript": [{"role": "user", "text": "hi", "time": "10:00"}]}
        snap = dash.Api(builder=_StubBuilder(partial)).get_snapshot()
        self.assertEqual(tuple(snap.keys()), dash.SNAPSHOT_KEYS)    # missing keys filled in
        self.assertTrue(snap["online"])
        self.assertEqual(snap["state"], "thinking")
        self.assertEqual(snap["sources"], [])

    def test_builder_error_falls_back_to_empty_snapshot(self):
        snap = dash.Api(builder=_StubBuilder(error=RuntimeError("disk gone"))).get_snapshot()
        self.assertEqual(snap, dash.empty_snapshot())

    def test_empty_snapshot_is_a_fresh_copy_each_time(self):
        a = dash.empty_snapshot()
        a["transcript"].append({"role": "user", "text": "x"})
        self.assertEqual(dash.empty_snapshot()["transcript"], [])


if __name__ == "__main__":
    unittest.main()
