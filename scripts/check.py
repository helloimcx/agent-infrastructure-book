"""Check internal Markdown links, registry references and SVG syntax (offline)."""
import json, re, sys
from pathlib import Path
import xml.etree.ElementTree as ET
from urllib.parse import unquote
root = Path(__file__).resolve().parents[1]
docs = root / 'docs'
errors = []
files = [p for p in docs.rglob('*.md') if '.vitepress' not in p.parts]
for p in files:
    text = p.read_text(encoding='utf-8')
    for url in re.findall(r'\[[^\]\n]*\]\(([^)\s]+)\)', text):
        if url.startswith(('http:', 'https:', 'mailto:', '#')):
            continue
        path = unquote(url.split('#')[0])
        if not path:
            continue
        base = docs / path.lstrip('/') if path.startswith('/') else p.parent / path
        candidates = [base, base / 'index.md', base.with_suffix('.md') if not base.suffix else base, docs / 'public' / path.lstrip('/')]
        if not any(c.is_file() for c in candidates):
            errors.append(f'{p.relative_to(root)} -> {url}')
for f in (root/'registry').glob('*.json'):
    data = json.loads(f.read_text(encoding='utf-8'))
    ids = set()
    for row in data:
        if row['id'] in ids or not (docs / row['page']).is_file():
            errors.append(f'{f.name}: {row}')
        ids.add(row['id'])
for f in docs.rglob('*.svg'):
    ET.parse(f)
if errors:
    print('\n'.join(errors)); sys.exit(1)
print(f'Validated {len(files)} Markdown pages, registry references, and SVG syntax.')
