import unittest

from screen_no_mouse import ENABLE_KEYS, KeyboardFilter, MouseModeFilter


class KeyboardTests(unittest.TestCase):
    def test_shift_enter_across_every_read_boundary(self):
        for sequence in (b"\x1b[13;2u", b"\x1b[27;2;13~", b"\x1b[13;2:1u", b"\x1b[13;66u"):
            for split in range(len(sequence) + 1):
                with self.subTest(sequence=sequence, split=split):
                    keyboard = KeyboardFilter()
                    result = keyboard.feed(sequence[:split]) + keyboard.feed(sequence[split:])
                    self.assertEqual(result, b"\n")

    def test_enter_text_and_navigation_are_preserved(self):
        data = "zażółć".encode() + b"\r\n\t\x7f\x1b[A\x1b[1;5D"
        self.assertEqual(KeyboardFilter().feed(data), data)

    def test_screen_prefix_and_control_keys(self):
        for sequence, expected in (
            (b"\x1b[97;5ud", b"\x01d"),
            (b"\x1b[27;5;97~d", b"\x01d"),
            (b"\x1b[99;5u", b"\x03"),
            (b"\x1b[106;5u", b"\n"),
            (b"\x1b[27u", b"\x1b"),
            (b"\x1b[127;5u", b"\x1b[127;5u"),
            (b"\x1b[13;2:2u", b"\n"),
            (b"\x1b[13;2:3u", b""),
        ):
            with self.subTest(sequence=sequence):
                self.assertEqual(KeyboardFilter().feed(sequence), expected)

    def test_xterm_keys_are_normalized_for_crossterm(self):
        self.assertEqual(KeyboardFilter().feed(b"\x1b[27;3;120~"), b"\x1b[120;3u")

    def test_paste_is_not_interpreted_as_keyboard_input(self):
        paste = b"\x1b[200~text\r\n\x1b[13;2u\x1b[27;2;13~\x1b[201~"
        for split in range(len(paste) + 1):
            keyboard = KeyboardFilter()
            result = keyboard.feed(paste[:split]) + keyboard.feed(paste[split:] + b"\x1b[13;2u")
            self.assertEqual(result, paste + b"\n")

    def test_standalone_escape_can_be_flushed(self):
        keyboard = KeyboardFilter()
        self.assertEqual(keyboard.feed(b"\x1b"), b"")
        self.assertEqual(keyboard.flush(), b"\x1b")
        self.assertEqual(keyboard.feed(b"[13;2u"), b"[13;2u")


class OutputTests(unittest.TestCase):
    def test_mouse_modes_stay_blocked_with_other_modes_preserved(self):
        data = b"text\x1b[?1000;1006h\x1b[?1002;2004h\x1b[31mred"
        expected = b"text\x1b[?2004h\x1b[31mred"
        for split in range(len(data) + 1):
            output = MouseModeFilter(extended_keys=True)
            self.assertEqual(output.feed(data[:split]) + output.feed(data[split:]), expected)

    def test_modes_are_reenabled_after_screen_initialization(self):
        for reset in (b"\x1bc", b"\x1b[!p"):
            for split in range(len(reset) + 1):
                output = MouseModeFilter(extended_keys=True)
                result = output.feed(reset[:split]) + output.feed(reset[split:])
                self.assertEqual(result, reset + ENABLE_KEYS)

    def test_default_mode_does_not_enable_extended_keys(self):
        data = b"\x1b[!p\x1b[?1049h"
        self.assertEqual(MouseModeFilter().feed(data), b"\x1b[!p")

    def test_scrollback_survives_buffer_switches_and_clear_requests(self):
        data = (b"before\x1b[?47h\x1b[?47l\x1b[?1047h\x1b[?1047l"
                b"\x1b[?1049htext\x1b[3J\x1b[2J\x1b[?1049lafter")
        expected = b"beforetext\x1b[2Jafter"
        for extended_keys in (False, True):
            for split in range(len(data) + 1):
                output = MouseModeFilter(extended_keys=extended_keys)
                self.assertEqual(output.feed(data[:split]) + output.feed(data[split:]), expected)

    def test_combined_private_modes_preserve_cursor_paste_and_mouse_reset(self):
        data = b"\x1b[?1049;1000;25;2004h\x1b[?47;1006;25;2004l"
        expected = b"\x1b[?25;2004h\x1b[?1006;25;2004l"
        for split in range(len(data) + 1):
            output = MouseModeFilter()
            self.assertEqual(output.feed(data[:split]) + output.feed(data[split:]), expected)


if __name__ == "__main__":
    unittest.main()
