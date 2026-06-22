import os
import re

VAULT_ROOT = "C:/Users/Menao/Desktop/Workspace/amtechobsidian/AmTechV"
MODULES_DIR = os.path.join(VAULT_ROOT, "01-Modulos")
INDEX_FILE = os.path.join(VAULT_ROOT, "00-Visao-Geral/indice.md")

def get_module_notes():
    """Return list of (note_filename, note_path) for .md files in MODULES_DIR."""
    notes = []
    for f in os.listdir(MODULES_DIR):
        if f.endswith('.md'):
            notes.append((f, os.path.join(MODULES_DIR, f)))
    return notes

def extract_responsibility(filepath):
    """Extract the responsibility line from a module note."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception:
        return "Responsabilidade não disponível."
    
    # Look for the line that starts with **Responsabilidade:**
    match = re.search(r'\*\*Responsabilidade:\*\*\s*([^\n]+)', content)
    if match:
        return match.group(1).strip()
    return "Responsabilidade não disponível."

def get_module_layer(filename):
    """Determine the layer/category based on the original file path.
    The note filename is like 'app___init___py.md' etc.
    We need to map back to the original path to determine layer.
    But we can approximate by the prefix.
    """
    # Remove .md
    name = filename[:-3]
    # Replace underscores with dots or slashes to guess original
    # This is tricky. Instead, we can look at the note content for the original path.
    # Each note starts with "# {filepath}" on the first line.
    # Let's read the note to get the original path.
    pass

def extract_original_path(filepath):
    """Extract the original file path from the note's first line."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            first_line = f.readline().strip()
    except Exception:
        return None
    # First line should be "# {filepath}"
    if first_line.startswith('# '):
        return first_line[2:].strip()
    return None

def categorize_by_layer(original_path):
    """Categorize based on original path."""
    if not original_path:
        return "Outros"
    if original_path.startswith('app/'):
        if original_path.startswith('app/database/'):
            return 'Banco de Dados'
        elif original_path.startswith('app/dashboard/'):
            return 'Dashboard'
        elif original_path.startswith('app/api/'):
            return 'API'
        elif original_path.startswith('app/bot/'):
            return 'Bot de Trading'
        elif original_path.startswith('app/engine/'):
            return 'Engine'
        elif original_path.startswith('app/security.py'):
            return 'Segurança'
        elif original_path.startswith('app/utils/'):
            return 'Utilitários'
        elif original_path == 'app/__init__.py':
            return 'Aplicação Flask'
        else:
            return 'Outros - app/'
    elif original_path.startswith('backtest_analysis/'):
        return 'Backtesting e Análise'
    elif original_path.startswith('static/js/'):
        return 'Frontend JavaScript'
    elif original_path.startswith('bot_watcher.py'):
        return 'Watcher do Bot'
    elif original_path.startswith('monte_carlo_pump_detailed.py'):
        return 'Simulação Monte Carlo'
    elif original_path.startswith('generate_module_notes.py'):
        return 'Scripts de Documentação'
    elif original_path.startswith('update_module_history.py'):
        return 'Scripts de Documentação'
    else:
        return 'Raiz do Projeto'

def main():
    notes = get_module_notes()
    # Build list of (original_path, note_filename, responsibility)
    module_info = []
    for note_filename, note_path in notes:
        original_path = extract_original_path(note_path)
        responsibility = extract_responsibility(note_path)
        module_info.append((original_path, note_filename, responsibility))
    
    # Group by layer
    layers = {}
    for original_path, note_filename, responsibility in module_info:
        layer = categorize_by_layer(original_path)
        layers.setdefault(layer, []).append((original_path, note_filename, responsibility))
    
    # Write index
    with open(INDEX_FILE, 'w', encoding='utf-8') as f:
        f.write('# Índice dos Módulos\n\n')
        f.write('Lista de todos os módulos do projeto organizados por camada.\n\n')
        
        # Sort layers by name (custom order maybe)
        layer_order = [
            'Aplicação Flask',
            'Banco de Dados',
            'Dashboard',
            'API',
            'Bot de Trading',
            'Engine',
            'Segurança',
            'Utilitários',
            'Backtesting e Análise',
            'Frontend JavaScript',
            'Watcher do Bot',
            'Simulação Monte Carlo',
            'Scripts de Documentação',
            'Raiz do Projeto',
            'Outros'
        ]
        # Add any missing layers at the end
        all_layers = list(layers.keys())
        for layer in layer_order:
            if layer in all_layers:
                all_layers.remove(layer)
        layer_order.extend(all_layers)
        
        for layer in layer_order:
            if layer not in layers:
                continue
            f.write(f'## {layer}\n\n')
            # Sort by original path
            for original_path, note_filename, responsibility in sorted(layers[layer], key=lambda x: x[0] or ''):
                # Remove .md from note_filename for wikilink
                wikilink = note_filename[:-3] if note_filename.endswith('.md') else note_filename
                f.write(f'- [[{wikilink}]]: `{original_path}` - {responsibility}\n')
            f.write('\n')
        
        f.write('---\n')
        f.write('## Arquitetura geral\n\n')
        f.write('O projeto Trader_bot é uma aplicação **Flask monolítica** (sem Application Factory ou blueprints ativos) com backend em Python, frontend em HTML/CSS/JS, e banco de dados SQLite. A estrutura principal inclui:\n')
        f.write('- **app/**: Contém os módulos principais (api, bot, dashboard, database, engine, security, utils)\n')
        f.write('- **dashboard/**: Templates HTML e rotas do painel de controle\n')
        f.write('- **database/**: Gerenciamento de SQLite com suporte a WAL mode e cache\n')
        f.write('- **static/js/**: Scripts JavaScript para interatividade\n')
        f.write('- **backtest_analysis/**: Módulos para backtesting de estratégias\n')
        f.write('- **bot_watcher.py**: Processo separado para monitoramento e execução do bot\n')
        f.write('- **Configuração de risco**: Conservadora, com limites de exposição e stop loss baseado em ATR\n')
        f.write('- **Estado atual**: Não implementa Application Factory pattern (discutido na FASE 6, pendente em 05-Backlog/refactor-application-factory).\n')
    
    print(f'Índice criado em {INDEX_FILE}')

if __name__ == "__main__":
    main()