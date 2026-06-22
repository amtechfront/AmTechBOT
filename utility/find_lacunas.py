import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")
LACUNAS_FILE = os.path.join(VAULT_ROOT, "05-Backlog/lacunas.md")

WIKILINK_PATTERN = re.compile(r'\[\[([^\]]+)\]\]')

def get_inventory_files():
    files = set()
    for root, dirs, filenames in os.walk(PROJECT_ROOT):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
        for f in filenames:
            if f.endswith(('.py', '.html', '.js', '.json')):
                rel_path = os.path.relpath(os.path.join(root, f), PROJECT_ROOT)
                rel_path = rel_path.replace('\\', '/')
                files.add(rel_path)
    return files

def get_module_notes():
    notes = {}
    for f in os.listdir(MODULES_DIR):
        if f.endswith('.md'):
            note_path = os.path.join(MODULES_DIR, f)
            try:
                with open(note_path, 'r', encoding='utf-8') as fp:
                    first = fp.readline().strip()
            except Exception:
                continue
            if first.startswith('# '):
                orig = first[2:].strip()
                notes[orig] = f[:-3]
    return notes

def find_missing_notes():
    inv = get_inventory_files()
    notes = get_module_notes()
    missing = [f for f in inv if f not in notes]
    return missing

def get_all_note_names():
    names = set()
    for root, dirs, files in os.walk(VAULT_ROOT):
        if '.obsidian' in root.split(os.sep):
            continue
        for f in files:
            if f.endswith('.md'):
                names.add(f[:-3])
    return names

def find_broken_wikilinks():
    existing = get_all_note_names()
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
    return broken

def find_todo_fixme():
    todo = []
    for root, dirs, files in os.walk(PROJECT_ROOT):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
        for f in files:
            if f.endswith(('.py', '.html', '.js', '.json')):
                path = os.path.join(root, f)
                try:
                    with open(path, 'r', encoding='utf-8') as fp:
                        content = fp.read()
                except Exception:
                    continue
                # Simple line-by-line search
                lines = content.split('\n')
                for i, line in enumerate(lines):
                    if re.search(r'#\s*TODO|#\s*FIXME|//\s*TODO|//\s*FIXME', line, re.IGNORECASE):
                        todo.append((path, i+1, line.strip()))
    return todo

def main():
    missing = find_missing_notes()
    broken = find_broken_wikilinks()
    todo = find_todo_fixme()
    
    with open(LACUNAS_FILE, 'w', encoding='utf-8') as f:
        f.write('# Lacunas e Pendências\n\n')
        
        if missing:
            f.write('## Arquivos do projeto sem nota correspondente\n\n')
            for file in sorted(missing):
                f.write(f'- `{file}`\n')
            f.write('\n')
        else:
            f.write('## Arquivos do projeto sem nota correspondente\n\n')
            f.write('Nenhuma lacuna encontrada - todos os arquivos do inventário possuem nota.\n\n')
        
        if broken:
            f.write('## Notas com wikilinks quebrados (referenciam notas inexistentes)\n\n')
            for path, link in sorted(broken, key=lambda x: x[0]):
                rel = os.path.relpath(path, VAULT_ROOT)
                f.write(f'- Em `{rel}`: wikilink `[[{link}]]` não encontrado\n')
            f.write('\n')
        else:
            f.write('## Notas com wikilinks quebrados\n\n')
            f.write('Nenhum wikilink quebrado encontrado.\n\n')
        
        if todo:
            f.write('## Comentários TODO/FIXME encontrados no código-fonte\n\n')
            for path, line_num, line in sorted(todo, key=lambda x: (x[0], x[1])):
                rel = os.path.relpath(path, PROJECT_ROOT)
                if len(line) > 100:
                    line = line[:97] + '...'
                f.write(f'- `{rel}:{line_num}` {line}\n')
            f.write('\n')
        else:
            f.write('## Comentários TODO/FIXME\n\n')
            f.write('Nenhum comentário TODO ou FIXME encontrado.\n\n')
        
        f.write('---\n')
        f.write '*Lista gerada automaticamente. Revise e atualize conforme necessário.*\n')
    
    print('Lacunas salvas em', LACUNAS_FILE)
    print('Arquivos sem nota:', len(missing))
    print('Wikilinks quebrados:', len(broken))
    print('TODO/FIXME encontrados:', len(todo))

if __name__ == "__main__":
    main()