"""saveio.py: export chunk assembler, envelope load, provenance (only stricter), inbox text, companion routes.

Run: python3 -I companion/test_saveio.py
"""
import urllib.error, urllib.parse, datetime, hashlib, json, os, sys, tempfile, threading, unittest, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import saveio, logwatch

PAYLOAD = "gs1|valve|valve/c1a1|2|29000000|1|ld|ab12\nPlayer|85|20|1|0|0|1|1.17,2.9|9.40\n\u00e4\u00f6 \u2603"


def chunks(payload, sid="a1b2c3d4", game="hl", kind="slot", slot="1", prov="g", size=40, tc=None):
    b = saveio.b64u_encode(payload)
    parts = [b[i:i + size] for i in range(0, len(b), size)] or [""]
    tc = tc or saveio.crc32_hex(b)
    return ["x1 %s %d %d %s %s %s %s %s %s %s" % (sid, i, len(parts), saveio.crc32_hex(p), tc, game, kind, slot, prov, p)
            for i, p in enumerate(parts)]


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = [1000.0]
        self.asm = saveio.Assembler(self.d, lambda m: None, clock=lambda: self.t[0])

    def feed_all(self, lines):
        out = None
        for l in lines:
            out = self.asm.feed(l) or out
        return out

    def test_roundtrip_out_of_order_and_repeats(self):
        ls = chunks(PAYLOAD)
        self.assertGreater(len(ls), 2)
        order = ls[::-1] + ls[:1]                                 # reversed + a repeat
        p = self.feed_all(order)
        env = json.load(open(p, encoding="utf-8"))
        self.assertEqual(env["payload"], PAYLOAD)
        self.assertEqual(env["payload_sha256"], hashlib.sha256(PAYLOAD.encode()).hexdigest())
        self.assertEqual(env["provenance"]["source"], "gsvr-export")
        self.assertEqual(env["provenance"]["chain"], ["gsvr-export"])
        self.assertTrue(p.startswith(os.path.join(self.d, "hl")))
        self.assertEqual(self.asm.last["game"], "hl")

    def test_never_overwrites(self):
        p1, p2 = self.feed_all(chunks(PAYLOAD)), self.feed_all(chunks(PAYLOAD))
        self.assertNotEqual(p1, p2)
        self.assertTrue(os.path.exists(p1) and os.path.exists(p2))

    def test_bad_crc_total_and_meta_dropped(self):
        ls = chunks(PAYLOAD)
        bad = ls[0].replace(" a1b2c3d4 0 ", " a1b2c3d4 0 ")[:-1] + ("A" if not ls[0].endswith("A") else "B")
        self.assertIsNone(self.feed_all([bad] + ls[1:]))          # chunk crc mismatch: set never completes
        self.assertIsNone(self.feed_all(chunks(PAYLOAD, sid="ffff0000", tc="00000000")))     # total crc mismatch
        self.assertEqual(os.listdir(self.d), [])
        for g, k, s, pv in (("../x", "slot", "1", "g"), ("hl", "evil", "1", "g"), ("hl", "slot", "12", "g"), ("hl", "slot", "1", "z"), ("hl", "slot", "1", "o12")):
            self.assertIsNone(saveio.parse_chunk(chunks(PAYLOAD, game=g, kind=k, slot=s, prov=pv)[0]), (g, k, s, pv))
        self.assertIsNone(saveio.parse_chunk("x1 a 0 1 00000000 00000000 hl slot 1 g "))      # crc of "" is 0 but too short n? valid shape, wrong crc
        self.assertIsNone(saveio.parse_chunk("x1 a 5 3 00000000 00000000 hl slot 1 g x"))     # i >= n
        self.assertIsNone(saveio.parse_chunk("x1 a 0 999 00000000 00000000 hl slot 1 g x"))   # n > MAX_CHUNKS

    def test_ttl_and_set_cap(self):
        ls = chunks(PAYLOAD)
        self.asm.feed(ls[0])
        self.t[0] += saveio.SET_TTL + 1
        self.assertIsNone(self.feed_all(ls[1:]))                  # first chunk expired: incomplete
        for k in range(10):
            self.asm.feed(chunks(PAYLOAD, sid="s%d" % k)[0])
        self.assertLessEqual(len(self.asm.sets), saveio.MAX_SETS)

    def test_oversize_payload_dropped(self):
        big = "x" * (saveio.MAX_PAYLOAD + 10)
        self.assertIsNone(self.feed_all(chunks(big, size=1200)[:saveio.MAX_CHUNKS]))

    def test_provenance_only_stricter(self):
        m = saveio.prov_merge
        order = ["g", "x00000000000000", "o1a2b3c4d261201", "e"]
        for i, a in enumerate(order):
            for j, b in enumerate(order):
                r = m(a, b)
                self.assertGreaterEqual(saveio.prov_rank(r), max(saveio.prov_rank(a), saveio.prov_rank(b)), (a, b))
        self.assertEqual(m("o1a2b3c4d261201", "g"), "o1a2b3c4d261201")        # saving over an imported slot never cleans it
        self.assertEqual(m("g", "o1a2b3c4d261201"), "o1a2b3c4d261201")
        self.assertEqual(m("g", "garbage"), "e")                              # unknown = edited-unknown
        self.assertEqual(m("", ""), "e")

    def _envfile(self, mutate=None, prov="g"):
        env = saveio.build_envelope("hl", "slot", "1", prov, PAYLOAD)
        if mutate:
            mutate(env)
        p = os.path.join(self.d, "t.gsvrsave")
        json.dump(env, open(p, "w", encoding="utf-8"))
        return p

    def test_import_intact_is_x_and_never_clean(self):
        env = saveio.load_envelope(self._envfile())
        self.assertTrue(env["provenance"]["intact"])
        pv = saveio.import_prov(env, now=datetime.datetime(2026, 12, 2))
        self.assertEqual(pv[0], "x")
        self.assertRegex(pv, saveio.PROV_RE.pattern)
        self.assertTrue(pv.endswith("261202"))

    def test_import_tampered_becomes_edited(self):
        def tamper(e): e["payload"] += "\nEvil|999|999"
        env = saveio.load_envelope(self._envfile(tamper))
        self.assertFalse(env["provenance"]["intact"])
        self.assertEqual(saveio.import_prov(env), "e")
        env = saveio.load_envelope(self._envfile(lambda e: e["provenance"].update(world_prov="g-clean-please")))
        self.assertEqual(saveio.import_prov(env), "e")

    def test_import_original_stays_o(self):
        env = saveio.from_original("hl", "slot", "2", PAYLOAD, b"JSAV....", "C:/x/y/save1.sav", datetime.datetime(2026, 12, 1))
        self.assertEqual(env["provenance"]["origin_file"]["name"], "save1.sav")
        self.assertEqual(env["provenance"]["world_prov"], "o" + hashlib.sha256(b"JSAV....").hexdigest()[:8] + "261201")
        p = os.path.join(self.d, "o.gsvrsave")
        json.dump(env, open(p, "w"))
        e2 = saveio.load_envelope(p)
        self.assertEqual(saveio.import_prov(e2)[0], "o")                       # re-importing never downgrades to x

    def test_rejects_bad_files(self):
        for mut in (lambda e: e.update(game="../../etc"), lambda e: e.update(kind="zz"), lambda e: e.update(slot="99"),
                    lambda e: e.update(gsvr_save=2), lambda e: e.update(payload=5), lambda e: e.update(payload="x" * (saveio.MAX_PAYLOAD + 1))):
            with self.assertRaises(ValueError):
                saveio.load_envelope(self._envfile(mut))

    def test_inbox_text_roundtrip(self):
        env = saveio.load_envelope(self._envfile())
        txt = saveio.inbox_text(env, "x00000000261202")
        r = saveio.parse_inbox(txt)
        self.assertEqual(r["payload"], PAYLOAD)
        self.assertEqual((r["game"], r["slot"], r["prov"]), ("hl", "1", "x00000000261202"))
        self.assertIsNone(saveio.parse_inbox(txt.replace("len=", "len=1")))
        self.assertIsNone(saveio.parse_inbox(txt + "x"))
        # golden vector shared with the world's GsvrSaveIo (tools/saveio_check.cs): crc32("hello") = 3610a686
        self.assertEqual(saveio.crc32_hex("hello"), "3610a686")
        self.assertEqual(saveio.b64u_encode("\u00e4>?"), "w6Q-Pw")

    def test_logwatch_parse_and_routes(self):
        p = logwatch.parse_line("2026.12.01 10:00:00 Debug      -  [GSVR-SAVEIO] " + chunks("hi")[0])
        self.assertEqual(p[0], "saveio")
        self.assertTrue(p[1].startswith("x1 "))
        self.assertEqual(logwatch.parse_line("[GSVR-SAVE] slot x written")[0:1] if logwatch.parse_line("[GSVR-SAVE] slot x written") else None, None)

    def test_routes_end_to_end(self):
        import companion, http.server, types
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.d, steam_root=None, mods=None, no_war3=True,
                                  war3_root=None, war3_maps=None, cache_dir=os.path.join(self.d, "cache"), world_allow=None, relay_url="",
                                  vrchat_log_dir=None, wait_max=0, save_dir=os.path.join(self.d, "sv"), http_log=None)
        st = companion.State(a)
        st.world_ok = True
        for l in chunks(PAYLOAD):                       # the log line path: parse_line -> handle
            st.handle(*logwatch.parse_line("[GSVR-SAVEIO] " + l))
        files = [f for _r, _d, fs in os.walk(os.path.join(self.d, "sv")) for f in fs]
        self.assertEqual(len(files), 1)
        st.world_ok = False
        st.handle(*logwatch.parse_line("[GSVR-SAVEIO] " + chunks(PAYLOAD, sid="zz")[0]))
        self.assertEqual(len(st.save_asm.sets), 0)       # outside an allowed world nothing is collected
        st.world_ok = True
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), companion.make_handler(st))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def get(path, gui=False):
            rq = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers={"Host": "127.0.0.1:%d" % port, **({"X-GSVR-Gui": "1"} if gui else {})})
            try:
                with urllib.request.urlopen(rq, timeout=5) as r:
                    return r.status, r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()
        try:
            self.assertEqual(get("/save/inbox.txt")[0], 404)
            env_path = os.path.join(self.d, "e.gsvrsave")
            with open(env_path, "w", encoding="utf-8") as fh:
                json.dump(saveio.build_envelope("hl", "slot", "2", "g", PAYLOAD), fh)
            q = "/save/import?file=" + urllib.parse.quote(env_path) + "&slot=3"
            self.assertEqual(get(q)[0], 403)                            # not the GUI
            c, body = get(q, gui=True)
            self.assertEqual(c, 200, body)
            c, txt = get("/save/inbox.txt")
            self.assertEqual(c, 200)
            r = saveio.parse_inbox(txt)
            self.assertEqual((r["slot"], r["payload"], r["prov"][0]), ("3", PAYLOAD, "x"))
            c, body = get("/status.json")
            sj = json.loads(body)
            self.assertEqual(sj["save_inbox"]["game"], "hl")
            self.assertNotIn(self.d, body)                              # no folder path in the world's status
            self.assertEqual(get("/save/import?file=/etc/passwd", gui=True)[0], 400)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
