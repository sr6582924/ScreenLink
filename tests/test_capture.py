import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QKeySequence

from screenlink.capture import pixel_rectangle
from screenlink.hotkeys import HotkeyError, native_combination
from screenlink.text_tools import TranslationResult, detect_source_language, translate_text


class CaptureTests(unittest.TestCase):
    def test_crop_uses_native_pixels_and_stays_within_screen(self):
        self.assertEqual(pixel_rectangle(QRect(24, 30, 100, 50), QSize(320, 200), QSize(640, 400)),
                         QRect(48, 60, 200, 100))
        self.assertEqual(pixel_rectangle(QRect(75, 20, 40, 30), QSize(100, 80), QSize(125, 100)),
                         QRect(93, 25, 32, 38))

    def test_screenshot_shortcuts_translate_and_reject_unsupported_keys(self):
        self.assertEqual(native_combination(QKeySequence("Ctrl+Shift+4"), "win32"), (0x34, 6))
        self.assertEqual(native_combination(QKeySequence("Ctrl+Alt+4"), "darwin"), (21, 2304))
        self.assertIsNone(native_combination(QKeySequence(), "win32"))
        for value in ("Shift+A", "Ctrl+F12", "Ctrl+Left", "Ctrl+A, Ctrl+B"):
            with self.subTest(shortcut=value), self.assertRaises(HotkeyError):
                native_combination(QKeySequence(value), "win32")

    def test_translation_detects_the_selected_language(self):
        self.assertEqual(detect_source_language("系统设置里启用 ScreenLink"), "zh")
        self.assertEqual(detect_source_language("Open the settings for ScreenLink."), "en")
        self.assertIsNone(detect_source_language("* * * ⁇ 123"))
        with self.assertRaisesRegex(ValueError, "翻译方向"):
            translate_text("请打开设置。", "en", "zh")

    def test_translation_preserves_separators_and_reports_unknown_outputs(self):
        translator = Mock()
        translator.translate_batch.side_effect = [
            [SimpleNamespace(hypotheses=[["Open the settings."]])],
            [SimpleNamespace(hypotheses=[["⁇"]])],
        ]
        tokenizer = SimpleNamespace(encode=lambda text, out_type: [text] if text else [],
                                    decode=lambda pieces: pieces[0])
        with (patch("screenlink.text_tools._model_ready", return_value=True),
              patch("screenlink.text_tools._translator", return_value=(translator, tokenizer, None))):
            result = translate_text("打开设置。\n* * * *\n少见文字。", "zh", "en")
        self.assertEqual(result, TranslationResult("Open the settings.\n* * * *\n少见文字。", 1))
        self.assertEqual(translator.translate_batch.call_count, 2)
