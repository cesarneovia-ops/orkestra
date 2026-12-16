# Orkestra — aviso no celular. Roda dentro do servidor do painel: a cada 3 s olha as sessões do Claude e, quando uma
# passa a "Espera você" E o botão Notificações do topo está ligado, manda um aviso ao celular pelo próprio app Orkestra
# (Web Push do Chrome, com o nome e o ícone do app). O ntfy (https://ntfy.sh) é uma reserva opcional.
# Configuração em ../orkestra.env (NUNCA publicar esse arquivo):
#   PAINEL_URL=https://<endereço do painel no celular>        (obrigatório para ligar o celular)
#   NTFY_URL=https://ntfy.sh   NTFY_TOPICO=<tópico>   NTFY_TOKEN=<token>   (opcional: reserva se o push falhar)
# Sem PAINEL_URL, não faz nada.
import base64, json, threading, time, urllib.request

import dados

_ultimo = {}        # estado anterior por sessão
_enviados = []      # histórico curto (para o painel mostrar)


def config():
    c = dados.ENV
    return c if c.get('PAINEL_URL') else None


# ------------------------------------------------------------------ push do app Orkestra (Web Push / VAPID)
# Chaves VAPID geradas na primeira vez em _dados/celular_vapid.pem (privada) e celular_vapid_pub.txt;
# assinaturas dos celulares em _dados/celular_push.json.
PUSH = dados.APPD / 'celular_push.json'
VAPID_PEM = dados.APPD / 'celular_vapid.pem'
VAPID_PUB = dados.APPD / 'celular_vapid_pub.txt'
_trava_push = threading.Lock()


def garantir_vapid():
    """Cria o par de chaves VAPID se ainda não existir (uma vez só, por instalação)."""
    if VAPID_PEM.exists() and VAPID_PUB.exists():
        return
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid
    dados.APPD.mkdir(exist_ok=True)
    v = Vapid()
    v.generate_keys()
    v.save_key(str(VAPID_PEM))
    pub = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    VAPID_PUB.write_text(base64.urlsafe_b64encode(pub).decode().rstrip('='), encoding='utf-8')
    dados_log('chaves do aviso pelo app (VAPID) criadas')


def push_chave_publica():
    try:
        garantir_vapid()
    except Exception as e:  # noqa: BLE001
        dados_log(f'não criou as chaves VAPID: {type(e).__name__}: {e}'[:200])
    return VAPID_PUB.read_text(encoding='utf-8').strip() if VAPID_PUB.exists() else None


