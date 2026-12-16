# Orkestra — leitura dos dados do computador: projetos da pasta de trabalho, skills, sessões do Claude Code,
# tarefas agendadas e lembretes. Só leitura; nada aqui altera arquivo de projeto.
#
# Configuração em ../orkestra.env (veja orkestra.env.example). Sem o arquivo, vale o padrão de cada item.
import ctypes, json, os, re, subprocess, time, unicodedata
from pathlib import Path

APP = Path(__file__).resolve().parent
RAIZ = APP.parent
APPD = APP / '_dados'          # dados do painel (sessões, chaves, logs) — fica fora do git


def ler_env(arquivo):
    """Lê um arquivo CHAVE=valor (linhas com # são comentário)."""
    c = {}
    try:
        for l in Path(arquivo).read_text(encoding='utf-8-sig').splitlines():
            if '=' in l and not l.lstrip().startswith('#'):
                k, v = l.split('=', 1)
                c[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    return c


ENV = ler_env(RAIZ / 'orkestra.env')


def cfg(chave, padrao=None):
    return os.environ.get('ORKESTRA_' + chave) or ENV.get(chave) or padrao


def slug_cwd(cwd):
    """Nome da pasta que o Claude Code usa em ~/.claude/projects para uma pasta de trabalho."""
    return re.sub(r'[^A-Za-z0-9]', '-', cwd)


CC = Path(os.path.expandvars(os.path.expanduser(cfg('WORKSPACE', str(Path.home() / 'Documents' / 'Projetos')))))
CLAUDE = Path(os.path.expanduser(cfg('CLAUDE_DIR', str(Path.home() / '.claude'))))
SKILLS = CLAUDE / 'skills'
SESSOES = CLAUDE / 'sessions'
MEM = CLAUDE / 'projects' / slug_cwd(str(CC)) / 'memory'     # memória automática do Claude Code nesta pasta
PULAR = {'node_modules', '.git', '.venv', 'venv', '__pycache__', '.next', 'dist', 'build', '.vercel', '_dados'}
PASTAS_PESSOAIS = {x.strip() for x in cfg('PASTAS_PESSOAIS', '').split(',') if x.strip()}
SEM_JANELA = 0x08000000  # CREATE_NO_WINDOW: comandos de apoio rodam sem abrir janela

_cache = {}


def cache(chave, ttl, fn):
    agora = time.time()
    if chave in _cache and agora - _cache[chave][0] < ttl:
        return _cache[chave][1]
    v = fn()
    _cache[chave] = (agora, v)
    return v


def norm(t):
    t = unicodedata.normalize('NFKD', t or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', t).strip()


# ------------------------------------------------------------------ skills
# Uma skill é ligada a um projeto quando o SKILL.md tem a linha  Pasta: `C:\...\NomeDoProjeto`
def _skills():
    out = {}
    for f in SKILLS.glob('*/SKILL.md'):
        try:
            t = f.read_text(encoding='utf-8-sig')
        except OSError:
            continue
        m = re.search(r'Pasta: `([^`]+)`', t)
        if not m:
            continue
        pasta = Path(m.group(1)).name
        resumo = _secao(t, 'Resumo')
        decis = _secao(t, 'Registro de decisões')
        out[pasta] = {'slug': f.parent.name,
                      'resumo': [l[2:].strip() for l in resumo.splitlines() if l.startswith('- ')],
                      'decisoes': [l[2:].strip() for l in decis.splitlines() if l.startswith('- ')]}
    return out


def _secao(texto, titulo):
    m = re.search(r'^## ' + re.escape(titulo) + r'.*?$(.*?)(?=^## |\Z)', texto, re.S | re.M)
    return m.group(1).strip() if m else ''


def skills():
    return cache('skills', 60, _skills)


# ------------------------------------------------------------------ projetos (cada subpasta da pasta de trabalho)
LEIAME = ('LEIA-ME.md', 'README.md', 'CLAUDE.md')


def _varrer(pasta, limite=3000, profundidade=4, segundos=2.5):
    """Arquivos da pasta (sem node_modules etc.), mais recentes primeiro; para por profundidade, quantidade e tempo."""
    arqs, ini, base = [], time.time(), str(pasta).count(os.sep)
    for raiz, dirs, nomes in os.walk(pasta):
        if raiz.count(os.sep) - base >= profundidade:
            dirs[:] = []
        dirs[:] = [d for d in dirs if d not in PULAR and not d.startswith('.')]
        for n in nomes:
            if n.startswith(('~$', '.')):
                continue
            p = os.path.join(raiz, n)
            try:
                arqs.append((os.path.getmtime(p), p))
            except OSError:
                pass
        if len(arqs) > limite or time.time() - ini > segundos:
            break
    arqs.sort(reverse=True)
    return arqs


def _primeiro_paragrafo(md):
    for bloco in re.split(r'\n\s*\n', md):
        b = bloco.strip()
        if b and not b.startswith(('#', '|', '```', '<')):
            return re.sub(r'\s*\n\s*', ' ', re.sub(r'[*`_]', '', b))[:400]
    return ''


def _leiame(d):
    return next((d / n for n in LEIAME if (d / n).exists()), None)


def _projetos():
    sk = skills()
    lista = []
    if not CC.is_dir():
        return lista
    for d in sorted(CC.iterdir(), key=lambda x: x.name.lower()):
        if not d.is_dir() or d.name.startswith(('_', '.')) or d.name in PULAR:
            continue
        arqs = _varrer(d)
        retomadas = [p for _, p in arqs if os.path.basename(p).startswith('RETOMADA') and p.endswith('.md')]
        s = sk.get(d.name, {})
        resumo = s.get('resumo') or []
        leia = _leiame(d)
        if not resumo and leia:
            resumo = [_primeiro_paragrafo(leia.read_text(encoding='utf-8-sig', errors='ignore'))]
        lista.append({'nome': d.name, 'skill': s.get('slug'), 'resumo': [r for r in resumo if r][:3],
                      'pessoal': d.name in PASTAS_PESSOAIS,
                      'retomada': retomadas[0] if retomadas else None,
                      'ultima': arqs[0][0] if arqs else None})
    return lista


def projetos():
    return cache('projetos', 60, _projetos)


def projeto(nome):
    d = CC / nome
    if not nome or not d.is_dir() or d.parent != CC:
        return None
    base = next((p for p in projetos() if p['nome'] == nome), {'nome': nome})
    s = skills().get(nome, {})
    arqs = [(m, p) for m, p in _varrer(d) if '_dados' not in p][:12]
    ret = base.get('retomada')
    leia = _leiame(d)
    return {**base,
            'pasta': str(d),
            'resumo_todo': s.get('resumo') or base.get('resumo', []),
            'decisoes': (s.get('decisoes') or [])[-10:],
            'retomada_texto': Path(ret).read_text(encoding='utf-8-sig', errors='ignore')[:20000] if ret else '',
            'leiame': leia.read_text(encoding='utf-8-sig', errors='ignore')[:8000] if leia else '',
            'arquivos': [{'nome': os.path.relpath(p, d), 'caminho': p, 'quando': m} for m, p in arqs]}


def casar_projeto(nome_sessao):
    """Projeto de uma sessão pelo nome dado no /rename (ex.: 'site' -> 'Site da loja')."""
    n = norm(nome_sessao)
    if not n:
        return None
    for p in projetos():
        pn = norm(p['nome'])
        if n == pn or (len(n) >= 4 and (n in pn or pn in n)) or (p['skill'] and norm(p['skill']) == n):
            return p['nome']
    return None


# ------------------------------------------------------------------ sessões do Claude Code
_k32 = ctypes.windll.kernel32


def pid_vivo(pid, so_claude=True):
    """Processo vivo E (por padrão) que seja o Claude Code. Depois de reiniciar o computador o Windows reaproveita
    números de processo; sem conferir o nome, uma sessão antiga apareceria como viva."""
    h = _k32.OpenProcess(0x1000, False, int(pid or 0))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    cod = ctypes.c_ulong()
    ok = _k32.GetExitCodeProcess(h, ctypes.byref(cod))
    nome = ''
    if ok and cod.value == 259 and so_claude:
        buf = ctypes.create_unicode_buffer(1024)
        tam = ctypes.c_ulong(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(tam)):
            nome = os.path.basename(buf.value).lower()
    _k32.CloseHandle(h)
    if not (ok and cod.value == 259):  # STILL_ACTIVE
        return False
    return (not so_claude) or nome.startswith(('claude', 'node', 'bun'))


def ultima_fala(cwd, session_id, maximo=600):
    """Última mensagem de texto do Claude e último pedido do usuário, lidos do fim do histórico."""
    f = CLAUDE / 'projects' / slug_cwd(cwd) / f'{session_id}.jsonl'
    if not f.exists():
        return None, None
    with open(f, 'rb') as fh:
        fh.seek(0, 2)
        tam = fh.tell()
        fh.seek(max(0, tam - 400_000))
        linhas = fh.read().decode('utf-8', errors='ignore').splitlines()
    claude = pedido = None
    for l in reversed(linhas):
        if claude and pedido:
            break
        try:
            e = json.loads(l)
        except ValueError:
            continue
        msg = e.get('message') or {}
        cont = msg.get('content')
        if e.get('type') == 'assistant' and not claude:
            if isinstance(cont, list):
                txt = ' '.join(c.get('text', '') for c in cont if c.get('type') == 'text').strip()
                if txt:
                    claude = txt
        elif e.get('type') == 'user' and not pedido and not e.get('isMeta'):
            if isinstance(cont, str) and not cont.startswith('<'):
                pedido = cont.strip()
            elif isinstance(cont, list):
                txt = ' '.join(c.get('text', '') for c in cont if c.get('type') == 'text').strip()
                if txt and not txt.startswith('<'):
                    pedido = txt
    corta = lambda t: (t[:maximo] + '…') if t and len(t) > maximo else t
    return corta(claude), corta(pedido)


def maiuscula(t):
    t = (t or '').strip()
    return t[:1].upper() + t[1:]


_PRIMEIROS = {}


def primeiros_pedidos(cwd, session_id, n=4):
    """Primeiros pedidos da conversa (não mudam: guardados em memória). Comando /skill vira '/slug'."""
    if session_id in _PRIMEIROS:
        return _PRIMEIROS[session_id]
    f = CLAUDE / 'projects' / slug_cwd(cwd) / f'{session_id}.jsonl'
    out = []
    try:
        with open(f, 'rb') as fh:
            linhas = fh.read(600_000).decode('utf-8', errors='ignore').splitlines()
    except OSError:
        return out
    for l in linhas:
        if len(out) >= n:
            break
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get('type') != 'user' or e.get('isMeta'):
            continue
        c = (e.get('message') or {}).get('content')
        if isinstance(c, list):
            c = ' '.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text')
        if not isinstance(c, str) or not c.strip():
            continue
        m = re.search(r'<command-name>/?([^<]+)</command-name>', c)
        if m:
            if m.group(1).strip() in {s['slug'] for s in skills().values()}:  # só skill de projeto; /clear, /model etc. não
                out.append('/' + m.group(1).strip())
        elif not c.lstrip().startswith('<'):
            out.append(c.strip())
    if len(out) >= n:
        _PRIMEIROS[session_id] = out
    return out


def nomes_painel():
    try:
        return json.loads((APPD / 'nomes.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}


def batizar(session_id, nome):
    d = nomes_painel()
    if nome.strip():
        d[session_id] = nome.strip()[:60]
    else:
        d.pop(session_id, None)
    APPD.mkdir(exist_ok=True)
    (APPD / 'nomes.json').write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')


RETOMAR = re.compile(r'retomar o projeto (.+?) \(pasta', re.I)


def pasta_do_cwd(cwd):
    """Conversa começada dentro da pasta de um projeto é desse projeto."""
    try:
        rel = Path(cwd).resolve().relative_to(CC.resolve())
    except (ValueError, OSError):
        return None
    return rel.parts[0] if rel.parts and (CC / rel.parts[0]).is_dir() else None


def identificar(d):
    """Nome para mostrar, projeto (subpasta da pasta de trabalho) e se é pessoal.
    Ordem do nome: nome dado no painel > /rename > skill chamada no começo > início do primeiro pedido."""
    sid, nome, fonte = d.get('sessionId', ''), d.get('name') or '', d.get('nameSource')
    pedidos = [x.strip().strip('"').strip() for x in primeiros_pedidos(d.get('cwd', ''), sid)]
    skill_pasta = next((pasta for pasta, s in skills().items() for p in pedidos[:1] if p == '/' + s['slug']), None)
    manual = nomes_painel().get(sid)
    if manual:
        mostrar = manual
    elif fonte == 'user' and nome:
        mostrar = nome
    elif skill_pasta:
        mostrar = skill_pasta
    elif pedidos:
        mostrar = ' '.join(re.sub(r'\s+', ' ', pedidos[0]).split(' ')[:5])[:40].rstrip(' ,.;:?!')
    else:
        mostrar = nome
    ret = next((m.group(1).strip() for x in pedidos[:2] for m in [RETOMAR.search(x)] if m), None)
    projeto = (skill_pasta or (ret if ret and (CC / ret).is_dir() else None) or pasta_do_cwd(d.get('cwd', ''))
               or casar_projeto(mostrar))
    return maiuscula(str(mostrar or '').strip().strip('"').strip()), projeto, projeto in PASTAS_PESSOAIS


def sessoes():
    out = []
    for f in SESSOES.glob('*.json'):
        try:
            d = json.loads(f.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if not pid_vivo(d.get('pid', 0)):
            continue
        claude, pedido = ultima_fala(d.get('cwd', ''), d.get('sessionId', ''))
        nome, projeto, pessoal = identificar(d)
        out.append({'pid': d.get('pid'), 'id': d.get('sessionId'), 'nome': nome, 'nome_auto': d.get('name') or '',
                    'estado': d.get('status'), 'desde': (d.get('statusUpdatedAt') or 0) / 1000,
                    'cwd': d.get('cwd'), 'projeto': projeto, 'pessoal': pessoal, 'claude': claude, 'pedido': pedido})
    ordem = {'idle': 0, 'busy': 1}
    out.sort(key=lambda s: (ordem.get(s['estado'], 2), -s['desde']))
    return out


def limites():
    """Gravado pela linha de status do Claude Code (linha_status.py) a cada resposta de qualquer sessão."""
    try:
        return json.loads((APPD / 'limites.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ tarefas agendadas e lembretes
_PS_TAREFAS = r'''
$u = $env:USERNAME
Get-ScheduledTask | Where-Object { $_.Author -like "*$u*" -or $_.Principal.UserId -like "*$u*" } | Where-Object { $_.TaskName -notmatch 'OneDrive|Google|Edge|Adobe|User_Feed|Zoom|Optimize Push' } | ForEach-Object {
  $i = $_ | Get-ScheduledTaskInfo
  [pscustomobject]@{ nome = $_.TaskName; estado = [string]$_.State; ultima = if ($i.LastRunTime) { $i.LastRunTime.ToString('s') } else { $null };
    resultado = $i.LastTaskResult; proxima = if ($i.NextRunTime) { $i.NextRunTime.ToString('s') } else { $null } }
} | ConvertTo-Json -Compress
'''


def _tarefas():
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', _PS_TAREFAS],
                           capture_output=True, text=True, timeout=60, creationflags=SEM_JANELA, encoding='utf-8', errors='ignore')
        d = json.loads(r.stdout or '[]')
        d = d if isinstance(d, list) else [d]
    except Exception as e:  # noqa: BLE001
        return {'erro': str(e)[:200], 'lista': []}
    for t in d:
        t['ok'] = t.get('resultado') in (0, 267009, 267011) or t.get('estado') == 'Disabled'
    d.sort(key=lambda t: (t['ok'], t['nome'].lower()))
    return {'lista': d}


def tarefas():
    return cache('tarefas', 300, _tarefas)


def lembretes():
    """Linhas do MEMORY.md (memória automática do Claude Code) que contêm a palavra LEMBRAR.
    Ex.: '- [Projeto X](projeto-x.md) — LEMBRAR de renovar o certificado em 10/03'."""
    f = MEM / 'MEMORY.md'
    out = []
    if not f.exists():
        return out
    for l in f.read_text(encoding='utf-8-sig', errors='ignore').splitlines():
        m = re.search(r'LEMBRAR\s*(.*?)(?:;|$)', l)
        if m:
            titulo = re.search(r'\[([^\]]+)\]', l)
            txt = re.sub(r'^(de|que)\s+', '', m.group(1).strip(' :—-'))
            proj = titulo.group(1) if titulo else ''
            out.append({'projeto': proj, 'texto': maiuscula(txt), 'pessoal': proj in PASTAS_PESSOAIS})
    return out


# ------------------------------------------------------------------ grupos dos projetos
# Cada projeto fica em um grupo (cards arrastáveis na tela). A escolha fica em _dados/status_projetos.json.
# 'Sob demanda' = projeto que virou skill e só é usado quando precisa.
GRUPOS = ['Em execução', 'Aguardando terceiros', 'Rodando sozinho', 'Sob demanda', 'Standby', 'Concluído']
GRUPO_PADRAO = 'Em execução'


def _json(nome, padrao):
    try:
        return json.loads((APPD / nome).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return padrao


def _gravar(nome, obj):
    APPD.mkdir(exist_ok=True)
    tmp = APPD / (nome + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, APPD / nome)


def status_projeto(nome):
    st = _json('status_projetos.json', {}).get(nome)
    return st if st in GRUPOS else GRUPO_PADRAO


def definir_status(nome, st):
    if st not in GRUPOS:
        return False
    d = _json('status_projetos.json', {})
    d[nome] = st
    _gravar('status_projetos.json', d)
    return True


# ------------------------------------------------------------------ preferências do painel
def preferencias():
    # Notificações começa DESLIGADO. hibernar_min: sessão do painel parada em "Espera você" há tantos minutos
    # é fechada para liberar memória RAM e volta com `claude -r` ao clicar ou digitar (0 = nunca hiberna).
    return {'notificacoes': False, 'hibernar_min': int(cfg('HIBERNAR_MIN', '45'))} | _json('preferencias.json', {})


# Modelo sugerido na Nova sessão. Opus = difícil (arquitetura, erro, análise); Sonnet = rotina.
# A última escolha em cada projeto fica lembrada e vale mais que o padrão.
MODELOS = ('opus', 'sonnet')
MODELO_PADRAO = cfg('MODELO_PADRAO', 'opus')


def modelo_de(projeto):
    return (preferencias().get('modelos') or {}).get(projeto) or MODELO_PADRAO


def lembrar_modelo(projeto, modelo):
    if projeto and modelo in MODELOS:
        d = preferencias()
        d.setdefault('modelos', {})[projeto] = modelo
        _gravar('preferencias.json', d)


def definir_preferencia(k, v):
    d = preferencias()
    d[k] = v
    _gravar('preferencias.json', d)


# ------------------------------------------------------------------ conversas anteriores (para "Retomar")
_CONV = {}   # caminho -> (mtime, dados)


def _titulo(f):
    """Último nome dado à conversa (-n ou /rename), lido do histórico."""
    try:
        with open(f, 'rb') as fh:
            b = fh.read()
    except OSError:
        return ''
    i = b.rfind(b'"customTitle":"')
    if i < 0:
        return ''
    j = b.find(b'","', i + 15)
    try:
        t = json.loads(b[i + 14:j + 1].decode('utf-8', errors='ignore'))
    except ValueError:
        return ''
    return t.strip().strip('"').strip()


def _conversas():
    pastas = {slug_cwd(str(CC)): str(CC)}
    if CC.is_dir():
        for d in CC.iterdir():
            if d.is_dir():
                pastas[slug_cwd(str(d))] = str(d)
    limite = time.time() - 120 * 86400
    vivas = {}
    for f in SESSOES.glob('*.json'):
        try:
            d = json.loads(f.read_text(encoding='utf-8-sig'))
            if pid_vivo(d.get('pid', 0)):
                vivas[d.get('sessionId')] = True
        except (OSError, ValueError):
            pass
    out = []
    arqs = [(f, cwd) for sl, cwd in pastas.items() for f in (CLAUDE / 'projects' / sl).glob('*.jsonl')]
    for f, cwd in arqs:
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        if m < limite:
            continue
        c = _CONV.get(str(f))
        if not c or c[0] != m:
            sid = f.stem
            tit = _titulo(f)
            nome, projeto, pessoal = identificar({'sessionId': sid, 'name': tit, 'nameSource': 'user' if tit else None,
                                                   'cwd': cwd})
            pedidos = [x.strip().strip('"').strip() for x in primeiros_pedidos(cwd, sid)]
            if not pedidos:          # conversa vazia (abriu e fechou)
                _CONV[str(f)] = (m, None)
                continue
            c = (m, {'id': sid, 'nome': nome, 'projeto': projeto, 'pessoal': pessoal, 'cwd': cwd,
                     'pedido': (pedidos[1] if pedidos[0].startswith('/') and len(pedidos) > 1 else pedidos[0])[:160]})
            _CONV[str(f)] = c
        if c[1]:
            out.append(c[1] | {'quando': m, 'aberta': c[1]['id'] in vivas})
    out.sort(key=lambda x: -x['quando'])
    return out


def conversas(projeto=None, n=8):
    todas = cache('conversas', 20, _conversas)
    return [c for c in todas if projeto is None or c['projeto'] == projeto][:n]
