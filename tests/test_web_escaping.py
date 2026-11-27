# -*- coding: utf-8 -*-
"""P0-2: esc() in web/app.js feeds CSV headers into innerHTML, including
quoted attributes (title="..." / data-raw="..."). It must neutralize quotes,
not just angle brackets. Evaluated with node when available."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

APP_JS = Path(__file__).resolve().parents[1] / "web" / "app.js"
NODE = shutil.which("node")


def extract_esc(source):
    match = re.search(r"function esc\(text\) \{.*?\n\}", source, re.S)
    if not match:
        raise AssertionError("function esc(text) not found in web/app.js")
    return match.group(0)


@unittest.skipUnless(NODE, "node is not installed")
class TestEscFunction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.esc_source = extract_esc(APP_JS.read_text(encoding="utf-8"))

    def esc(self, *values):
        script = (self.esc_source + "\n"
                  "const values = " + json.dumps(list(values), ensure_ascii=False) + ";\n"
                  "process.stdout.write(JSON.stringify(values.map(esc)));")
        result = subprocess.run([NODE, "-e", script], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_quotes_cannot_break_out_of_attributes(self):
        payload = 'a" onmouseover="window.__pwned=1" x'
        out = self.esc(payload)[0]
        self.assertNotIn('"', out)
        self.assertIn("&quot;", out)

    def test_markup_and_single_quotes_escaped(self):
        self.assertEqual(
            self.esc("<script>alert('x')</script>&")[0],
            "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt;&amp;")

    def test_none_and_empty(self):
        self.assertEqual(self.esc(None, "")[0], "")
        self.assertEqual(self.esc(None, "")[1], "")


if __name__ == "__main__":
    unittest.main()
