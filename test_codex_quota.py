import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from codex_quota import parse_limits, read_limits, encode_buckets, decode_buckets
from panel_visual import panel_groups, short_name
from quota_core import History

SNAP = {'rateLimits': {'limitId':'codex', 'primary':{'usedPercent':25,'windowDurationMins':300,'resetsAt':2000000000},
                     'secondary':{'usedPercent':81,'windowDurationMins':10080,'resetsAt':2000001000}}}

class CodexTests(unittest.TestCase):
    def test_windows(self):
        b=parse_limits(SNAP)
        self.assertEqual([x.window for x in b],['5h','weekly'])
        self.assertEqual(b[0].fraction,.75)
        self.assertAlmostEqual(b[1].fraction,.19)
        self.assertEqual(decode_buckets(encode_buckets(b)),b)
    def test_multiple_and_no_duplicate_legacy(self):
        data={**SNAP,'rateLimitsByLimitId':{'codex':SNAP['rateLimits'],
              'extra':{'limitName':'Extra','primary':{'usedPercent':50,'windowDurationMins':60}}}}
        b=parse_limits(data)
        self.assertEqual(len(b),3)
        self.assertEqual(b[-1].window,'60m')
        self.assertEqual(short_name(b[0].group),'O')
    def test_missing_and_invalid(self):
        for data in ({}, {'rateLimits':{'primary':{'usedPercent':101}}},
                     {'rateLimits':{'primary':{'usedPercent':True}}}):
            with self.assertRaises(ValueError): parse_limits(data)
        b=parse_limits({'rateLimits':{'primary':{'usedPercent':0,'windowDurationMins':300}}})
        self.assertEqual(b[0].fraction,1); self.assertIsNone(b[0].reset)
    def test_panel_history(self):
        b=parse_limits(SNAP)
        with tempfile.TemporaryDirectory() as d:
            h=History(Path(d)/'history.sqlite3'); h.record(b,1900000000)
            groups=panel_groups(b,h,1900000000,6)
            self.assertEqual(groups[0]['short'],'O')
            self.assertEqual(groups[0]['cells'][0]['window'],'weekly')
            self.assertEqual(groups[0]['cells'][1]['history'][-1],.75)
            h.close()
    def test_rpc_handshake(self):
        with tempfile.TemporaryDirectory() as d:
            fake=Path(d)/'codex'
            fake.write_text('''#!/usr/bin/env python3
import json,sys
for line in sys.stdin:
    msg=json.loads(line)
    if 'id' not in msg: continue
    method=msg['method']
    if method=='initialize': result={}
    elif method=='account/read': result={'account':{'type':'chatgpt'}}
    elif method=='account/rateLimits/read':
        result={'rateLimits':{'primary':{'usedPercent':42,'windowDurationMins':300}}}
    else: raise SystemExit(2)
    print(json.dumps({'id':msg['id'],'result':result}),flush=True)
''')
            fake.chmod(0o755)
            self.assertEqual(read_limits(str(fake))['rateLimits']['primary']['usedPercent'],42)

if __name__=='__main__': unittest.main()
