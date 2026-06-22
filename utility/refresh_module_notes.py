import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")

WIKILINK_PATTERN = re.compile(r'\[\[([^\]]+)\]\]')

def get_module_notes_mapping():
    """Return dict {original_path: note_filename} for notes that have a first line with # {path}."""
    mapping = {}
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
                mapping[orig] = f
    return mapping

def extract_historico(content):
    """Extract the Histórico section if present, return (content_without_historico, historico_section)."""
    # Look for a section starting with '## Histórico'
    parts = re.split(r'\n## Histórico\n', content, maxsplit=1)
    if len(parts) == 2:
        return parts[0], '## Histórico\n' + parts[1]
    else:
        return content, None

def analyze_file(filepath):
    """Same as before but with fixed dependency wikilinks."""
    full_path = os.path.join(PROJECT_ROOT, filepath)
    responsibility = ""
    functions_classes = []
    dependencies = []
    
    try:
        with open(full_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        return f"Erro ao ler o arquivo: {e}", [], []
    
    if filepath.endswith('.py'):
        # Extract classes and functions
        class_pattern = r'^class\s+(\w+)'
        func_pattern = r'^def\s+(\w+)'
        for match in re.finditer(class_pattern, content, re.MULTILINE):
            functions_classes.append(f"Classe: {match.group(1)}")
        for match in re.finditer(func_pattern, content, re.MULTILINE):
            functions_classes.append(f"Função: {match.group(1)}")
        # Extract imports (simple)
        import_pattern = r'^\s*(?:import|from)\s+([\w\.]+)'
        for match in re.finditer(import_pattern, content, re.MULTILINE):
            module = match.group(1)
            # Only consider internal modules (those in our project)
            if not module.startswith(('os', 'sys', 'json', 'datetime', 'flask', 'jwt', 'bcrypt', 'sqlite3', 'threading', 'time', 'requests', 'numpy', 'pandas', 'talib', 'plotly')):
                # Check if it's a local module
                if '/' in module or '.' in module:
                    # Convert to potential file path
                    possible = module.replace('.', '/') + '.py'
                    if os.path.exists(os.path.join(PROJECT_ROOT, possible)):
                        dependencies.append(module)
                    else:
                        # Maybe it's a package
                        pkg_init = os.path.join(PROJECT_ROOT, module.replace('.', '/'), '__init__.py')
                        if os.path.exists(pkg_init):
                            dependencies.append(module)
        # Try to get responsibility from docstring or comments
        # Look for module docstring
        docstring_pattern = r'"""(.*?)"""'
        match = re.search(docstring_pattern, content, re.DOTALL)
        if match:
            responsibility = match.group(1).strip()
            # Limit length
            if len(responsibility) > 200:
                responsibility = responsibility[:200] + "..."
        else:
            # Look for first comment line that might describe purpose
            lines = content.split('\n')
            for line in lines[:10]:
                stripped = line.strip()
                if stripped.startswith('#') and len(stripped) > 10:
                    responsibility = stripped[1:].strip()
                    break
            if not responsibility:
                responsibility = "Responsabilidade não detectada automaticamente."
    elif filepath.endswith('.html'):
        responsibility = "Template HTML para renderização de página."
        # Extract template blocks if any
        if '{%' in content or '{{' in content:
            functions_classes.append("Contém blocos de template Jinja2")
    elif filepath.endswith('.js'):
        responsibility = "Script JavaScript para interatividade no frontend."
        # Extract function names
        func_pattern = r'function\s+(\w+)'
        for match in re.finditer(func_pattern, content):
            functions_classes.append(f"Função: {match.group(1)}")
        # Also look for variable assignments that might be functions
        # var foo = function() {}
        var_func_pattern = r'var\s+(\w+)\s*=\s*function'
        for match in re.finditer(var_func_pattern, content):
            functions_classes.append(f"Função (atribuída a variável): {match.group(1)}")
    elif filepath.endswith('.json'):
        responsibility = "Arquivo de configuração ou dados em formato JSON."
        # Try to parse and see structure
        try:
            import json
            data = json.loads(content)
            if isinstance(data, dict):
                functions_classes.append(f"Chaves de nível superior: {', '.join(list(data.keys())[:5])}")
            elif isinstance(data, list):
                functions_classes.append(f"Array com {len(data)} itens")
        except:
            functions_classes.append("JSON válido (estrutura não analisada)")
    
    # Limit lists
    functions_classes = functions_classes[:10]
    dependencies = dependencies[:10]
    
    return responsibility, functions_classes, dependencies

def create_note_content(filepath, respons, funcs, deps):
    """Generate the note content for a file (without Histórico)."""
    content = f"# {filepath}\n\n"
    content += f"**Caminho:** `{filepath}`\n\n"
    content += f"**Responsabilidade:** {respons}\n\n"
    
    if funcs:
        content += "**Funções/Classes Principais:**\n"
        for item in funcs:
            content += f"- {item}\n"
        content += "\n"
    
    if deps:
        content += "**Dependências Internas:**\n"
        for dep in deps:
            # Convert dependency to wikilink: replace / and . with _
            dep_note = dep.replace('/', '_').replace('.', '_')
            content += f"- [[{dep_note}]]\n"
        content += "\n"
    
    content += "---\n*Nota gerada automaticamente. Atualize com informações mais detalhadas conforme necessário.*\n"
    return content

def main():
    mapping = get_module_notes_mapping()
    print(f"Encontradas {len(mapping)} notas de módulo com mapeamento para arquivos fonte.")
    updated = 0
    for orig_path, note_filename in mapping.items():
        note_path = os.path.join(MODULES_DIR, note_filename)
        # Read existing note to preserve Histórico
        try:
            with open(note_path, 'r', encoding='utf-8') as f:
                existing_content = f.read()
        except Exception:
            print(f"Erro ao ler {note_path}")
            continue
        
        # Extract Histórico
        content_without_historico, historico = extract_historico(existing_content)
        
        # Regenerate note body from source
        respons, funcs, deps = analyze_file(orig_path)
        new_body = create_note_content(orig_path, respons, funcs, deps)
        
        # Combine: new body + histórico (if any)
        if historico:
            new_content = new_body + '\n' + historico
        else:
            new_content = new_body
        
        # Write back
        try:
            with open(note_path, 'w', encoding='utf-8') as f:
                f.write(new_content)
            updated += 1
            # print(f"Atualizado: {note_filename}")
        except Exception as e:
            print(f"Erro ao escrever {note_path}: {e}")
    
    print(f"Total de notas atualizadas: {updated}")

if __name__ == "__main__":
    main()