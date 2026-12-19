import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
from quota_core import parse_usage, countdown, restored, History, panel_summary

FIXTURE={'status':'SUCCESS','command':{'name':'usage','data':{'groups':[
 {'name':'Gemini Models','description':'Gemini 4 Neon, Gemini 4 Carbon','buckets':[
 {'id':'gemini-weekly','name':'Weekly Limit Remaining','window':'weekly','remaining_fraction':0,'reset_time':'2026-12-17T01:05:13Z'},
 {'id':'gemini-5h','name':'Five Hour Limit Remaining','window':'5h','disabled':True,'remaining_fraction':.9069207310676575}]},
 {'name':'Claude and GPT models','buckets':[
 {'id':'3p-weekly','name':'Weekly Limit Remaining','window':'weekly','remaining_fraction':0,'reset_time':'2026-12-17T16:11:44Z'},
 {'id':'3p-5h','name':'Five Hour Limit Remaining','window':'5h','disabled':True,'remaining_fraction':1}]}]}}}

class CoreTests(unittest.TestCase):
    def setUp(self): self.buckets=parse_usage(json.dumps(FIXTURE))
    def test_quota_values(self):
        self.assertEqual(len(self.buckets),4)
        self.assertEqual(self.buckets[0].fraction,0)
        self.assertTrue(self.buckets[1].disabled)
        self.assertAlmostEqual(self.buckets[1].fraction,.9069207310676575)
        self.assertIsNone(self.buckets[1].reset)
        self.assertEqual(self.buckets[3].fraction,1)
    def test_time_conversion(self):
        t=self.buckets[0].reset.astimezone(timezone(timedelta(hours=-3)))
        self.assertEqual(t.isoformat(),'2026-12-16T22:05:13-03:00')
        self.assertEqual(countdown(t,t-timedelta(seconds=75)),'1m 15s')
        self.assertIn('awaiting',countdown(t,t))
        self.assertIn('unavailable',countdown(None))
    def test_notifications(self):
        old=self.buckets[0]; now=old.reset+timedelta(seconds=1)
        self.assertTrue(restored(old,replace(old,fraction=1,reset=now+timedelta(days=7)),now))
        self.assertFalse(restored(old,old,now))
        self.assertFalse(restored(old,replace(old,fraction=1,disabled=True),now))
        self.assertFalse(restored(self.buckets[1],replace(self.buckets[1],disabled=False),now))
        partial=replace(old,fraction=.2)
        self.assertTrue(restored(partial,replace(partial,fraction=.8,reset=now+timedelta(days=7)),now))
        self.assertFalse(restored(partial,replace(partial,fraction=.8),now))
    def test_bad_responses(self):
        for raw in ('bad', '{}', '{"status":"ERROR"}', '{"status":"SUCCESS","command":{"name":"other"}}'):
            with self.assertRaises(ValueError): parse_usage(raw)
    def test_unknown_fraction(self):
        raw=json.loads(json.dumps(FIXTURE)); del raw['command']['data']['groups'][0]['buckets'][0]['remaining_fraction']
        self.assertIsNone(parse_usage(json.dumps(raw))[0].fraction)
    def test_invalid_fraction(self):
        raw=json.loads(json.dumps(FIXTURE)); raw['command']['data']['groups'][0]['buckets'][0]['remaining_fraction']=1.2
        with self.assertRaises(ValueError): parse_usage(json.dumps(raw))
    def test_panel_summary(self):
        self.assertEqual(panel_summary(self.buckets),'G 0%/—  |  C 0%/—')
        active=[replace(self.buckets[0],fraction=.012),replace(self.buckets[1],disabled=False,fraction=.915),*self.buckets[2:]]
        self.assertEqual(panel_summary(active),'G 1.2%/91.5%  |  C 0%/—')
        self.assertTrue(panel_summary(active,True).startswith('! '))
        self.assertEqual(panel_summary([]),'AG …')
        self.assertIn('100%',panel_summary([replace(active[0],fraction=1)]))
    def test_history(self):
        with tempfile.TemporaryDirectory() as d:
            history=History(Path(d)/'history.sqlite3'); now=2_000_000_000
            history.record(self.buckets,now-91*86400); history.record(self.buckets,now-300); history.record(self.buckets,now)
            self.assertEqual(len(history.keys()),4)
            points=history.series(self.buckets[1].key,0)
            self.assertEqual(len(points),2); self.assertEqual(points[1][2],1)
            history.record(self.buckets,now); self.assertEqual(len(history.series(self.buckets[0].key,0)),2)
            history.close()

if __name__=='__main__': unittest.main()
