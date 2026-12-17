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
