import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).parent

class BrandAssetsTests(unittest.TestCase):
    def test_bundled_svg(self):
        ns = '{http://www.w3.org/2000/svg}'
        for name in ('gemini','claude','openai'):
            with self.subTest(name=name):
                root = ET.parse(ROOT/'gnome-extension'/'icons'/(name+'.svg')).getroot()
                self.assertEqual(root.tag, ns+'svg')
                self.assertEqual(root.get('viewBox'),'0 0 24 24')
                self.assertTrue(root.findall('.//'+ns+'path'))
                self.assertNotIn('currentColor', ET.tostring(root,encoding='unicode'))
    def test_extension_metadata(self):
        data=json.loads((ROOT/'gnome-extension'/'metadata.json').read_text())
        self.assertIn('46',data['shell-version'])
        self.assertEqual(data['uuid'],'gnome-ai-quota@local')

if __name__=='__main__': unittest.main()
