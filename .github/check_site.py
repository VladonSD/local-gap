"""Refuse to publish stale, incomplete or mismatched outputs."""
import json
from pathlib import Path
from datetime import datetime, timezone
from html.parser import HTMLParser

root = Path('docs')
data = json.loads((root/'data/gap.json').read_text())
if data['as_of'] != datetime.now(timezone.utc).date().isoformat():
    raise ValueError('Expected a fresh UTC snapshot')
if [t['id'] for t in data['tiers']] != ['32gb', '128gb', '512gb', 'any']:
    raise ValueError('Missing hardware tier')
for tier in data['tiers']:
    scores = {s['id'] for s in tier['scales']}
    if not {'eci', 'arena-text', 'arena-webdev'} <= scores or len(scores) < 5:
        raise ValueError(f"Incomplete scales for {tier['id']}: {scores}")
    if not tier['segments'] or tier['now']['lag_days'] < 0:
        raise ValueError('Invalid history')
class Embedded(HTMLParser):
    active = False
    content = ''
    def handle_starttag(self, tag, attrs):
        self.active = tag == 'script' and dict(attrs).get('id') == 'gap-data'
    def handle_data(self, text):
        if self.active:
            self.content += text
    def handle_endtag(self, tag):
        self.active = False

page = Embedded()
page.feed((root/'index.html').read_text())
if json.loads(page.content) != data:
    raise ValueError('HTML and JSON disagree')
print('Verified', data['as_of'], 'and all four hardware tiers')

from xml.etree import ElementTree as ET
import tomllib
from urllib.parse import urljoin

site = tomllib.loads(Path('config.toml').read_text())['site']['site_url']
html = (root/'index.html').read_text()
if html.count('rel="canonical"') != 1 or f'rel="canonical" href="{site}"' not in html:
    raise ValueError('Canonical URL mismatch')
if 'noindex' in html.lower() or 'Sitemap: ' + urljoin(site, 'sitemap.xml') not in (root/'robots.txt').read_text():
    raise ValueError('Check crawler directives')
tree = ET.parse(root/'sitemap.xml')
if tree.findtext('.//{*}loc') != site or tree.findtext('.//{*}lastmod') != data['as_of']:
    raise ValueError('Outdated sitemap')
if (root/'assets/preview.png').read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
    raise ValueError('Missing share image')

locations = {n.text for n in tree.findall('.//{*}loc')}
for slug in ('office', 'speed', 'videos'):
    report = (root/slug/'index.html').read_text()
    expected = urljoin(site, slug + '/')
    if expected not in locations or f'rel="canonical" href="{expected}"' not in report:
        raise ValueError(f'Missing report URL for {slug}')
