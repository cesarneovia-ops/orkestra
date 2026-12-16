# Orkestra — painel do CELULAR (opcional).
# Caminho: celular → https://<PAINEL_URL> (Caddy numa VM pequena) → túnel SSH de SAÍDA do computador → 127.0.0.1:8767.
# Entrada SÓ pela digital (chave de acesso / WebAuthn), conferida AQUI no computador. Cadastro de celular só com o QR que
# o painel do computador mostra (vale 5 min, uso único). O celular vê as sessões e responde as que foram abertas pelo painel.
# Nada aqui escuta fora de 127.0.0.1; a VM só repassa a conexão. Chaves públicas e sessões ficam em _dados/.
import asyncio, hashlib, json, os, secrets, subprocess, threading, time
from pathlib import Path

import pyte
from aiohttp import web
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)

import celular
import dados
try:
    import reuniao   # gravação de reunião (opcional)
except Exception:  # noqa: BLE001
    reuniao = None

APP = Path(__file__).resolve().parent
DADOS = APP / '_dados'
ESTATICO = APP / 'static'
PORTA = int(dados.cfg('PORTA_CELULAR', '8767'))
CHAVES = DADOS / 'celular_chaves.json'      # chaves PÚBLICAS dos celulares cadastrados
SESSOES = DADOS / 'celular_sessoes.json'    # só o hash dos cookies de entrada + validade
DURACAO = 12 * 3600                         # entrada vale 12 h, depois pede a digital de novo
COOKIE = 'mc'


def config():
    """Endereço público do painel do celular (PAINEL_URL no orkestra.env). Sem ele, o celular fica desligado."""
    url = (dados.cfg('PAINEL_URL') or '').rstrip('/')
    if '://' not in url:
        return None, None
    return url, url.split('://', 1)[1].split('/')[0].split(':')[0]


ORIGEM, RP_ID = config()
_log = None          # função de log do servidor (injetada)
_terminais = None    # dict TERMINAIS do servidor (injetado)


def log(*a):
    if _log:
        _log('celular:', *a)


def _ler(f, padrao):
    try:
        return json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return padrao


def _gravar(f, obj):
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, f)


# ------------------------------------------------------------------ cadastro (QR do painel do computador)
_cadastros = {}    # token -> {'expira', 'desafio'}
_desafios = {}     # id -> (desafio, expira)   (entrada)
_falhas = []       # horários das falhas de entrada (trava depois de 5 em 15 min)


def novo_cadastro():
    """Chamado pelo painel do computador: token de uso único, 5 min. Devolve a URL e o QR em SVG."""
    import io
    import qrcode
    import qrcode.image.svg
    agora = time.time()
    for k in [k for k, v in _cadastros.items() if v['expira'] < agora]:
        _cadastros.pop(k, None)
    tok = secrets.token_urlsafe(24)
    _cadastros[tok] = {'expira': agora + 300, 'desafio': None}
    url = f'{ORIGEM}/?cadastro={tok}'
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2).save(buf)
    log('QR de cadastro gerado (vale 5 min)')
    return {'url': url, 'svg': buf.getvalue().decode('utf-8'), 'expira': agora + 300}


def chaves():
    return _ler(CHAVES, [])


def remover_chave(id_):
    ks = [k for k in chaves() if k['id'] != id_]
    _gravar(CHAVES, ks)
    log('celular removido', id_[:8])
    return ks


def resumo_local():
    """Para o painel do computador: celulares cadastrados e situação do túnel."""
    return {'chaves': [{'id': k['id'], 'nome': k.get('nome', 'Celular'), 'criado': k.get('criado'), 'usado': k.get('usado')}
                       for k in chaves()], 'tunel': dict(TUNEL), 'endereco': ORIGEM}


# ------------------------------------------------------------------ entrada (cookie)
def _hash(t):
    return hashlib.sha256(t.encode()).hexdigest()


