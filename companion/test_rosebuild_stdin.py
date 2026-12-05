"""0.9.67-beta.13: the build child's stdin watcher must not hold a Python-level stdio lock (frozen Windows: every RO pack build hung at 94 % objects)."""
import os
import subprocess
import sys
import textwrap
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class StdinWatcherLock(unittest.TestCase):
    def test_watcher_reads_the_raw_fd_not_the_buffered_reader(self):
        # sys.stdin.buffer.read() blocks WITH the BufferedReader lock held (peek() / close() of the same object then hang: reproduced on POSIX with
        # a main-thread sys.stdin.buffer.peek(0)); os.read(0) takes no Python-level lock
        import inspect
        sys.path.insert(0, HERE)
        import rosebuild
        src = inspect.getsource(rosebuild._watch_stdin)
        code = [ln for ln in src.splitlines() if not ln.strip().startswith(('"""', '0.9.67', 'frozen', '94', 'def '))]
        body = "\n".join(code)
        self.assertIn("os.read(0", body)
        self.assertNotIn("sys.stdin", body)
        self.assertIn("PeekNamedPipe", inspect.getsource(rosebuild._watch_stdin_win))          # Windows: polling, no blocking read on the pipe

    def test_eof_ends_the_child(self):
        code = "import sys; sys.path.insert(0, %r); import rosebuild, time; rosebuild._watch_stdin()" % HERE
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
        p.stdin.close()
        t = threading.Timer(15, p.kill)
        t.start()
        try:
            self.assertEqual(p.wait(), 3)
        finally:
            t.cancel()


if __name__ == "__main__":
    unittest.main()
