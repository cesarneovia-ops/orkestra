# Orkestra — liga/desliga os conectores do Claude Code pelo menu "Conectores" do topo.
#
# Onde o Claude Code guarda isso:
#   - conectores do claude.ai: ~/.claude.json → projects["<pasta>"].disabledMcpServers = ["claude.ai Vercel", ...]
#     (o mesmo que o /mcp faz; vale POR PASTA → aplicamos na pasta de trabalho e em toda subpasta dela registrada)
#   - Claude in Chrome: ~/.claude.json → claudeInChromeDefaultEnabled (global)
#   - claude-artifacts é embutido: não tem liga/desliga, fica fora do menu.
# Vale para sessões NOVAS (ou reabertas); as que já estão abertas seguem como estão.
import json, os, re, subprocess, threading, time
from pathlib import Path

import dados

CLAUDE_JSON = Path.home() / '.claude.json'
APP = Path(__file__).resolve().parent
CACHE = APP / '_dados' / 'conectores.json'      # lista do `claude mcp list` (nome, estado)
BACKUP = APP / '_dados' / 'claude.json.antes_conectores'
CHROME = 'Claude in Chrome'
_trava = threading.Lock()
_atualizando = {'em': 0.0}
_exe = {'claude': str(Path.home() / '.local' / 'bin' / 'claude.exe'), 'env': lambda: dict(os.environ)}


def configurar(claude_exe, ambiente):
    """O servidor passa o mesmo claude.exe e o mesmo ambiente limpo das sessões do painel."""
    _exe['claude'], _exe['env'] = claude_exe, ambiente


def _norm(p):
    return str(p).replace('\\', '/').rstrip('/').lower()


def _ler():
    return json.loads(CLAUDE_JSON.read_text(encoding='utf-8'))


def _gravar(d):
    """Grava ~/.claude.json de uma vez (arquivo temporário + troca), com até 5 tentativas se estiver em uso."""
    if not BACKUP.exists() or time.time() - BACKUP.stat().st_mtime > 86400:
        BACKUP.write_text(CLAUDE_JSON.read_text(encoding='utf-8'), encoding='utf-8')
    tmp = CLAUDE_JSON.with_name('.claude.json.orkestra.tmp')
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding='utf-8')
    for i in range(5):
        try:
            os.replace(tmp, CLAUDE_JSON)
            return
        except PermissionError:
            time.sleep(0.3 * (i + 1))
    tmp.unlink(missing_ok=True)
    raise RuntimeError('o arquivo de configuração do Claude está em uso; tente de novo')


def _pastas_cc(d):
    """Chaves de projects que são a pasta de trabalho ou estão dentro dela (ela entra mesmo se ainda não existir)."""
    cc = _norm(dados.CC)
    ks = [k for k in d.get('projects', {}) if _norm(k) == cc or _norm(k).startswith(cc + '/')]
    if not any(_norm(k) == cc for k in ks):
        ks.append(str(dados.CC).replace('\\', '/'))
    return ks


def _desligados(d):
    cc = _norm(dados.CC)
    for k, v in d.get('projects', {}).items():
        if _norm(k) == cc:
            return set(v.get('disabledMcpServers') or [])
    return set()


# ------------------------------------------------------------------ lista (vem do `claude mcp list`, demora ~10 s)
LINHA = re.compile(r'^(.+?): (\S+) - (.+)$')
ESTADOS = {'connected': 'Conectado', 'needs authentication': 'Precisa de login', 'disabled': 'Desligado',
           'failed': 'Com erro', 'pending': 'Conectando'}


def _estado(txt):
    t = txt.lower()
    for k, v in ESTADOS.items():
        if k in t:
            return v
    return txt.strip('✔✘!⊘ ').strip()


def atualizar_lista():
    """Roda `claude mcp list` na pasta de trabalho e guarda nomes + estado em _dados/conectores.json."""
    with _trava:
        if time.time() - _atualizando['em'] < 20:
            return
        _atualizando['em'] = time.time()
    try:
        r = subprocess.run([_exe['claude'], 'mcp', 'list'], cwd=str(dados.CC), capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=120, env=_exe['env'](),
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        lista = []
        for l in r.stdout.splitlines():
            m = LINHA.match(l.strip())
            if m:
                lista.append({'nome': m.group(1), 'estado': _estado(m.group(3))})
        if lista:
            CACHE.write_text(json.dumps({'em': time.time(), 'lista': lista}, ensure_ascii=False, indent=1), encoding='utf-8')
    finally:
        _atualizando['em'] = time.time()


def atualizar_em_2o_plano():
    threading.Thread(target=atualizar_lista, daemon=True).start()


def listar():
    """Para o menu: [{nome, rotulo, ligado, estado}] + Claude in Chrome no fim."""
    try:
        cache = json.loads(CACHE.read_text(encoding='utf-8'))
    except Exception:
        cache = {'em': 0, 'lista': []}
    if time.time() - cache.get('em', 0) > 6 * 3600:
        atualizar_em_2o_plano()
    d = _ler()
    off = _desligados(d)
    itens = []
    for c in cache['lista']:
        ligado = c['nome'] not in off
        estado = c['estado'] if ligado and c['estado'] != 'Desligado' else ''   # desligado: o ✗ já diz
        itens.append({'nome': c['nome'], 'rotulo': c['nome'].replace('claude.ai ', '', 1), 'ligado': ligado,
                      'estado': estado})
    itens.sort(key=lambda i: i['rotulo'].lower())
    itens.append({'nome': CHROME, 'rotulo': CHROME, 'ligado': bool(d.get('claudeInChromeDefaultEnabled', False)),
                  'estado': 'Navegador'})
    return {'itens': itens, 'carregando': not cache['lista'], 'lido_em': cache.get('em', 0)}


def definir(nome, ligado):
    """Liga/desliga um conector na pasta de trabalho e subpastas (ou o Chrome, que é global). Confere depois de gravar."""
    with _trava:
        d = _ler()
        if nome == CHROME:
            d['claudeInChromeDefaultEnabled'] = bool(ligado)
        else:
            for k in _pastas_cc(d):
                p = d.setdefault('projects', {}).setdefault(k, {})
                off = [x for x in (p.get('disabledMcpServers') or []) if x != nome]
                if not ligado:
                    off.append(nome)
                p['disabledMcpServers'] = off
        _gravar(d)
        d2 = _ler()
        ok = (bool(d2.get('claudeInChromeDefaultEnabled')) == bool(ligado)) if nome == CHROME \
            else ((nome not in _desligados(d2)) == bool(ligado))
    return ok