def _nova_sessao(resp):
    tok = secrets.token_urlsafe(32)
    s = {k: v for k, v in _ler(SESSOES, {}).items() if v > time.time()}
    s[_hash(tok)] = time.time() + DURACAO
    _gravar(SESSOES, s)
    resp.set_cookie(COOKIE, tok, max_age=DURACAO, httponly=True, secure=True, samesite='Strict', path='/')


def _entrou(req):
    tok = req.cookies.get(COOKIE)
    return bool(tok) and _ler(SESSOES, {}).get(_hash(tok), 0) > time.time()


def _travado():
    agora = time.time()
    _falhas[:] = [t for t in _falhas if agora - t < 900]
    return len(_falhas) >= 5


def _falhou(motivo, req):
    _falhas.append(time.time())
    log('FALHA de entrada:', motivo, '| IP', req.headers.get('X-Forwarded-For', '?'))


# ------------------------------------------------------------------ segurança das requisições
@web.middleware
async def guarda(req, handler):
    if req.host != RP_ID and req.host.split(':')[0] not in ('127.0.0.1', 'localhost'):
        return web.Response(status=403, text='host')
    if req.method == 'POST':
        if req.headers.get('Origin') != ORIGEM or req.headers.get('X-MC') != '1':
            return web.Response(status=403, text='origem')
    if req.path.startswith('/api/') and not _entrou(req):
        return web.json_response({'erro': 'entrar'}, status=401)
    resp = await handler(req)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['Content-Security-Policy'] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                              "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
    return resp


def jresp(obj, status=200):
    return web.json_response(obj, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))


# ------------------------------------------------------------------ rotas: página
async def pagina(req):
    html = (ESTATICO / 'celular.html').read_text(encoding='utf-8')
    for arq in ('celular.js', 'celular.css'):
        html = html.replace(f'/static/{arq}"', f'/static/{arq}?v={int((ESTATICO / arq).stat().st_mtime)}"')
    return web.Response(text=html, content_type='text/html')


async def manifesto(req):
    # ícones 192/512 (+ maskable) e service worker = o Chrome oferece "Instalar app"
    return jresp({'id': '/', 'name': 'Orkestra', 'short_name': 'Orkestra', 'description': 'Orkestra — sessões do Claude no computador',
                  'lang': 'pt-BR', 'start_url': '/', 'scope': '/', 'display': 'standalone', 'orientation': 'portrait',
                  'background_color': '#000000', 'theme_color': '#000000',
                  'icons': [{'src': '/static/icone-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
                            {'src': '/static/icone-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
                            {'src': '/static/icone-mask.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'}]})


async def service_worker(req):
    return web.FileResponse(ESTATICO / 'celular_sw.js', headers={'Content-Type': 'application/javascript'})


async def estado(req):
    return jresp({'entrou': _entrou(req), 'tem_chave': bool(chaves()), 'travado': _travado()})


# ------------------------------------------------------------------ rotas: cadastro
async def cadastro_opcoes(req):
    corpo = await req.json()
    c = _cadastros.get(str(corpo.get('token', '')))
    if not c or c['expira'] < time.time():
        _falhou('QR de cadastro inválido ou vencido', req)
        return jresp({'erro': 'Este QR venceu. Gere outro no painel do computador.'}, 400)
    op = generate_registration_options(
        rp_id=RP_ID, rp_name='Orkestra', user_name='orkestra', user_id=b'orkestra-usuario', user_display_name='Orkestra',
        authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.PREFERRED,
                                                               user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(k['id'])) for k in chaves()])
    c['desafio'] = op.challenge
    return web.Response(text=options_to_json(op), content_type='application/json')


