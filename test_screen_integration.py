"""Exercise the launchers and copy mode using an isolated real GNU Screen.

The fake model CLIs emit terminal output without network access or credentials.
Only sockets in the test's temporary SCREENDIR are used.
"""

import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time
import unittest


ROOT = Path(__file__).resolve().parent
FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
if sys.argv[1:3] == ['auth', 'status'] or 'status' in sys.argv:
    sys.exit(0)
Path(os.environ['TEST_INVOCATION']).write_text(json.dumps({
    'argv': sys.argv,
    'inline': os.environ.get('CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN'),
}))
for i in range(350):
    print(f'CONVERSATION-LINE-{i:04d}', flush=True)
print('APP-READY', flush=True)
for line in sys.stdin:
    for i in range(80):
        print(f'LIVE-LINE-{i:04d}', flush=True)
'''


@unittest.skipUnless(shutil.which('screen'), 'GNU Screen is required')
class ScreenIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='llm-screen-test-')
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.sockets = self.directory / 'sockets'
        self.sockets.mkdir(mode=0o700)
        self.bin = self.directory / 'bin'
        self.bin.mkdir()
        for name in ('codex', 'claude'):
            executable = self.bin / name
            executable.write_text(FAKE_CLI)
            executable.chmod(0o700)
        self.env = dict(os.environ, SCREENDIR=str(self.sockets), SCREENRC='/dev/null',
                        TERM='xterm-256color', PATH=f'{self.bin}:{os.environ["PATH"]}',
                        MYCODEX_ROOT=str(self.directory / 'codex'),
                        MYCLAUDE_ROOT=str(self.directory / 'claude'),
                        TEST_INVOCATION=str(self.directory / 'invocation.json'))
        for key in ('STY', 'WINDOW'):
            self.env.pop(key, None)
        self.children = []
        self.session = None
        self.addCleanup(self.stop)

    def screen(self, *args):
        return subprocess.run(['screen', '-S', self.session, *args], env=self.env,
                              capture_output=True, check=True, timeout=5)

    def stop(self):
        if self.session:
            subprocess.run(['screen', '-S', self.session, '-X', 'quit'], env=self.env,
                           capture_output=True, timeout=5)
        for pid, fd in self.children:
            os.close(fd)
            if os.waitpid(pid, os.WNOHANG) == (0, 0):
                os.kill(pid, signal.SIGTERM)
                os.waitpid(pid, 0)

    def launch(self, app):
        pid, fd = pty.fork()
        if pid == 0:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 100, 0, 0))
            os.chdir(self.directory)
            os.execve(str(ROOT / f'my{app}'), [f'my{app}', 'scroll-test'], self.env)
        self.children.append((pid, fd))
        return fd

    def read_until(self, fd, marker, timeout=8):
        output = b''
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], min(.1, deadline - time.monotonic()))
            if not ready:
                continue
            try:
                data = os.read(fd, 65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                break
            if not data:
                break
            output += data
            if marker in output:
                return output
        self.fail(f'Did not receive {marker!r}; output: {output[-2000:]!r}')

    def check_scrollback(self, app):
        self.session = f'{app}-scroll-test'
        fd = self.launch(app)
        initial = self.read_until(fd, b'APP-READY')
        invocation = json.loads((self.directory / 'invocation.json').read_text())
        if app == 'codex':
            self.assertIn('--no-alt-screen', invocation['argv'])
            self.assertIn('--no-daemon', invocation['argv'])
        else:
            self.assertEqual(invocation['inline'], '1')

        # Old lines must survive beyond screen's default 100-line history.
        dump = self.directory / 'history'
        self.screen('-p', '0', '-X', 'hardcopy', '-h', str(dump))
        self.assertIn('CONVERSATION-LINE-0000', dump.read_text())
        os.write(fd, b'next\r')
        live = self.read_until(fd, b'LIVE-LINE-0079')
        self.assertIn(b'LIVE-LINE-0000', live)
        self.assertIsNone(re.search(rb'\x1b\[\?(?:47|1047|1049)[hl]', initial + live))
        self.assertIsNone(re.search(rb'\x1b\[\?(?:1000|1002|1003|1006)h', initial + live))

        # Real keyboard entry into copy mode must redraw the oldest text.
        os.write(fd, b'\x01[g')
        self.read_until(fd, b'CONVERSATION-LINE-0000')
        os.write(fd, b'\x1b')
        self.read_until(fd, b'LIVE-LINE-0079')
        os.write(fd, b'\x01d')
        self.read_until(fd, b'detached')

        # Reattaching also upgrades buffers of sessions created by old launchers.
        self.screen('-p', '0', '-X', 'scrollback', '500')
        fd = self.launch(app)
        self.read_until(fd, b'LIVE-LINE-0079')
        self.assertIn(b'50000', self.screen('-p', '0', '-Q', 'info').stdout)
        os.write(fd, b'\x01[g')
        self.read_until(fd, b'CONVERSATION-LINE-0000')

    def test_codex_scrollback_and_reattach(self):
        self.check_scrollback('codex')

    def test_claude_scrollback_and_reattach(self):
        self.check_scrollback('claude')


if __name__ == '__main__':
    unittest.main()
