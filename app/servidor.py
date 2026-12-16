# Orkestra — servidor local do painel.
# Escuta SÓ em 127.0.0.1. Toda chamada exige a chave da sessão do painel (cabeçalho X-Chave ou ?chave= no WebSocket)
# e o Host/Origin do próprio painel: uma página de fora não consegue abrir sessão nem digitar nos terminais.
import asyncio, ctypes, hashlib, json, os, re, secrets, sys, threading, time, uuid
from ctypes import wintypes
from pathlib import Path

from aiohttp import web, WSMsgType
from winpty import PtyProcess
from PIL import ImageGrab, Image

import dados
import celular
import celular_web
import conectores
try:
    import reuniao   # gravação de reunião (opcional: sem as bibliotecas de áudio o painel segue igual)
except Exception:  # noqa: BLE001
    reuniao = None

APP = Path(__file__).resolve().parent
ESTATICO = APP / 'static'
DADOS = APP / '_dados'
PRINTS = DADOS / 'prints'
PORTA = int(os.environ.get('ORKESTRA_PORTA') or dados.cfg('PORTA', '8765'))
HOST = f'127.0.0.1:{PORTA}'
ORIGEM = f'http://{HOST}'
CHAVE = secrets.token_urlsafe(24)
MAX_PRINTS = 30
MAX_BUFFER = 400_000  # caracteres guardados por terminal, para reabrir a tela sem perder o que passou

DADOS.mkdir(exist_ok=True)
PRINTS.mkdir(exist_ok=True)


def log(*a):
    with open(DADOS / 'servidor.log', 'a', encoding='utf-8') as f:
        f.write(time.strftime('%d/%m %H:%M:%S ') + ' '.join(str(x) for x in a) + '\n')


# ------------------------------------------------------------------ terminais (sessões do Claude abertas pelo painel)
def achar_claude():
    """Caminho completo do claude.exe (religado por religar.py, o servidor pode subir com um PATH sem ~\\.local\\bin)."""
    import shutil
    for c in (Path.home() / '.local' / 'bin' / 'claude.exe', shutil.which('claude.exe'), shutil.which('claude')):
        if c and Path(c).exists():
            return str(c)
    return 'claude'


CLAUDE_EXE = achar_claude()