async def cadastro_fim(req):
    corpo = await req.json()
    tok = str(corpo.get('token', ''))
    c = _cadastros.get(tok)
    if not c or c['expira'] < time.time() or not c['desafio']:
        _falhou('cadastro sem QR válido', req)
        return jresp({'erro': 'Este QR venceu. Gere outro no painel do computador.'}, 400)
    try:
        v = verify_registration_response(credential=corpo['credencial'], expected_challenge=c['desafio'],
                                         expected_rp_id=RP_ID, expected_origin=ORIGEM, require_user_verification=True)
    except Exception as e:  # noqa: BLE001
        _falhou(f'cadastro recusado: {e}', req)
        return jresp({'erro': 'O celular não confirmou a digital. Tente de novo.'}, 400)
    _cadastros.pop(tok, None)   # uso único
    ks = chaves()
    nome = str(corpo.get('nome') or 'Celular')[:40]
    ks.append({'id': bytes_to_base64url(v.credential_id), 'chave': bytes_to_base64url(v.credential_public_key),
               'contador': v.sign_count, 'nome': nome, 'criado': time.time(), 'usado': None})
    _gravar(CHAVES, ks)
    log('celular CADASTRADO:', nome)
    resp = jresp({'ok': True})
    _nova_sessao(resp)
    return resp


# ------------------------------------------------------------------ rotas: entrada com a digital
async def entrar_opcoes(req):
    if _travado():
        return jresp({'erro': 'Muitas tentativas. Espere 15 minutos.'}, 429)
    ks = chaves()
    if not ks:
        return jresp({'erro': 'Nenhum celular cadastrado. Use o QR do painel do computador.'}, 400)
    op = generate_authentication_options(rp_id=RP_ID, user_verification=UserVerificationRequirement.REQUIRED,
                                         allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(k['id']))
                                                            for k in ks])
    did = secrets.token_urlsafe(12)
    agora = time.time()
    for k in [k for k, v in _desafios.items() if v[1] < agora]:
        _desafios.pop(k, None)
    _desafios[did] = (op.challenge, agora + 120)
    o = json.loads(options_to_json(op))
    o['_id'] = did
    return jresp(o)


async def entrar_fim(req):
    if _travado():
        return jresp({'erro': 'Muitas tentativas. Espere 15 minutos.'}, 429)
    corpo = await req.json()
    d = _desafios.pop(str(corpo.get('id', '')), None)
    cred = corpo.get('credencial') or {}
    ks = chaves()
    k = next((x for x in ks if x['id'] == cred.get('id')), None)
    if not d or d[1] < time.time() or not k:
        _falhou('entrada sem desafio válido ou chave desconhecida', req)
        return jresp({'erro': 'Não reconheci este celular.'}, 401)
    try:
        v = verify_authentication_response(credential=cred, expected_challenge=d[0], expected_rp_id=RP_ID,
                                           expected_origin=ORIGEM, credential_public_key=base64url_to_bytes(k['chave']),
                                           credential_current_sign_count=k.get('contador', 0), require_user_verification=True)
    except Exception as e:  # noqa: BLE001
        _falhou(f'digital recusada: {e}', req)
        return jresp({'erro': 'Digital não confirmada.'}, 401)
    k['contador'], k['usado'] = v.new_sign_count, time.time()
    _gravar(CHAVES, ks)
    log('entrada pela digital:', k.get('nome'))
    resp = jresp({'ok': True})
    _nova_sessao(resp)
    return resp


async def sair(req):
    tok = req.cookies.get(COOKIE)
    if tok:
        s = _ler(SESSOES, {})
        s.pop(_hash(tok), None)
        _gravar(SESSOES, s)
    resp = jresp({'ok': True})
    resp.del_cookie(COOKIE, path='/')
    return resp


# ------------------------------------------------------------------ rotas: sessões (só depois de entrar)
def _tela(t, linhas=None):
    """Texto da tela atual do terminal (emulado com pyte a partir do que o terminal já mostrou)."""
    cols, lin = getattr(t, 'tamanho', (140, 40))
    sc = pyte.Screen(cols, lin)
    st = pyte.Stream(sc)
    try:
        st.feed(t.buffer[-200_000:])
    except Exception:  # noqa: BLE001
        pass
    out = [l.rstrip() for l in sc.display]
    while out and not out[-1]:
        out.pop()
    return '\n'.join(out)


_SUG = {}   # id do terminal -> (marca do buffer, sugestão)


