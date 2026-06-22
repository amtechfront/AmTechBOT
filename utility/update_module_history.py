import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
BUGS_DIR = os.path.join(VAULT_ROOT, "02-Bugs-e-Auditorias")
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")

# Pattern to capture wikilinks: [[something]]
WIKILINK_PATTERN = re.compile(r'\[\[([^\]]+)\]\]')

def extract_wikilinks_from_file(filepath):
    """Return set of wikilink targets found in the file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception:
        return set()
    return set(WIKILINK_PATTERN.findall(content))

def get_all_bug_notes():
    """Return list of bug note filenames (without .md) in BUGS_DIR."""
    notes = []
    for f in os.listdir(BUGS_DIR):
        if f.endswith('.md') and f != '_sidebar.md':
            notes.append(os.path.splitext(f)[0])
    return notes

def build_module_history():
    """Map module note name -> list of bug note names that mention it."""
    module_history = {}
    # First, get all module note names (without .md)
    module_notes = {}
    for f in os.listdir(MODULES_DIR):
        if f.endswith('.md'):
            module_notes[os.path.splitext(f)[0]] = f
    
    # For each bug note, find which modules it mentions
    for bug_note in get_all_bug_notes():
        bug_path = os.path.join(BUGS_DIR, bug_note + '.md')
        links = extract_wikilinks_from_file(bug_path)
        for link in links:
            # Normalize link: it should match a module note name
            # Our module notes are named like 'app___init___py' etc.
            if link in module_notes:
                module_history.setdefault(link, []).append(bug_note)
            else:
                # Try to see if link needs adjustment (maybe missing underscores?)
                # We'll just ignore for now
                pass
    return module_history, module_notes

def update_module_note(module_name, bug_list):
    """Append Histórico section to the module note."""
    module_file = os.path.join(MODULES_DIR, module_name + '.md')
    try:
        with open(module_file, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception:
        return False
    
    # If Histórico section already exists, we might want to update it.
    # For simplicity, we'll replace any existing Histórico section or append.
    # Let's look for a section that starts with '## Histórico' or '**Histórico**'
    # We'll just append at the end.
    
    history_section = "\n## Histórico\n\n"
    for bug in sorted(bug_list):
        history_section += f"- [[{bug}]]\n"
    
    # Check if content already ends with something similar to avoid duplicates
    if "## Histórico" in content:
        # Replace existing Histórico section
        # Find the start of the Histórico section
        parts = content.split("## Histórico")
        # Keep everything before it, then add our new section
        content = parts[0] + history_section
    else:
        content += history_section
    
    try:
        with open(module_file, 'w', encoding='utf-8') as f:
            f.write(content)
        return True
    except Exception:
        return False

def main():
    module_history, module_notes = build_module_history()
    print(f"Encontradas {len(module_notes)} notas de módulo.")
    print(f"Mapeado histórico para {len(module_history)} módulos.")
    updated = 0
    for module_name, bug_list in module_history.items():
        if update_module_note(module_name, bug_list):
            updated += 1
            print(f"Atualizado: {module_name} com {len(bug_list)} links históricos")
    print(f"Total de notas atualizadas: {updated}")

if __name__ == "__main__":
    main()