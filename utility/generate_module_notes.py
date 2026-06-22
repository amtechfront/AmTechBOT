import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
PROJECT_ROOT = "C:/Users/Menao/Desktop/Workspace/Trader_bot"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")

# Get list of files to document
def get_files():
    files = []
    for root, dirs, filenames in os.walk(PROJECT_ROOT):
        # Skip excluded directories
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'venv', 'backups')]
        for f in filenames:
            if f.endswith(('.py', '.html', '.js', '.json')):
                rel_path = os.path.relpath(os.path.join(root, f), PROJECT_ROOT)
                # Normalize to forward slashes for consistency
                rel_path = rel_path.replace('\\', '/')
                files.append(rel_path)
    return sorted(files)

# Extract basic info from file
def analyze_file(filepath):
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

def create_note(filepath):
    responsibility, functions_classes, dependencies = analyze_file(filepath)
    
    # Create note filename: replace path separators and dots with underscores, remove extension
    # First normalize path to use underscores for separators
    note_name = filepath.replace('/', '_').replace('\\', '_').replace('.', '_')
    # Remove trailing underscore if any (shouldn't happen)
    if note_name.endswith('_'):
        note_name = note_name[:-1]
    note_path = os.path.join(MODULES_DIR, f"{note_name}.md")
    
    # Ensure directory exists (though MODULES_DIR should exist)
    os.makedirs(os.path.dirname(note_path), exist_ok=True)
    
    # Build content
    content = f"# {filepath}\n\n"
    content += f"**Caminho:** `{filepath}`\n\n"
    content += f"**Responsabilidade:** {responsibility}\n\n"
    
    if functions_classes:
        content += "**Funções/Classes Principais:**\n"
        for item in functions_classes:
            content += f"- {item}\n"
        content += "\n"
    
    if dependencies:
        content += "**Dependências Internas:**\n"
        for dep in dependencies:
            # Convert dependency to possible wikilink
            # dep might be like 'app.api.coinex_api' -> we need to find the file
            # For simplicity, we'll just link if we can guess the file
            dep_file = dep.replace('.', '/') + '.py'
            if os.path.exists(os.path.join(PROJECT_ROOT, dep_file)):
                dep_note = dep.replace('.', '_').replace('/', '_')
                content += f"- [[{dep_note}]]\n"
            else:
                # Try to find any file with that name
                found = False
                for root, dirs, files in os.walk(PROJECT_ROOT):
                    if '__pycache__' in root or '.git' in root or 'node_modules' in root or 'venv' in root or 'backups' in root:
                        continue
                    for f in files:
                        # Normalize f for comparison
                        f_norm = f.replace('\\', '/')
                        if f_norm == dep.replace('.', '/') + '.py' or f_norm == dep.replace('.', '/') + '.js' or f_norm == dep.replace('.', '/') + '.html' or f_norm == dep.replace('.', '/') + '.json':
                            dep_note = dep.replace('.', '_').replace('/', '_')
                            content += f"- [[{dep_note}]]\n"
                            found = True
                            break
                    if found:
                        break
                if not found:
                    content += f"- {dep} (não encontrado para wikilink)\n"
        content += "\n"
    
    content += "---\n*Nota gerada automaticamente. Atualize com informações mais detalhadas conforme necessário.*\n"
    
    # Write file
    with open(note_path, 'w', encoding='utf-8') as f:
        f.write(content)
    
    return note_path

def main():
    os.makedirs(MODULES_DIR, exist_ok=True)
    files = get_files()
    print(f"Encontrados {len(files)} arquivos para documentar.")
    for f in files:
        note = create_note(f)
        print(f"Criado: {note}")

if __name__ == "__main__":
    main()