def _sugestao(t):
    """Texto sugerido pelo Claude (o cinza na caixa de digitar, aceito com Tab no computador). Só aparece quando o cursor
    está logo depois do '> ' com texto à frente (o que você digita deixa o cursor no FIM); exemplo ('Try "…"') não conta."""
    marca = (len(t.buffer), hash(t.buffer[-256:]))
    if _SUG.get(t.id, (None,))[0] == marca:
        return _SUG[t.id][1]
    cols, lin = getattr(t, 'tamanho', (140, 40))
    sc = pyte.Screen(cols, lin)
    try:
        pyte.Stream(sc).feed(t.buffer[-200_000:])
    except Exception:  # noqa: BLE001
        pass
    y, x, sug = sc.cursor.y, sc.cursor.x, None
    lin_txt = lambda n: ''.join(sc.buffer[n][i].data for i in range(cols)).replace('\xa0', ' ').rstrip()   # o '>' vem com espaço não separável
    linha = lin_txt(y)
    # cursor parado logo depois do '> ' com texto à frente = sugestão (cinza ou apagado, tanto faz)
    if x == 2 and linha[:2] in ('> ', '\u276f ') and linha[2:].strip():
        partes = [linha[2:].strip()]
        for n in range(y + 1, lin):   # sugestão longa quebra em mais linhas, até a linha de baixo da caixa
            l2 = lin_txt(n)
            if not l2.startswith('  ') or not l2.strip() or l2.lstrip().startswith('\u2500'):
                break
            partes.append(l2.strip())
        sug = ' '.join(partes)
        if sug.startswith('Try "'):
            sug = None
    _SUG[t.id] = (marca, sug)
    return sug


def _lista():
    sess = dados.sessoes()
    por_pid = {s['pid']: s for s in sess}
    out, vistos = [], set()
    for t in list(_terminais.values()):
        if getattr(t, 'hibernada', False):   # fechada para liberar memória; responder acorda
            out.append({'id': t.id, 'conversa': t.conversa(), 'nome': dados.maiuscula(t.nome), 'projeto': t.projeto,
                        'estado': 'hibernada', 'desde': t.hibernada_em, 'claude': 'Hibernada para liberar memória. Responda para acordar.',
                        'pedido': None, 'responde': True, 'sugestao': None})
            continue
        if not t.vivo():
            continue
        s = por_pid.get(t.pid) or {}
        vistos.add(t.pid)
        out.append({'id': t.id, 'conversa': t.conversa(), 'nome': dados.maiuscula(t.nome), 'projeto': t.projeto,
                    'estado': s.get('estado'), 'desde': s.get('desde'), 'claude': s.get('claude'), 'pedido': s.get('pedido'),
                    'responde': True, 'sugestao': _sugestao(t) if s.get('estado') == 'idle' else None})
    for s in sess:
        if s['pid'] in vistos:
            continue
        out.append({'id': None, 'conversa': s['id'], 'nome': s['nome'], 'projeto': s.get('projeto'), 'estado': s['estado'],
                    'desde': s['desde'], 'claude': s['claude'], 'pedido': s['pedido'], 'responde': False})
    ordem = {'idle': 0, 'busy': 1}
    out.sort(key=lambda x: (ordem.get(x['estado'], 2), -(x['desde'] or 0)))
    return out


async def api_sessoes(req):
    lista = await asyncio.get_running_loop().run_in_executor(None, _lista)
    return jresp({'lista': lista, 'agora': time.time(), 'notificacoes': bool(dados.preferencias().get('notificacoes'))})


async def api_notif(req):
    corpo = await req.json()
    dados.definir_preferencia('notificacoes', bool(corpo.get('ligar')))
    log('notificações', 'LIGADAS' if corpo.get('ligar') else 'desligadas', 'pelo celular')
    return jresp({'notificacoes': bool(dados.preferencias().get('notificacoes'))})


