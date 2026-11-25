"""Tests for Milestone 2B item 1: markdown and URLs are stripped before TTS.

Pure text tests: no audio, network or microphone.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


class StripMarkdownForSpeechTests(unittest.TestCase):

    def check(self, raw, expected):
        self.assertEqual(main._strip_markdown_for_speech(raw), expected)

    def test_bold_and_italics(self):
        self.check("**Nvidia** reported *strong* results.", "Nvidia reported strong results.")
        self.check("__Important__: read this.", "Important: read this.")

    def test_backticks(self):
        self.check("Run `pip install x` now.", "Run pip install x now.")

    def test_headings_and_bullets_become_sentences(self):
        self.check("# Summary\n- First point\n- Second point", "Summary. First point. Second point")
        self.check("* Alpha\n• Beta", "Alpha. Beta")

    def test_numbered_list(self):
        self.check("1. Alpha\n2) Beta", "Alpha. Beta")

    def test_markdown_link_keeps_text(self):
        self.check("See [Reuters](https://reuters.com/x) for details.", "See Reuters for details.")

    def test_plain_urls_removed(self):
        self.check("Read more at https://example.com/a.", "Read more at.")
        self.check("Visit www.example.com today", "Visit today")
        self.check("Story (https://x.com/a) here.", "Story here.")

    def test_plain_text_unchanged(self):
        for text in ["The capital of Japan is Tokyo.",
                     "It's a state-of-the-art chip.",
                     "C# is a language, and -5 degrees is cold."]:
            self.check(text, text)

    def test_empty_and_markup_only(self):
        self.check("", "")
        self.check("**  **", "")
        self.check("https://example.com", "")


class PrepareTextForSpeechTests(unittest.TestCase):

    def test_strips_before_capping(self):
        raw = "**Headline**\n" + "- " + ("word " * 80)
        spoken = main.prepare_text_for_speech(raw, max_chars=200)
        self.assertNotIn("*", spoken)
        self.assertNotIn("-", spoken)
        self.assertTrue(spoken.startswith("Headline."))
        self.assertLessEqual(len(spoken), 203)  # 200 + "..."

    def test_markup_only_gives_empty(self):
        self.assertEqual(main.prepare_text_for_speech("https://example.com"), "")

    def test_short_plain_text_unchanged(self):
        self.assertEqual(main.prepare_text_for_speech("  Hello there.  "), "Hello there.")


if __name__ == "__main__":
    unittest.main()
