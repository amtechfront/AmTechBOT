import os

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")

# Get inventory files
inv_files = set()
for root, dirs, files in os.walk(PROJECT_ROOT):
    dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
    for f in files:
        if f.endswith(('.py', '.html', '.js', '.json')):
            rel = os.path.relpath(os.path.join(root, f), PROJECT_ROOT)
            rel = rel.replace('\\', '/')
            inv_files.add(rel)

# Get notes that correspond to inventory files
note_map = {}
for f in os.listdir(MODULES_DIR):
    if f.endswith('.md'):
        path = os.path.join(MODULES_DIR, f)
        try:
            with open(path, 'r', encoding='utf-8') as fp:
                first = fp.readline().strip()
        except Exception:
            continue
        if first.startswith('# '):
            orig = first[2:].strip()
            note_map[orig] = f[:-3]

missing = [f for f in inv_files if f not in note_map]
print("Missing notes:", len(missing))
for m in missing:
    print(m)