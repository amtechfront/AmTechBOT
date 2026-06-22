import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
WIKILINK_PATTERN = re.compile(r'\[\[([^\]]+)\]\]')

# Get all existing note names (without .md)
existing = set()
for root, dirs, files in os.walk(VAULT_ROOT):
    if '.obsidian' in root.split(os.sep):
        continue
    for f in files:
        if f.endswith('.md'):
            existing.add(f[:-3])

# Check all notes for broken wikilinks
broken = []
for root, dirs, files in os.walk(VAULT_ROOT):
    if '.obsidian' in root.split(os.sep):
        continue
    for f in files:
        if f.endswith('.md'):
            path = os.path.join(root, f)
            try:
                with open(path, 'r', encoding='utf-8') as fp:
                    content = fp.read()
            except Exception:
                continue
            for link in WIKILINK_PATTERN.findall(content):
                if link not in existing:
                    broken.append((path, link))

print("Broken wikilinks:", len(broken))
for path, link in broken:
    rel = os.path.relpath(path, VAULT_ROOT)
    print(f'{rel}: [[{link}]]')