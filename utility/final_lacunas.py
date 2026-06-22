import os

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")
LACUNAS_FILE = os.path.join(VAULT_ROOT, "05-Backlog/lacunas.md")

def get_project_files():
    files = []
    for root, dirs, filenames in os.walk(PROJECT_ROOT):
        # Skip excluded directories
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
        for f in filenames:
            if f.endswith(('.py', '.html', '.js', '.json')):
                rel_path = os.path.relpath(os.path.join(root, f), PROJECT_ROOT)
                rel_path = rel_path.replace('\\', '/')
                files.append(rel_path)
    return files

def get_note_name_from_path(filepath):
    name = filepath.replace('/', '_').replace('\\', '_').replace('.', '_')
    if name.endswith('_'):
        name = name[:-1]
    return name

def find_missing_notes():
    project_files = get_project_files()
    missing = []
    for f in project_files:
        note_name = get_note_name_from_path(f) + '.md'
        note_path = os.path.join(MODULES_DIR, note_name)
        if not os.path.exists(note_path):
            missing.append(f)
    return missing

def get_all_note_names():
    names = set()
    for root, dirs, filenames in os.walk(VAULT_ROOT):
        if '.obsidian' in root.split(os.sep):
            continue
        for f in filenames:
            if f.endswith('.md'):
                names.add(f[:-3])
    return names

def find_broken_wikilinks():
    existing_notes = get_all_note_names()
    broken = []
    for root, dirs, filenames in os.walk(VAULT_ROOT):
        if '.obsidian' in root.split(os.sep):
            continue
        for f in filenames:
            if f.endswith('.md'):
                file_path = os.path.join(root, f)
                try:
                    with open(file_path, 'r', encoding='utf-8') as fp:
                        content = fp.read()
                except Exception:
                    continue
                # Find all occurrences of [[something]]
                pos = 0
                while True:
                    start = content.find('[[' , pos)
                    if start == -1:
                        break
                    end = content.find(']]', start + 2)
                    if end == -1:
                        break
                    link = content[start+2:end]
                    if link not in existing_notes:
                        broken.append((file_path, link))
                    pos = end + 2
    return broken

def find_todo_fixme():
    todo_list = []
    for root, dirs, filenames in os.walk(PROJECT_ROOT):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
        for f in filenames:
            if f.endswith(('.py', '.html', '.js', '.json')):
                file_path = os.path.join(root, f)
                try:
                    with open(file_path, 'r', encoding='utf-8') as fp:
                        lines = fp.readlines()
                except Exception:
                    continue
                for i, line in enumerate(lines):
                    line_stripped = line.strip()
                    if line_stripped.startswith('# TODO') or line_stripped.startswith('# FIXME') or line_stripped.startswith('// TODO') or line_stripped.startswith('// FIXME'):
                        todo_list.append((file_path, i+1, line_stripped))
    return todo_list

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
            f.write('Nenhuma lacuna encontrada - todos os arquivos do projeto possuem nota.\n\n')
        
        if broken:
            f.write('## Notas com wikilinks quebrados (referenciam notas inexistentes)\n\n')
            for file_path, link in sorted(broken, key=lambda x: x[0]):
                rel_to_vault = os.path.relpath(file_path, VAULT_ROOT)
                f.write(f'- Em `{rel_to_vault}`: wikilink `[[{link}]]` não aponta para nenhuma nota existente\n')
            f.write('\n')
        else:
            f.write('## Notas com wikilinks quebrados\n\n')
            f.write('Nenhum wikilink quebrado encontrado.\n\n')
        
        if todo:
            f.write('## Comentários TODO/FIXME encontrados no código-fonte\n\n')
            for file_path, line_num, line_content in sorted(todo, key=lambda x: (x[0], x[1])):
                rel_to_project = os.path.relpath(file_path, PROJECT_ROOT)
                if len(line_content) > 100:
                    line_content = line_content[:97] + '...'
                f.write(f'- `{rel_to_project}:{line_num}` {line_content}\n')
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