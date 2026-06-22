import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"

WIKILINK_PATTERN = re.compile(r'\[\[([^\]]+)\]\]')

def get_all_note_names():
    names = set()
    for root, dirs, filenames in os.walk(VAULT_ROOT):
        if '.obsidian' in root.split(os.sep):
            continue
        for f in filenames:
            if f.endswith('.md'):
                names.add(f[:-3])
    return names

def extract_original_path_from_note(note_path):
    try:
        with open(note_path, 'r', encoding='utf-8') as f:
            first = f.readline().strip()
    except Exception:
        return None
    if first.startswith('# '):
        return first[2:].strip()
    return None

def fix_note_dependencies(note_filename):
    note_path = os.path.join(MODULES_DIR, note_filename)
    try:
        with open(note_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    except Exception:
        return False
    
    # Find the line with '**Dependências Internas:**'
    in_deps = False
    new_lines = []
    changed = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('**Dependências Internas:**'):
            in_deps = True
            new_lines.append(line)
            continue
        if in_deps:
            if stripped.startswith('- [[') and stripped.endswith(']]'):
                # Extract the link
                match = WIKILINK_PATTERN.search(line)
                if match:
                    link = match.group(1)
                    # Determine what the link should be
                    # The link is expected to be a note name (without .md)
                    # We need to see if there is a note with that name (maybe missing _py suffix)
                    # We'll try to guess the original file from the link?
                    # Instead, we can look at the context: the dependency list is under a note that has a known original path.
                    # We'll get the original path of this note.
                    orig_path = extract_original_path_from_note(note_path)
                    if orig_path:
                        # We don't have a mapping from link to original path easily.
                        # We'll adopt a heuristic: if the link does not end with '_py' and there exists a note with link + '_py', then use that.
                        # Also check for .json, .js, .html variants.
                        # But we can simply check if the link as-is is a note name.
                        if link not in get_all_note_names():
                            # Try adding _py
                            candidate = link + '_py'
                            if candidate in get_all_note_names():
                                new_line = line.replace('[[{}]]'.format(link), '[[{}]]'.format(candidate))
                                new_lines.append(new_line)
                                changed = True
                                continue
                            # Try without any suffix? Already tried.
                            # Try removing _py if it ends with _py? Not needed.
                        # If still not found, we'll keep as is (maybe it's correct)
            # If we encounter an empty line or a line that doesn't start with '-', we assume the deps section ended.
            if not stripped.startswith('-'):
                in_deps = False
        new_lines.append(line)
    if changed:
        try:
            with open(note_path, 'w', encoding='utf-8') as f:
                f.writelines(new_lines)
            return True
        except Exception:
            return False
    return False

def main():
    note_files = [f for f in os.listdir(MODULES_DIR) if f.endswith('.md')]
    fixed = 0
    for f in note_files:
        if fix_note_dependencies(f):
            fixed += 1
            print(f'Fixed: {f}')
    print(f'Total fixed: {fixed}')

if __name__ == "__main__":
    main()