async def api_tela(req):
    t = _terminais.get(req.match_info['id'])
    if not t:
        return jresp({'erro': 'sessão não encontrada'}, 404)
    txt = await asyncio.get_running_loop().run_in_executor(None, _tela, t)
    return jresp({'tela': txt})


TECLAS = {'enter': '\r', 'esc': '\x1b', 'cima': '\x1b[A', 'baixo': '\x1b[B', 'tab': '\t',
          '1': '1', '2': '2', '3': '3', 'shift-tab': '\x1b[Z'}


async def api_enviar(req):
    corpo = await req.json()
    t = _terminais.get(str(corpo.get('id', '')))
    if t and getattr(t, 'hibernada', False):   # acorda e espera o Claude ficar pronto (até ~30 s) antes de digitar
        t.acordar()
        for _ in range(60):
            await asyncio.sleep(0.5)
            try:
                if json.loads((dados.SESSOES / f'{t.pid}.json').read_text(encoding='utf-8')).get('status') == 'idle':
                    break
            except (OSError, ValueError):
                pass
        await asyncio.sleep(1)
        log('sessão acordada pelo celular:', t.nome)
    if not t or not t.vivo():
        return jresp({'erro': 'Essa sessão não está aberta no painel.'}, 404)
    texto, tecla = corpo.get('texto'), corpo.get('tecla')
    if texto:
        texto = str(texto)[:8000].replace('\r\n', '\n')
        t.escrever(texto)
        await asyncio.sleep(0.3)
        t.escrever('\r')
        log('resposta enviada pelo celular para', t.nome, f'({len(texto)} caracteres)')
    elif tecla in TECLAS:
        t.escrever(TECLAS[tecla])
        log('tecla pelo celular:', tecla, '→', t.nome)
    else:
        return jresp({'erro': 'nada para enviar'}, 400)
    return jresp({'ok': True})


# ------------------------------------------------------------------ avisos pelo próprio app (push do Chrome)
# O app instalado assina o push do Chrome; o computador manda o aviso (celular.enviar) com o nome e o ícone do Orkestra.
async def api_push_chave(req):
    return jresp({'chave': celular.push_chave_publica()})


async def api_push_assinar(req):
    corpo = await req.json()
    a = corpo.get('assinatura') or {}
    if not str(a.get('endpoint', '')).startswith('https://') or not (a.get('keys') or {}).get('p256dh'):
        return jresp({'erro': 'assinatura inválida'}, 400)
    nova = celular.push_guardar(a, str(corpo.get('nome') or 'Celular')[:40])
    if nova:
        log('avisos do app ATIVADOS neste celular')
    return jresp({'ok': True, 'total': len(celular.push_assinaturas())})


async def api_push_cancelar(req):
    corpo = await req.json()
    celular.push_remover(str(corpo.get('endpoint', '')))
    log('avisos do app desativados neste celular')
    return jresp({'ok': True})


async def api_push_teste(req):
    n = await asyncio.get_running_loop().run_in_executor(
        None, celular.enviar_push, 'Orkestra · Teste de aviso', 'Este aviso veio do app Orkestra. Toque para abrir.', ORIGEM + '/', 'teste')
    log('aviso de teste pelo app:', 'entregue' if n else 'FALHOU')
    return jresp({'ok': bool(n)})


# ------------------------------------------------------------------ reunião pelo celular (recurso opcional)
# O celular grava (MediaRecorder, Opus) e manda pedaços de ~10 s. Se a rede cair, ele guarda os pedaços no próprio
# aparelho (IndexedDB) e reenvia depois, sempre em ordem: iniciar → pedaços → parar. Tudo idempotente.
PEDACO_MAX = 8 * 1024 * 1024


async def api_reuniao(req):
    loop = asyncio.get_running_loop()
    proj = await loop.run_in_executor(None, dados.projetos)
    pessoais = {p['nome'] for p in proj if p.get('pessoal')}
    r = await loop.run_in_executor(None, reuniao.resumo)
    nomes = await loop.run_in_executor(None, reuniao.projetos)
    return jresp({'projetos': [{'nome': n, 'pessoal': n in pessoais} for n in nomes],
                  'pc_gravando': bool(r.get('gravando')), 'recentes': r.get('recentes') or []})


