"""Ped2 routing, independent validation and input-derived cache keys; synthetic only."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'companion'),str(ROOT/'tools')]
import gtavc
from gta_rw.test_ped_vat import fixture
from gta_rw.ped_vat import pack


class Peds(unittest.TestCase):
    def test_cache_routes_validation_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst=fixture(tmp)
            builder=gtavc.PackBuilder(converter=str(ROOT/'tools/gtavc_pack.py'),frozen=False)
            spec='gtavc.ped2.person'
            self.assertEqual(gtavc.parse_spec(spec),('ped2','person'))
            self.assertEqual(gtavc.parse_batch(spec+',ped2.player'),[spec,'gtavc.ped2.player'])
            for bad in ('gtavc.ped2../x','gtavc.ped2.a/b','gtavc.ped2.'+'a'*25): self.assertIsNone(gtavc.parse_spec(bad))
            self.assertTrue(builder.cache_key(tmp,spec,tmp)[1].endswith('.json'))
            for rel in ('anim/ped.ifp','data/default.ide','data/pedgrp.dat','models/gta3.img','models/gta3.dir'):
                before=builder.cache_key(tmp,spec,tmp)[0]
                p=Path(tmp)/rel; st=p.stat(); os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns+1000000)); gtavc.invalidate_inputs()
                self.assertNotEqual(before,builder.cache_key(tmp,spec,tmp)[0],rel)
            doc=pack(inst,'person'); out=Path(tmp)/'ped.json'; out.write_text(json.dumps(doc))
            self.assertGreater(gtavc.validate_pack(str(out),spec),0)
            with self.assertRaises(RuntimeError): gtavc.validate_pack(str(out),"gtavc.ped2.player")
            doc['clips'][0]['frames']=999999; out.write_text(json.dumps(doc))
            with self.assertRaises(RuntimeError): gtavc.validate_pack(str(out))
            with patch.object(builder,'hit',return_value=None),patch.object(builder,'_build_many',return_value={}) as build:
                builder.build_many(tmp,[spec],tmp); self.assertEqual(build.call_args.args[1],[spec])
            maps=gtavc.build_index({'gtavc':{'allowed':True,'game_root':tmp}})['gtavc']['maps']
            self.assertIn('ped2.person',maps); self.assertIn('ped2.player',maps)
            self.assertNotEqual(gtavc.source_version(str(ROOT/'tools')),'g-unknown')

if __name__=='__main__': unittest.main()