def ambiente_sessao():
    """Ambiente limpo para o Claude Code do painel: religado de dentro de uma sessão do Claude, o servidor herdaria
    NO_COLOR=1 (e as variáveis CLAUDE_CODE_* daquela sessão) e todas as sessões do painel sairiam sem cor."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ('NO_COLOR', 'FORCE_COLOR', 'TERM', 'COLORTERM') and not k.upper().startswith('CLAUDE_CODE')}
    return env

AVISO_HIBERNADA = ('\r\n\x1b[93m[Sessão hibernada para liberar memória RAM. A conversa está salva: clique em Acordar '
                   'ou digite qualquer tecla aqui para continuar de onde parou.]\x1b[0m\r\n')


class Terminal:
    def __init__(self, projeto, nome, args, loop, cwd=None, sid=None, modelo=None, extras=None, hibernada=False):
        self.id = uuid.uuid4().hex[:10]
        self.projeto, self.nome, self.loop = projeto, nome, loop
        self.buffer, self.clientes, self.inicio = '', set(), time.time()
        self.sid, self.cwd = sid, cwd or str(dados.CC)          # sid = id da conversa do Claude Code
        self.morto_em, self.pelo_usuario = None, False
        self.tamanho = (140, 40)   # colunas, linhas (para a tela do celular)
        # modelo escolhido na Nova sessão e argumentos extras do Claude Code
        self.modelo, self.extras = modelo, list(extras or [])
        self.hibernada, self.hibernada_em, self.uso = hibernada, None, time.time()
        self.pty, self.pid = None, None
        if hibernada:   # religar o servidor não acorda quem estava hibernando
            self.morto_em = self.hibernada_em = time.time()
            self.buffer = AVISO_HIBERNADA
        else:
            self._abrir(args)

    def _abrir(self, args):
        flags = (['--model', self.modelo] if self.modelo else []) + self.extras
        cols, linhas = self.tamanho
        # argumentos em LISTA: com texto único o pywinpty mantém as aspas no nome da sessão
        pty = PtyProcess.spawn([CLAUDE_EXE, *flags, *args], cwd=self.cwd, env=ambiente_sessao(), dimensions=(linhas, cols))
        self.pty, self.pid = pty, pty.pid
        log('terminal aberto', self.id, self.projeto, 'claude', ' '.join(flags + args), 'pid', self.pid)
        threading.Thread(target=self._ler, args=(pty,), daemon=True).start()

    def _ler(self, pty):
        while True:
            try:
                txt = pty.read(8192)
            except EOFError:
                break
            except Exception as e:  # noqa: BLE001
                log('erro leitura', self.id, e)
                break
            if txt:
                asyncio.run_coroutine_threadsafe(self._espalhar(txt), self.loop)
        if pty is not self.pty:   # processo antigo de uma sessão que já acordou
            return
        self.morto_em = time.time()
        fim = AVISO_HIBERNADA if self.hibernada else '\r\n\x1b[90m[sessão encerrada]\x1b[0m\r\n'
        asyncio.run_coroutine_threadsafe(self._espalhar(fim), self.loop)
        log('terminal hibernado' if self.hibernada else 'terminal fechado', self.id)

    # ---- hibernar / acordar: fecha o processo parado e libera a memória RAM; a conversa fica no histórico
    def pode_hibernar(self, limite):
        if self.hibernada or self.pelo_usuario or not self.vivo() or time.time() - self.uso < limite:
            return False   # mexeram há pouco (pode estar escrevendo uma resposta)
        try:
            d = json.loads((dados.SESSOES / f'{self.pid}.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return False
        if d.get('status') != 'idle' or time.time() - (d.get('statusUpdatedAt') or 0) / 1000 < limite:
            return False
        if filhos(self.pid):   # comando ou tarefa em 2º plano rodando: não mata
            return False
        if PERGUNTA.search(ANSI.sub('', self.buffer[-4000:])):   # pedido de permissão ou menu de escolha na tela
            return False
        return bool(self.conversa())

    def hibernar(self):
        if not self.vivo() or not self.conversa():
            return False
        self.hibernada, self.hibernada_em = True, time.time()
        self.pty.terminate(force=True)
        return True

    def acordar(self):
        if not self.hibernada or not self.sid:
            return False
        self.hibernada, self.morto_em, self.uso = False, None, time.time()
        self.buffer = ''
        asyncio.run_coroutine_threadsafe(self._espalhar('\x1bc'), self.loop)   # limpa a tela antes de redesenhar
        self._abrir(['-n', self.nome, '-r', self.sid])
        log('acordou', self.nome, self.sid[:8])
        return True

    async def _espalhar(self, txt):
        self.buffer = (self.buffer + txt)[-MAX_BUFFER:]
        for ws in list(self.clientes):
            try:
                await ws.send_str(json.dumps({'t': 'o', 'd': txt}))
            except Exception:  # noqa: BLE001
                self.clientes.discard(ws)

    def escrever(self, txt):
        self.uso = time.time()
        if self.vivo():
            self.pty.write(txt)

    def redimensionar(self, linhas, colunas):
        self.tamanho = (max(20, colunas), max(5, linhas))
        if self.vivo():
            self.pty.setwinsize(max(5, linhas), max(20, colunas))

    def vivo(self):
        return self.pty is not None and self.pty.isalive()

    def conversa(self):
        """Id da conversa do Claude Code deste terminal (o Claude Code grava ~/.claude/sessions/<pid>.json)."""
        if not self.sid:
            try:
                self.sid = json.loads((dados.SESSOES / f'{self.pid}.json').read_text(encoding='utf-8')).get('sessionId')
            except (OSError, ValueError):
                pass
        return self.sid

    def encerrar(self):
        self.pelo_usuario = True
        if self.vivo():
            self.pty.terminate(force=True)


TERMINAIS: dict[str, Terminal] = {}

ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[@-Z\\-_]')
PERGUNTA = re.compile(r'Do you want to|Would you like to|❯\s*1\.', re.I)


class _PE32(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                ('szExeFile', ctypes.c_wchar * 260)]


def filhos(pid):
    """Processos filhos do Claude (fora o conhost): bash/python/powershell de um comando ou tarefa em 2º plano."""
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return ['?']   # na dúvida, não hiberna
    pe, out = _PE32(), []
    pe.dwSize = ctypes.sizeof(_PE32)
    try:
        ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(pe))
        while ok:
            if pe.th32ParentProcessID == pid and pe.szExeFile.lower() != 'conhost.exe':
                out.append(pe.szExeFile)
            ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(pe))
    finally:
        k32.CloseHandle(wintypes.HANDLE(snap))
    return out


def vigiar_hibernar():
    while True:
        time.sleep(60)
        try:
            minutos = float(dados.preferencias().get('hibernar_min') or 0)
            if minutos <= 0:
                continue
            for t in list(TERMINAIS.values()):
                if t.pode_hibernar(minutos * 60) and t.hibernar():
                    log('hibernou', t.nome, f'(parada há mais de {minutos:g} min)')
        except Exception as e:  # noqa: BLE001
            log('hibernar:', e)


# ------------------------------------------------------------------ religar sem perder as sessões
# _dados/abertas.json = sessões do painel abertas agora. Gravado a cada 10 s. Quem morreu há menos de 30 s continua
# na lista (quando o computador desliga, o Claude costuma morrer antes do servidor); quem foi fechado no ✕ ou terminou
# sozinho há mais tempo sai. Ao subir, o servidor reabre cada uma com `claude -r <conversa>`.
ABERTAS = DADOS / 'abertas.json'


def gravar_abertas():
    agora = time.time()
    lista = []
    for t in list(TERMINAIS.values()):
        if t.pelo_usuario or (t.morto_em and not t.hibernada and agora - t.morto_em > 30):
            continue
        sid = t.conversa()
        if sid:
            lista.append({'projeto': t.projeto, 'nome': t.nome, 'conversa': sid, 'cwd': t.cwd,
                          'modelo': t.modelo, 'extras': t.extras, 'hibernada': t.hibernada})
    tmp = DADOS / 'abertas.json.tmp'
    tmp.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, ABERTAS)


def vigiar_abertas():
    while True:
        time.sleep(10)
        try:
            gravar_abertas()
        except Exception as e:  # noqa: BLE001
            log('abertas:', e)


async def reabrir(app_):
    try:
        lista = json.loads(ABERTAS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    vivas = {s['id'] for s in dados.sessoes()}  # já aberta em outro lugar (ex.: PowerShell): não duplica
    loop = asyncio.get_running_loop()
    for a in lista:
        if not a.get('conversa') or a['conversa'] in vivas:
            continue
        try:
            t = Terminal(a.get('projeto', ''), a.get('nome') or 'painel', ['-n', a.get('nome') or 'painel', '-r', a['conversa']],
                         loop, cwd=a.get('cwd'), sid=a['conversa'], modelo=a.get('modelo'),
                         extras=a.get('extras') or [],
                         hibernada=bool(a.get('hibernada')))
            TERMINAIS[t.id] = t
            log('reaberta', a.get('nome'), a['conversa'][:8])
        except Exception as e:  # noqa: BLE001
            log('falha ao reabrir', a.get('nome'), e)


# ------------------------------------------------------------------ vigia de prints (imagens copiadas para a área de transferência)
ULTIMO_PRINT = {'arquivo': None, 'quando': 0}


def vigiar_prints():
    anterior = None
    for f in sorted(PRINTS.glob('*.png')):
        ULTIMO_PRINT.update(arquivo=f.name, quando=f.stat().st_mtime)
    while True:
        time.sleep(1)
        try:
            img = ImageGrab.grabclipboard()
        except Exception:  # noqa: BLE001  (área de transferência ocupada)
            continue
        if not isinstance(img, Image.Image):
            continue
        h = hashlib.md5(img.resize((64, 64)).tobytes()).hexdigest()
        if h == anterior:
            continue
        if anterior is None and ULTIMO_PRINT['arquivo']:  # na partida, não regrava o print que já estava lá
            anterior = h
            continue
        anterior = h
        nome = time.strftime('print_%Y-%m-%d_%H%M%S.png')
        img.convert('RGB').save(PRINTS / nome)
        ULTIMO_PRINT.update(arquivo=nome, quando=time.time())
        for velho in sorted(PRINTS.glob('*.png'))[:-MAX_PRINTS]:
            velho.unlink(missing_ok=True)


# ------------------------------------------------------------------ segurança das chamadas
@web.middleware
async def guarda(req, handler):
    if req.host != HOST:
        return web.Response(status=403, text='host')
    if req.path.startswith('/api/') or req.path.startswith('/ws/'):
        chave = req.headers.get('X-Chave') or req.query.get('chave')
        if chave != CHAVE:
            return web.Response(status=403, text='chave')
        origem = req.headers.get('Origin')
        if origem and origem != ORIGEM:
            return web.Response(status=403, text='origem')
    return await handler(req)


def jresp(obj, status=200):
    return web.json_response(obj, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))


# ------------------------------------------------------------------ rotas
async def index(req):
    html = (ESTATICO / 'index.html').read_text(encoding='utf-8').replace('__CHAVE__', CHAVE)
    for arq in ('app.js', 'app.css'):  # versão = data do arquivo: o navegador nunca usa tela velha
        html = html.replace(f'/static/{arq}"', f'/static/{arq}?v={int((ESTATICO / arq).stat().st_mtime)}"')
    return web.Response(text=html, content_type='text/html', headers={'Cache-Control': 'no-store'})


async def api_painel(req):
    loop = asyncio.get_running_loop()
    projs = await loop.run_in_executor(None, dados.projetos)
    for p in projs:
        p['status'] = dados.status_projeto(p['nome'])
    sess = await loop.run_in_executor(None, dados.sessoes)
    pids_painel = {t.pid: t for t in TERMINAIS.values()}
    for s in sess:
        t = pids_painel.get(s['pid'])
        s['terminal'] = t.id if t else None
    terms = [{'id': t.id, 'projeto': t.projeto, 'nome': t.nome, 'vivo': t.vivo(), 'pid': t.pid, 'hibernada': t.hibernada,
              'desde_hib': t.hibernada_em, 'modelo': t.modelo} for t in TERMINAIS.values()]
    return jresp({'modelos': {p['nome']: dados.modelo_de(p['nome']) for p in projs}, 'projetos': projs, 'sessoes': sess, 'terminais': terms, 'lembretes': dados.lembretes(), 'limites': dados.limites(), 'celular': celular.historico(), 'prefs': dados.preferencias(), 'grupos': dados.GRUPOS,
                  'print': ULTIMO_PRINT, 'agora': time.time(),
                  'reuniao': (await loop.run_in_executor(None, reuniao.resumo)) if reuniao else None})


async def api_tarefas(req):
    return jresp(await asyncio.get_running_loop().run_in_executor(None, dados.tarefas))


async def api_projeto(req):
    p = await asyncio.get_running_loop().run_in_executor(None, dados.projeto, req.query.get('nome', ''))
    return jresp(p) if p else jresp({'erro': 'projeto não encontrado'}, 404)


async def api_nova_sessao(req):
    corpo = await req.json()
    projeto = corpo.get('projeto') or ''
    nome = (corpo.get('nome') or projeto or 'painel').strip()[:60]
    args, cwd, sid = ['-n', nome], None, None
    modelo = corpo.get('modelo') if corpo.get('modelo') in dados.MODELOS else None
    if corpo.get('retomar'):  # id de uma conversa anterior
        hib = next((t for t in TERMINAIS.values() if t.hibernada and t.sid == corpo['retomar']), None)
        if hib:   # já está no painel, hibernada: só acorda
            hib.acordar()
            return jresp({'id': hib.id})
        conv = next((c for c in dados.conversas(None, 1000) if c['id'] == corpo['retomar']), None)
        if not conv:
            return jresp({'erro': 'conversa não encontrada'}, 404)
        if conv['aberta']:
            return jresp({'erro': 'essa conversa já está aberta'}, 409)
        sid, cwd = conv['id'], conv.get('cwd')
        args += ['-r', sid]
    else:
        info = next((p for p in dados.projetos() if p['nome'] == projeto), None)
        if info and info.get('skill'):
            args.append(f'/{info["skill"]}')
        elif projeto:
            args.append(f'retomar o projeto {projeto} (pasta {dados.CC / projeto})')
    if modelo and not corpo.get('retomar'):
        dados.lembrar_modelo(projeto, modelo)
    try:
        t = Terminal(projeto, nome, args, asyncio.get_running_loop(), cwd=cwd, sid=sid, modelo=modelo)
    except Exception as e:  # noqa: BLE001  (mostrar na tela em vez de falhar calado)
        log('falha ao abrir sessão', nome, e)
        return jresp({'erro': f'não abriu: {e}'}, 500)
    TERMINAIS[t.id] = t
    return jresp({'id': t.id})


async def api_acordar(req):
    t = TERMINAIS.get(req.match_info['id'])
    return jresp({'ok': bool(t and t.acordar())})


async def api_hibernar(req):
    t = TERMINAIS.get(req.match_info['id'])
    ok = bool(t and t.hibernar())
    if ok:
        log('hibernou', t.nome, '(pelo botão)')
    return jresp({'ok': ok})


async def api_nome(req):
    """Nome que o painel mostra para uma sessão (não muda o nome dentro do Claude Code)."""
    corpo = await req.json()
    dados.batizar(str(corpo.get('id', '')), str(corpo.get('nome', '')))
    return jresp({'ok': True})


async def api_conversas(req):
    lista = await asyncio.get_running_loop().run_in_executor(None, dados.conversas, req.query.get('projeto') or None, 10)
    return jresp({'lista': lista})


async def api_status(req):
    corpo = await req.json()
    ok = dados.definir_status(str(corpo.get('nome', '')), str(corpo.get('status', '')))
    dados._cache.pop('projetos', None)
    return jresp({'ok': ok})


async def api_prefs(req):
    corpo = await req.json()
    if 'notificacoes' in corpo:
        dados.definir_preferencia('notificacoes', bool(corpo['notificacoes']))
        log('notificações no celular', 'LIGADAS' if corpo['notificacoes'] else 'desligadas')
    return jresp(dados.preferencias())


async def api_conectores(req):
    """Menu Conectores do topo: lista com ligado/desligado (lê ~/.claude.json na hora)."""
    return jresp(await asyncio.get_running_loop().run_in_executor(None, conectores.listar))


async def api_conectores_mudar(req):
    corpo = await req.json()
    nome, ligado = str(corpo.get('nome', '')), bool(corpo.get('ligado'))
    loop = asyncio.get_running_loop()
    try:
        ok = await loop.run_in_executor(None, conectores.definir, nome, ligado)
    except Exception as e:
        log('conector', nome, 'ERRO', e)
        return jresp({'erro': str(e)}, 500)
    log('conector', nome, 'LIGADO' if ligado else 'desligado', '' if ok else '(não confirmou)')
    r = await loop.run_in_executor(None, conectores.listar)
    r['ok'] = ok
    return jresp(r)


async def api_conectores_atualizar(req):
    await asyncio.get_running_loop().run_in_executor(None, conectores.atualizar_lista)
    return jresp(await asyncio.get_running_loop().run_in_executor(None, conectores.listar))


async def api_celular(req):
    return jresp(celular_web.resumo_local())


async def api_celular_cadastro(req):
    return jresp(celular_web.novo_cadastro())


async def api_celular_remover(req):
    corpo = await req.json()
    celular_web.remover_chave(str(corpo.get('id', '')))
    return jresp(celular_web.resumo_local())


# ------------------------------------------------------------------ gravação de reunião (opcional)
def _sem_reuniao():
    return jresp({'ok': False, 'erro': 'Gravação de reunião indisponível neste computador.'})


async def api_reuniao_iniciar(req):
    if reuniao is None:
        return _sem_reuniao()
    corpo = await req.json()
    r = await asyncio.to_thread(reuniao.iniciar_pc, str(corpo.get('projeto') or reuniao.GERAL), str(corpo.get('titulo') or ''))
    log('reunião: gravação iniciada' if r.get('ok') else 'reunião: não iniciou', r.get('erro', ''))
    return jresp(r)


async def api_reuniao_parar(req):
    if reuniao is None:
        return _sem_reuniao()
    r = await asyncio.to_thread(reuniao.parar_pc)
    log('reunião: gravação parada', r.get('id', r.get('erro', '')))
    return jresp(r)


async def api_reuniao_abrir(req):
    if reuniao is None:
        return _sem_reuniao()
    corpo = await req.json()
    return jresp({'ok': await asyncio.to_thread(reuniao.abrir_md, str(corpo.get('id', '')))})


async def api_reuniao_reprocessar(req):
    if reuniao is None:
        return _sem_reuniao()
    corpo = await req.json()
    return jresp(reuniao.reprocessar(str(corpo.get('id', ''))))


async def subir_celular(app_):
    await celular_web.iniciar(TERMINAIS, log)


async def api_encerrar(req):
    t = TERMINAIS.get(req.match_info['id'])
    if t:
        t.encerrar()
        TERMINAIS.pop(t.id, None)
    return jresp({'ok': True})


async def api_print_img(req):
    nome = req.match_info['nome']
    f = PRINTS / nome
    if f.parent != PRINTS or not f.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={'Cache-Control': 'no-store'})


async def api_print_caminho(req):
    f = PRINTS / req.query.get('nome', '')
    if f.parent != PRINTS or not f.exists():
        raise web.HTTPNotFound()
    return jresp({'caminho': str(f)})


async def api_print_enviar(req):
    """Escreve o caminho do último print no terminal escolhido, sem apertar Enter: você completa a pergunta."""
    corpo = await req.json()
    t = TERMINAIS.get(corpo.get('terminal', ''))
    if not t or not ULTIMO_PRINT['arquivo']:
        return jresp({'erro': 'sem terminal ou sem print'}, 400)
    t.escrever(' ' + str(PRINTS / ULTIMO_PRINT['arquivo']) + ' ')
    return jresp({'ok': True})


async def api_abrir(req):
    """Abre um arquivo ou pasta no programa padrão (só dentro da pasta de trabalho). Aceita {caminho} ou {projeto}."""
    corpo = await req.json()
    alvo = (dados.CC / corpo['projeto'] if corpo.get('projeto') else Path(corpo.get('caminho', ''))).resolve()
    if dados.CC.resolve() not in alvo.parents and alvo != dados.CC.resolve():
        return jresp({'erro': 'fora da pasta de trabalho'}, 403)
    if not alvo.exists():
        return jresp({'erro': 'não existe'}, 404)
    os.startfile(str(alvo))
    return jresp({'ok': True})


async def ws_terminal(req):
    t = TERMINAIS.get(req.match_info['id'])
    if not t:
        raise web.HTTPNotFound()
    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(req)
    if t.buffer:
        await ws.send_str(json.dumps({'t': 'o', 'd': t.buffer}))
    t.clientes.add(ws)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            m = json.loads(msg.data)
            if m.get('t') == 'i':
                if t.hibernada:   # qualquer tecla acorda (a tecla em si não vai: o Claude ainda está abrindo)
                    t.acordar()
                    continue
                t.escrever(m['d'])
            elif m.get('t') == 'r':
                t.redimensionar(int(m['l']), int(m['c']))
    finally:
        t.clientes.discard(ws)
    return ws


def app():
    a = web.Application(middlewares=[guarda])
    a.router.add_get('/', index)
    a.router.add_get('/api/painel', api_painel)
    a.router.add_get('/api/tarefas', api_tarefas)
    a.router.add_get('/api/projeto', api_projeto)
    a.router.add_post('/api/sessao', api_nova_sessao)
    a.router.add_post('/api/sessao/{id}/encerrar', api_encerrar)
    a.router.add_post('/api/sessao/{id}/acordar', api_acordar)
    a.router.add_post('/api/sessao/{id}/hibernar', api_hibernar)
    a.router.add_post('/api/nome', api_nome)
    a.router.add_get('/api/conversas', api_conversas)
    a.router.add_post('/api/status', api_status)
    a.router.add_post('/api/prefs', api_prefs)
    a.router.add_get('/api/conectores', api_conectores)
    a.router.add_post('/api/conectores', api_conectores_mudar)
    a.router.add_post('/api/conectores/atualizar', api_conectores_atualizar)
    a.router.add_get('/api/celular', api_celular)
    a.router.add_post('/api/celular/cadastro', api_celular_cadastro)
    a.router.add_post('/api/celular/remover', api_celular_remover)
    a.router.add_get('/api/print/caminho', api_print_caminho)
    a.router.add_get('/api/print/{nome}', api_print_img)
    a.router.add_post('/api/print/enviar', api_print_enviar)
    a.router.add_post('/api/abrir', api_abrir)
    a.router.add_post('/api/reuniao/iniciar', api_reuniao_iniciar)
    a.router.add_post('/api/reuniao/parar', api_reuniao_parar)
    a.router.add_post('/api/reuniao/abrir', api_reuniao_abrir)
    a.router.add_post('/api/reuniao/reprocessar', api_reuniao_reprocessar)
    a.router.add_get('/ws/terminal/{id}', ws_terminal)
    a.router.add_static('/static/', ESTATICO, show_index=False)
    a.on_startup.append(reabrir)
    a.on_startup.append(subir_celular)
    return a


if __name__ == '__main__':
    dados.CC.mkdir(parents=True, exist_ok=True)   # pasta de trabalho (WORKSPACE): cada subpasta é um projeto
    threading.Thread(target=vigiar_prints, daemon=True).start()
    threading.Thread(target=vigiar_abertas, daemon=True).start()
    threading.Thread(target=vigiar_hibernar, daemon=True).start()
    conectores.configurar(CLAUDE_EXE, ambiente_sessao)
    conectores.atualizar_em_2o_plano()   # lista do menu Conectores (claude mcp list, ~10 s)
    celular.iniciar()  # aviso no celular (só age com PAINEL_URL configurado)
    threading.Thread(target=lambda: (dados.projetos(), dados.tarefas()), daemon=True).start()  # aquece o cache
    if reuniao:
        reuniao.garantir()  # gravação de reunião: fila de transcrição, limpeza dos áudios (15 dias) e retomada
    (DADOS / 'porta.txt').write_text(str(PORTA))
    log('servidor iniciado na porta', PORTA)
    web.run_app(app(), host='127.0.0.1', port=PORTA, print=None, access_log=None)