async def api_reuniao_iniciar(req):
    c = await req.json()
    r = await asyncio.to_thread(reuniao.cel_iniciar, str(c.get('id') or ''), str(c.get('projeto') or ''),
                                str(c.get('titulo') or ''), c.get('inicio'))
    if r.get('ok') and not r.get('repetido'):
        log('reunião pelo celular: início', c.get('id'), '|', c.get('projeto'))
    return jresp(r, 200 if r.get('ok') else 400)


async def api_reuniao_pedaco(req):
    try:
        id_, seg, seq = req.query.get('id', ''), int(req.query.get('seg', '-1')), int(req.query.get('seq', '-1'))
    except ValueError:
        return jresp({'ok': False, 'erro': 'parâmetros inválidos'}, 400)
    # o limite geral continua 64 KB; só esta rota (já com login) aceita até 8 MB, lido aos poucos
    partes, total = [], 0
    while True:
        b = await req.content.read(64 * 1024)
        if not b:
            break
        total += len(b)
        if total > PEDACO_MAX:
            return jresp({'ok': False, 'erro': 'pedaço grande demais'}, 413)
        partes.append(b)
    corpo = b''.join(partes)
    if not corpo:
        return jresp({'ok': False, 'erro': 'pedaço vazio'}, 400)
    r = await asyncio.to_thread(reuniao.cel_pedaco, id_, seg, seq, corpo)
    return jresp(r, 200 if r.get('ok') else (410 if r.get('desconhecida') else 400))


async def api_reuniao_parar(req):
    c = await req.json()
    cont = c.get('contagem') if isinstance(c.get('contagem'), dict) else {}
    try:
        dur = int(float(c.get('duracao_s') or 0)) or None
    except (TypeError, ValueError):
        dur = None
    r = await asyncio.to_thread(reuniao.cel_parar, str(c.get('id') or ''), cont, dur)
    if r.get('ok') and not r.get('repetido'):
        log('reunião pelo celular: fim', c.get('id'))
    return jresp(r, 200 if r.get('ok') else (410 if r.get('desconhecida') else 400))


# ------------------------------------------------------------------ resumo das tarefas no celular (só leitura)
def _resumo_tarefas():
    grupos = {g: [] for g in dados.GRUPOS}
    for p in dados.projetos():
        grupos.setdefault(dados.status_projeto(p['nome']), []).append(
            {'nome': p['nome'], 'pessoal': bool(p.get('pessoal')), 'resumo': (p.get('resumo') or [])[:1], 'ultima': p.get('ultima')})
    for g in grupos.values():
        g.sort(key=lambda x: -(x['ultima'] or 0))
    lemb = [{k: l.get(k) for k in ('projeto', 'texto', 'pessoal')} for l in dados.lembretes()]
    try:
        tar = dados.tarefas().get('lista') or []
    except Exception as e:   # noqa: BLE001  (PowerShell falhou: o resto do resumo continua)
        tar = []
        log('resumo do celular: tarefas falharam:', e)
    return {'grupos': [{'nome': g, 'projetos': grupos[g]} for g in grupos], 'lembretes': lemb, 'tarefas': tar,
            'agora': time.time()}


async def api_resumo(req):
    return jresp(await asyncio.get_running_loop().run_in_executor(None, _resumo_tarefas))


def _arquivo(arq):
    async def h(req):
        return web.FileResponse(ESTATICO / arq)
    return h