def push_assinaturas():
    try:
        return json.loads(PUSH.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []


def _push_gravar(lista):
    tmp = PUSH.with_suffix('.tmp')
    tmp.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(PUSH)


def push_guardar(assinatura, nome):
    """Guarda (ou renova) a assinatura do app. Devolve True se é nova."""
    with _trava_push:
        lista = push_assinaturas()
        ant = next((x for x in lista if x['assinatura'].get('endpoint') == assinatura.get('endpoint')), None)
        if ant:
            ant['assinatura'], ant['visto'] = assinatura, time.time()
        else:
            lista.append({'assinatura': assinatura, 'nome': nome, 'criado': time.time(), 'visto': time.time()})
        _push_gravar(lista)
        return ant is None


def push_remover(endpoint):
    with _trava_push:
        _push_gravar([x for x in push_assinaturas() if x['assinatura'].get('endpoint') != endpoint])


def enviar_push(titulo, texto, clique=None, tag=None):
    """Manda o aviso a cada app assinado. Devolve quantos aceitaram. Assinatura vencida (404/410) sai da lista."""
    lista = push_assinaturas()
    c = config()
    if not lista or not c or not VAPID_PEM.exists():
        return 0
    from pywebpush import WebPushException, webpush
    url = c['PAINEL_URL'].rstrip('/')
    corpo = json.dumps({'titulo': titulo, 'texto': texto[:600], 'url': clique or url + '/', 'tag': tag or 'orkestra'}, ensure_ascii=False)
    ok, vencidas = 0, []
    for x in lista:
        try:
            webpush(subscription_info=x['assinatura'], data=corpo, vapid_private_key=str(VAPID_PEM),
                    vapid_claims={'sub': url}, ttl=900, headers={'Urgency': 'high'}, timeout=15)
            ok += 1
        except WebPushException as e:
            st = getattr(e.response, 'status_code', None)
            if st in (404, 410):
                vencidas.append(x['assinatura'].get('endpoint'))
            dados_log(f'aviso pelo app falhou: HTTP {st}')
        except Exception as e:  # noqa: BLE001
            dados_log(f'aviso pelo app falhou: {type(e).__name__}')
    for ep in vencidas:
        push_remover(ep)
        dados_log('assinatura do app vencida: removida (abrir o app de novo para reativar)')
    return ok


def enviar(titulo, texto, prioridade=4, clique=None, c=None):
    c = c or config()
    if not c:
        return False
    if push_assinaturas():   # app Orkestra primeiro; ntfy só se nenhum app aceitou
        tag = clique.rsplit('sessao=', 1)[-1] if clique and 'sessao=' in clique else None
        if enviar_push(titulo, texto, clique, tag):
            _enviados.append({'quando': time.time(), 'titulo': titulo, 'ok': True, 'via': 'app'})
            del _enviados[:-20]
            return True
    if not (c.get('NTFY_URL') and c.get('NTFY_TOPICO')):
        _enviados.append({'quando': time.time(), 'titulo': titulo, 'ok': False})
        del _enviados[:-20]
        return False
    cab = {}
    if c.get('NTFY_TOKEN'):
        cab['Authorization'] = 'Bearer ' + c['NTFY_TOKEN']
    elif c.get('NTFY_USUARIO'):
        cab['Authorization'] = 'Basic ' + base64.b64encode(f"{c['NTFY_USUARIO']}:{c.get('NTFY_SENHA', '')}".encode()).decode()
    # ntfy aceita JSON no endereço raiz: título e texto com acento sem problema de cabeçalho
    corpo = {'topic': c['NTFY_TOPICO'], 'title': titulo, 'message': texto[:3000], 'priority': prioridade, 'tags': ['robot']}
    if clique:
        corpo['click'] = clique
    req = urllib.request.Request(c['NTFY_URL'].rstrip('/'), data=json.dumps(corpo).encode('utf-8'), method='POST',
                                 headers=cab | {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            ok = 200 <= r.status < 300
    except Exception as e:  # noqa: BLE001
        dados_log(f'aviso celular falhou: {type(e).__name__}')
        ok = False
    _enviados.append({'quando': time.time(), 'titulo': titulo, 'ok': ok, 'via': 'ntfy'})
    del _enviados[:-20]
    return ok


def dados_log(msg):
    try:
        dados.APPD.mkdir(exist_ok=True)
        with open(dados.APPD / 'servidor.log', 'a', encoding='utf-8') as f:
            f.write(time.strftime('%d/%m %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


def vigiar():
    primeira = True
    while True:
        try:
            c = config()
            for s in dados.sessoes():
                ant = _ultimo.get(s['id'])
                _ultimo[s['id']] = s['estado']
                if primeira or not c or ant is None or ant == 'idle' or s['estado'] != 'idle':
                    continue
                if not dados.preferencias().get('notificacoes'):   # botão "Notificações" do topo desligado
                    continue
                if s.get('pessoal') and c.get('AVISAR_PESSOAIS', '1') == '0':
                    continue
                clique = c['PAINEL_URL'].rstrip('/') + '/?sessao=' + s['id']
                enviar(f"Orkestra · {s['nome']} espera você", (s.get('claude') or 'Parou e espera você.')[:400], int(c.get('PRIORIDADE', '5')), clique, c)
            primeira = False
        except Exception as e:  # noqa: BLE001
            dados_log(f'vigia do celular: {type(e).__name__}: {e}'[:200])
        time.sleep(3)


def iniciar():
    threading.Thread(target=vigiar, daemon=True).start()


def historico():
    return {'ligado': bool(config()), 'enviados': list(reversed(_enviados))[:5]}
