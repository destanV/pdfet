from contextlib import redirect_stderr
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pymupdf

from pdfet import main
from pdfet.main import load_config
from pdfet.markup import decorated_source, is_valid
from pdfet.providers import ProviderError, _http_text, _translate_segments, make_provider
from pdfet.translate import translate_rows

BODY = [
    "The quick brown fox jumps over the lazy dog.",
    "A second line follows here with enough letters to be readable.",
    "Third line of the first paragraph keeps the page in path A.",
    "Fourth line adds more body text for the layout extractor.",
]


def make_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for i, line in enumerate(BODY):
        page.insert_text((72, 100 + i * 24), line, fontsize=12, fontname="helv")
    page = doc.new_page(width=595, height=842)
    for i, line in enumerate(BODY):
        page.insert_text((72, 100 + i * 24), "Page two: " + line, fontsize=12, fontname="helv")
    doc.new_page(width=595, height=842)
    page = doc.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(50, 50, 545, 792), color=None, fill=(0.15, 0.35, 0.55))
    doc.save(path)


def echo(batch):
    return {"translations": {t["id"]: t["text"] for t in batch["targets"]}}


class PdfetSmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pdf = self.root / "sample.pdf"
        make_pdf(self.pdf)

    def tearDown(self):
        self.tmp.cleanup()

    def prepare(self, work=None):
        work = work or self.root / "work"
        self.assertEqual(main.main(["prepare", str(self.pdf), "--work", str(work)]), 0)
        return work

    def test_prepare_writes_schema_2_and_reprepares_schema_1(self):
        work = self.prepare()
        manifest = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], 2)
        self.assertEqual(manifest["route"], {"path_a": [1, 2], "path_b": [4], "blank": [3]})
        self.assertEqual(manifest["book_sha256"], main.digest(work / "book.jsonl"))
        rows = [json.loads(line) for line in (work / "book.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 8)
        self.assertEqual(json.loads((work / "report.json").read_text(encoding="utf-8"))["stage"], "prepared")

        manifest["schema"] = 1
        (work / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.prepare(work)
        self.assertEqual(json.loads((work / "manifest.json").read_text(encoding="utf-8"))["schema"], 2)

    def test_translate_render_and_no_persistent_state(self):
        work = self.prepare()
        calls, configs = [], []

        def provider(batch):
            calls.append(batch)
            return echo(batch)

        def make(config):
            configs.append(config)
            return provider

        config_path = self.root / "http.cfg"
        config_path.write_text("[pdfet]\ntype = http\nurl = http://example\nmodel = m\n", encoding="utf-8")
        args = ["translate", str(self.pdf), "--work", str(work), "--config", str(config_path)]
        with patch("pdfet.main.make_provider", side_effect=make):
            self.assertEqual(main.main(args), 0)
        self.assertEqual(configs[0]["type"], "http")
        self.assertEqual(configs[0]["url"], "http://example")

        report = json.loads((work / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["stage"], "complete")
        self.assertEqual(report["translated_count"], 8)
        self.assertEqual(report["requests"], 8)
        self.assertEqual(report["translation_unresolved"], [])
        self.assertEqual(report["render_unresolved"], [])
        self.assertNotIn("usage", report)
        self.assertNotIn("quota", report)
        self.assertFalse((work / "state.sqlite").exists())

        doc = pymupdf.open(work / "turkce.pdf")
        self.assertEqual(len(doc), 4)
        self.assertIn("quick brown fox", doc[0].get_text())
        doc.close()

        # No state is kept: the second run calls the provider again.
        first_calls = len(calls)
        self.assertGreater(first_calls, 0)
        with patch("pdfet.main.make_provider", side_effect=make):
            self.assertEqual(main.main(args), 0)
        self.assertEqual(len(calls), 2 * first_calls)

    def test_markup_validation_and_decoration(self):
        self.assertTrue(is_valid("hello", "merhaba"))
        self.assertTrue(is_valid("hello", "selam"))
        self.assertFalse(is_valid("hello", ""))
        self.assertFalse(is_valid("hello", "<b>selam</b>"))
        self.assertFalse(is_valid("hi", "<b>"))

        row = {"text": "Hello world", "parts": [{"runs": [
            {"text": "Hello ", "bold": True, "italic": False},
            {"text": "world", "bold": False, "italic": False},
        ]}]}
        self.assertEqual(decorated_source(row), "<b>Hello </b>world")

    def test_provider_segments_and_config(self):
        class Fake:
            def translate(self, text):
                return {"Hello": "Merhaba", "world": "dünya"}[text]

        self.assertEqual(_translate_segments(Fake(), "Hello <b>world</b>"), "Merhaba <b>dünya</b>")

        class Broken:
            def translate(self, text):
                raise RuntimeError("boom")

        with self.assertRaises(ProviderError):
            _translate_segments(Broken(), "Hello")

        for config in ("nope", {"type": "http"}, {"type": "http", "url": "ftp://x", "model": "m"}):
            with self.assertRaises(ValueError):
                make_provider(config)
        self.assertTrue(callable(make_provider({})))
        self.assertTrue(callable(make_provider({
            "type": "http", "url": "http://localhost:11434/v1/chat/completions", "model": "llama3.1"})))

    def test_config_defaults_and_http(self):
        self.assertEqual(load_config(self.root / "missing.cfg")["type"], "google")

        config_path = self.root / "test.cfg"
        config_path.write_text(
            "[pdfet]\ntype = http # yorum\nurl = http://x\nmodel = gpt-6.2-sol(low)\n"
            "api_key_env = cli-direct-key-1234567890\ntimeout = 30\n",
            encoding="utf-8",
        )
        config = load_config(config_path)
        self.assertEqual(config["type"], "http")
        self.assertEqual(config["url"], "http://x")
        self.assertEqual(config["model"], "gpt-6.2-sol")
        self.assertEqual(config["reasoning_effort"], "low")
        self.assertEqual(config["api_key_env"], "cli-direct-key-1234567890")
        self.assertEqual(config["timeout"], 30)

        config_path.write_text("[pdfet]\ntimeout = nope\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_config(config_path)

    def test_http_provider_response(self):
        response = MagicMock()
        response.read.return_value = b'{"choices":[{"message":{"content":"Merhaba"}}]}'
        response.__enter__.return_value = response
        with patch("pdfet.providers.urlopen", return_value=response):
            self.assertEqual(_http_text({"url": "http://x", "model": "m"}, "Hello"), "Merhaba")

        with patch("pdfet.providers.urlopen", return_value=response) as opened:
            self.assertEqual(_http_text({
                "url": "http://x", "model": "m",
                "api_key_env": "cli-direct-key-1234567890",
                "reasoning_effort": "low",
            }, "Hello"), "Merhaba")
        request = opened.call_args[0][0]
        self.assertEqual(request.get_header("Authorization"), "Bearer cli-direct-key-1234567890")
        self.assertEqual(json.loads(request.data)["reasoning_effort"], "low")

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ProviderError):
                _http_text({"url": "http://x", "model": "m", "api_key_env": "MISSING"}, "Hello")

    def test_progress_counters(self):
        rows = [
            {"id": "a", "kind": "paragraph", "text": "Hello",
             "parts": [{"page": 1, "runs": [{"text": "Hello", "bold": False, "italic": False}]}]},
            {"id": "b", "kind": "paragraph", "text": "World",
             "parts": [{"page": 2, "runs": [{"text": "World", "bold": False, "italic": False}]}]},
        ]
        output = io.StringIO()
        with redirect_stderr(output):
            result = translate_rows(rows, echo, 0)
        self.assertEqual(result["requests"], 2)
        self.assertEqual(result["translations"], {"a": "Hello", "b": "World"})
        self.assertIn("sayfa 2/2", output.getvalue())


if __name__ == "__main__":
    unittest.main()
