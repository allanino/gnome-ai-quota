import tempfile
import unittest
import json
import os
from dataclasses import replace
from pathlib import Path
from quota_core import History,parse_usage
from panel_visual import history_bins,panel_groups,read_settings,read_provider_settings,atomic_json,graphical_active
from test_quota_core import FIXTURE

class VisualTests(unittest.TestCase):
    def test_bins_no_interpolation(self):
        # Four bins over one hour, with disabled data and a gap.
        self.assertEqual(history_bins([(0,.8,False),(100,.7,False),(1000,.9,True),(3600,0,False)],3600,1,4),[.7,None,None,0])
    def test_disabled_latest_sample(self):
        self.assertEqual(history_bins([(100,.9,False),(110,1,True)],3600,1,4),[None]*4)
    def test_order_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            h=History(Path(d)/'history.sqlite3'); b=parse_usage(json.dumps(FIXTURE)); now=2_000_000_000
            h.record(b,now)
            groups=panel_groups([b[1],b[0],b[2]],h,now,6)
            self.assertEqual(groups[0]['source'], 'antigravity')
            self.assertEqual(groups[0]['source_label'], 'Antigravity')
            self.assertEqual([c['window'] for c in groups[0]['cells']],['weekly','5h'])
            self.assertEqual(groups[0]['cells'][0]['history'][-1],0)
            self.assertTrue(groups[0]['cells'][1]['disabled'])
            self.assertIsNone(groups[0]['cells'][1]['history'][-1])
            self.assertIsNone(groups[1]['cells'][1]['fraction']);h.close()
    def test_codex_source(self):
        from panel_visual import source_label
        self.assertEqual(source_label('codex'), 'Codex')
        self.assertEqual(source_label('claude-code'), 'Claude Code')
    def test_preferences(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); self.assertEqual(read_settings(p),('meters',6))
            atomic_json(p/'panel-settings.json',{'mode':'sparklines','hours':24})
            self.assertEqual(read_settings(p),('sparklines',24))
            atomic_json(p/'panel-settings.json',{'mode':'broken','hours':0})
            self.assertEqual(read_settings(p),('meters',6))
            self.assertTrue(read_provider_settings(p)['codex']['show_in_panel'])
            atomic_json(p/'panel-settings.json',{'providers':{'codex':{'enabled':False,'show_in_panel':False}}})
            self.assertEqual(read_provider_settings(p)['codex'],{'enabled':False,'show_in_panel':False})
            self.assertTrue(read_provider_settings(p)['antigravity']['enabled'])
    def test_heartbeat(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); self.assertFalse(graphical_active(p,100))
            f=p/'panel-heartbeat';f.touch();os.utime(f,(100,100))
            self.assertTrue(graphical_active(p,105));self.assertFalse(graphical_active(p,112))

if __name__=='__main__': unittest.main()
