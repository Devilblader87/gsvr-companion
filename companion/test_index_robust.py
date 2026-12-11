"""index.json must never close the connection (beta.20: plug-in map entry without "size" -> KeyError -> HL/CS world got no map list).
Universal checker: every JSON endpoint answers 200 or a 500 JSON body {"error","code"}, never an empty reply.

Run: python3 -I companion/test_index_robust.py   (also part of companion/selftest.py)
"""
import http.client, json, os, sys, threading, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import companion, ut2004                                  # noqa: E402


def state(index):
    st = companion.State.__new__(companion.State)
    st.lock, st.index, st.index_rev = threading.RLock(), index, 3
    return st


class IndexRobust(unittest.TestCase):
    def test_bare_plugin_entry(self):       # the exact beta.20 shape: ut2004 listed {"title": name} only
        ij = state({"cstrike": {"appid": 10, "name": "CS", "maps": {"de_dust2": {"size": 5, "dir": "maps"}}},
                    "ut2004": {"appid": 1, "name": "UT", "maps": {"dm-gael": {"title": "dm-gael"}}}}).index_json()
        self.assertEqual(ij["mods"]["ut2004"]["maps"], [{"name": "dm-gael", "size": 0, "dir": "", "title": "dm-gael"}])
        self.assertEqual(ij["mods"]["cstrike"]["maps"][0]["size"], 5)

    def test_malformed_entries_skipped(self):
        ij = state({"a": {"appid": 1, "name": "A", "maps": {"ok": {"size": 1, "dir": "d"}, "bad": None, "t": {"size": "x", "dir": 3, "title": 7}}},
                    "b": None, "c": {"maps": None}, "d": {"appid": 1, "name": "D", "maps": {"x": {"title": 5, "folder": 7}, "y": {"title": "q", "folder": "f"}}}}).index_json()
        names = [m["name"] for m in ij["mods"]["a"]["maps"]]
        self.assertIn("ok", names)
        self.assertNotIn("bad", names)
        self.assertEqual(ij["mods"]["a"]["maps"][-1]["size"], 0)
        self.assertNotIn("b", ij["mods"])
        json.dumps(ij)

    def test_writer_shape(self):            # the writer itself: every plug-in map row carries size + dir
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "Maps"))
            open(os.path.join(td, "Maps", "DM-Gael.ut2"), "wb").close()
            idx = ut2004.build_index({ut2004.MOD: {"allowed": True, "game_root": td}})
            for i in idx[ut2004.MOD]["maps"].values():
                self.assertIn("size", i)
                self.assertIn("dir", i)

    def test_every_json_endpoint_never_empty_reply(self):
        def boom(*a, **k):
            raise KeyError("size")
        st = types.SimpleNamespace(args=types.SimpleNamespace(http_log=None), world_ok=True, index_json=boom, status_json=boom,
                                   note_world_contact=lambda *a: None)
        srv = companion.Server(("127.0.0.1", 0), companion.make_handler(st))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            for path in ("/index.json", "/status.json", "/gui/status.json"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("GET", path, headers={"Host": "127.0.0.1:%d" % port, "X-GSVR-Gui": "1"})
                r = c.getresponse()
                body = json.loads(r.read())
                self.assertEqual(r.status, 500, path)
                self.assertEqual(body["code"], "E_INTERNAL", path)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
