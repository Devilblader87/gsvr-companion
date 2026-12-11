"""beta.20.1 regression: the service entry point companion.main must carry the instance guard
(@instance_guard.guarded("service")); a helper inserted between decorator and main moved the guard
onto index_smoke -> every service start died with KeyError: 'service' (win_smoke never started the service)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import companion


class ServiceEntryGuard(unittest.TestCase):
    def test_main_is_guarded(self):
        self.assertTrue(hasattr(companion.main, "__wrapped__"), "companion.main lost @instance_guard.guarded('service')")

    def test_index_smoke_is_not_guarded(self):
        self.assertFalse(hasattr(companion.index_smoke, "__wrapped__"), "index_smoke must not take the service lock")

    def test_decorator_directly_above_main(self):
        src = open(companion.__file__, encoding="utf-8").read()
        self.assertIn('@instance_guard.guarded("service")\ndef main(', src)


if __name__ == "__main__":
    unittest.main()