def app():
    a = web.Application(middlewares=[guarda], client_max_size=64 * 1024)
    a.router.add_get('/', pagina)
    a.router.add_get('/manifest.json', manifesto)
    a.router.add_get('/sw.js', service_worker)
    a.router.add_get('/auth/estado', estado)
    a.router.add_post('/auth/cadastro/opcoes', cadastro_opcoes)
    a.router.add_post('/auth/cadastro/fim', cadastro_fim)
    a.router.add_post('/auth/entrar/opcoes', entrar_opcoes)
    a.router.add_post('/auth/entrar/fim', entrar_fim)
    a.router.add_post('/auth/sair', sair)
    a.router.add_get('/api/sessoes', api_sessoes)
    a.router.add_get('/api/tela/{id}', api_tela)
    a.router.add_post('/api/enviar', api_enviar)
    a.router.add_post('/api/notif', api_notif)
    a.router.add_get('/api/push/chave', api_push_chave)
    a.router.add_post('/api/push/assinar', api_push_assinar)
    a.router.add_post('/api/push/cancelar', api_push_cancelar)
    a.router.add_post('/api/push/teste', api_push_teste)
    if reuniao is not None:
        a.router.add_get('/api/reuniao', api_reuniao)
        a.router.add_post('/api/reuniao/iniciar', api_reuniao_iniciar)
        a.router.add_post('/api/reuniao/pedaco', api_reuniao_pedaco)
        a.router.add_post('/api/reuniao/parar', api_reuniao_parar)
    a.router.add_get('/api/resumo', api_resumo)
    for arq in ('celular.js', 'celular.css', 'orkestra.png', 'icone-192.png', 'icone-512.png', 'icone-mask.png', 'icone-badge.png'):
        a.router.add_get(f'/static/{arq}', _arquivo(arq))
    return a


async def iniciar(terminais, funcao_log):
    """Sobe o servidor do celular (só 127.0.0.1) no loop do servidor do painel e o túnel até a VM."""
    global _terminais, _log
    _terminais, _log = terminais, funcao_log
    if not ORIGEM:
        log('celular desligado (sem PAINEL_URL no orkestra.env)')
        return
    runner = web.AppRunner(app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', PORTA).start()
    threading.Thread(target=_manter_tunel, daemon=True).start()
    log('servidor do celular em 127.0.0.1:%d, endereço %s' % (PORTA, ORIGEM))


# ------------------------------------------------------------------ túnel de saída computador → VM
TUNEL = {'estado': 'desligado', 'desde': None, 'erro': None}
SSH = r'C:\Windows\System32\OpenSSH\ssh.exe'
CHAVE_TUNEL = os.path.expanduser(dados.cfg('TUNEL_CHAVE', str(Path.home() / '.ssh' / 'orkestra_tunel')))
VM = dados.cfg('VM_SSH')          # usuario@ip-da-vm


def _manter_tunel():
    espera = 10
    while True:
        if not VM:
            TUNEL.update(estado='sem VM', erro='VM_SSH vazio no orkestra.env')
            return
        if not Path(CHAVE_TUNEL).exists():
            TUNEL.update(estado='sem chave', erro=CHAVE_TUNEL)
            time.sleep(60)
            continue
        cmd = [SSH, '-N', '-T', '-i', CHAVE_TUNEL, '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
               '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30',
               '-o', 'ServerAliveCountMax=3', '-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=yes',
               '-o', f'UserKnownHostsFile={Path.home() / ".ssh" / "known_hosts"}',
               '-R', f'127.0.0.1:{PORTA}:127.0.0.1:{PORTA}', VM]
        inicio = time.time()
        TUNEL.update(estado='conectando', desde=inicio, erro=None)
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                 creationflags=0x08000000)
            time.sleep(4)
            if p.poll() is None:
                TUNEL.update(estado='conectado', desde=time.time())
                log('túnel até a VM conectado')
            err = p.communicate()[1].decode('utf-8', errors='ignore').strip()
            TUNEL.update(estado='caiu', erro=err[-200:] or f'saiu com {p.returncode}')
            log('túnel caiu:', (err[-160:] or p.returncode))
        except Exception as e:  # noqa: BLE001
            TUNEL.update(estado='erro', erro=str(e)[:200])
        espera = 10 if time.time() - inicio > 120 else min(espera * 2, 60)   # no máximo 1 min entre tentativas
        time.sleep(espera)
