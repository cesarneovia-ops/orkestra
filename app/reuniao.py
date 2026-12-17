"""Orkestra — gravação de reuniões pelo painel e pelo celular (recurso opcional).

Computador: o SERVIDOR grava (não o navegador) só áudio, em 2 canais — esquerdo = microfone (sala),
direito = som do computador (loopback WASAPI) —, em Ogg/Opus ~32 kbps, em pedaços de 5 min em
app\\_dados\\reunioes\\<id>\\parte_NNN.ogg. Se o servidor cair no meio, o que já foi gravado é processado
quando ele voltar.
Celular: o app grava com MediaRecorder (Opus) e manda pedaços de ~10 s; ficam em <id>\\seg_SSS_NNNNN.part
e, ao parar, cada segmento vira seg_SSS.webm.
Ao parar (os dois): junta tudo e transcreve pelo Groq (Whisper, conta gratuita) com a chave GROQ_API_KEY do
orkestra.env — só o texto com horário, sem identificar quem falou. Sem chave, guarda só o áudio. Grava
  <WORKSPACE>\\<Projeto>\\Reuniões\\AAAA-MM-DD HHhMM - <título>.md   ("Geral" -> <WORKSPACE>\\Reuniões).
Áudio guardado 15 dias e apagado sozinho (limpeza a cada hora). Aviso no celular quando fica pronto.
Bibliotecas (opcionais): soundcard (gravar no computador), numpy + av (juntar e converter o áudio), requests (Groq).
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import queue
import re
import threading
import time
import uuid
import warnings
from pathlib import Path

try:
    import numpy as np
except ImportError:     # recurso opcional: sem numpy o painel segue, só a reunião fica desligada
    np = None

import dados

APP = Path(__file__).resolve().parent
PASTA = dados.APPD / 'reunioes'
SR = 48000                    # captura e Opus
SR_TEXTO = 16000              # o que vai para a transcrição
PARTE_S = 5 * 60              # um arquivo a cada 5 min
BITRATE = 32000
DIAS_AUDIO = 15
MAX_HORAS = 4                 # gravação esquecida para sozinha
GERAL = 'Geral'
ID_OK = re.compile(r'^[0-9A-Za-z_-]{8,40}$')

_trava = threading.RLock()
_gravador = None              # gravação do computador em andamento
_fila = queue.Queue()         # ids para processar, um por vez
_iniciado = False


def log(msg):
    try:
        with open(dados.APPD / 'servidor.log', 'a', encoding='utf-8') as f:
            f.write(time.strftime('%d/%m %H:%M:%S ') + 'reunião: ' + str(msg)[:400] + '\n')
    except OSError:
        pass


# ------------------------------------------------------------------ registro de cada gravação (info.json)
def _info_path(id_):
    return PASTA / id_ / 'info.json'


def ler(id_):
    try:
        return json.loads(_info_path(id_).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def gravar_info(info):
    p = _info_path(info['id'])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, p)


def atualizar(id_, **campos):
    with _trava:
        info = ler(id_)
        if info is None:
            return None
        info.update(campos)
        gravar_info(info)
        return info


def todas():
    out = []
    if PASTA.is_dir():
        for d in PASTA.iterdir():
            i = ler(d.name) if d.is_dir() else None
            if i:
                out.append(i)
    return sorted(out, key=lambda i: i.get('inicio') or '', reverse=True)


def falta(computador=False):
    """Bibliotecas opcionais que não estão instaladas (para avisar no painel)."""
    import importlib.util
    mods = ['numpy', 'av', 'requests'] + (['soundcard'] if computador else [])
    return [m for m in mods if importlib.util.find_spec(m) is None]


# ------------------------------------------------------------------ projetos e destino
def projetos():
    return [GERAL] + [p['nome'] for p in dados.projetos() if p['nome'] != GERAL]


def projeto_valido(nome):
    return nome == GERAL or any(p['nome'] == nome for p in dados.projetos())


def pasta_destino(projeto):
    if projeto == GERAL:
        return dados.CC / 'Reuniões'
    return dados.CC / projeto / 'Reuniões'


def limpar_titulo(t):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', str(t or '')).strip(' .')
    return re.sub(r'\s+', ' ', t)[:80]


def nova(origem, projeto, titulo, id_=None, inicio=None):
    id_ = id_ or (time.strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6])
    info = {'id': id_, 'origem': origem, 'projeto': projeto, 'titulo': limpar_titulo(titulo),
            'inicio': inicio or dt.datetime.now().isoformat(timespec='seconds'), 'fim': None, 'duracao_s': None,
            'estado': 'gravando', 'etapa': '', 'md': None, 'erro': None, 'avisos': [],
            'apagar_audio_em': None, 'audio_apagado': False}
    with _trava:
        gravar_info(info)
    log(f'{origem}: início {id_} ({projeto})')
    return info


# ------------------------------------------------------------------ gravação no computador
class _Ogg:
    """Escreve Ogg/Opus estéreo aos poucos (cada parte começa do zero). Buffer pequeno + flush a cada bloco:
    se o servidor cair, perde no máximo ~1 s (com o buffer padrão perderia os últimos segundos)."""

    def __init__(self, caminho):
        import av
        self.f = open(caminho, 'wb')
        self.c = av.open(self.f, 'w', format='ogg', buffer_size=4096)
        self.s = self.c.add_stream('libopus', rate=SR)
        self.s.bit_rate = BITRATE
        self.s.layout = 'stereo'
        self.pts = 0

    def escrever(self, est):
        import av
        pcm = (np.clip(est, -1, 1) * 32767).astype(np.int16).reshape(1, -1)
        fr = av.AudioFrame.from_ndarray(pcm, format='s16', layout='stereo')
        fr.sample_rate = SR
        fr.pts = self.pts
        self.pts += len(est)
        for p in self.s.encode(fr):
            self.c.mux(p)
        self.f.flush()

    def fechar(self):
        try:
            for p in self.s.encode(None):
                self.c.mux(p)
            self.c.close()
        finally:
            self.f.close()


class Gravador:
    def __init__(self, info):
        self.info = info
        self.pasta = PASTA / info['id']
        self.parar_ev = threading.Event()
        self.buf = {'mic': [], 'pc': []}
        self.vivo = {'mic': False, 'pc': False}
        self.erro = {'mic': None, 'pc': None}
        self.nivel = {'mic': 0.0, 'pc': 0.0}
        self.t0 = time.time()
        self.amostras = 0
        self.lock = threading.Lock()
        self.fim_ev = threading.Event()
        self.auto = False

    # uma thread por fonte
    def _capturar(self, qual):
        try:
            import pythoncom  # noqa: F401  (se existir, inicializa o COM desta thread)
            pythoncom.CoInitialize()
        except Exception:  # noqa: BLE001
            pass
        try:
            import soundcard as sc
            warnings.filterwarnings('ignore', module='soundcard')
            if qual == 'mic':
                dev = sc.default_microphone()
            else:
                dev = sc.get_microphone(str(sc.default_speaker().name), include_loopback=True)
            with dev.recorder(samplerate=SR, channels=1, blocksize=SR // 10) as rec:
                self.vivo[qual] = True
                while not self.parar_ev.is_set():
                    x = rec.record(numframes=None)
                    if x is None or len(x) == 0:
                        time.sleep(0.02)
                        continue
                    x = np.asarray(x, dtype=np.float32).reshape(len(x), -1)[:, 0]
                    with self.lock:
                        self.buf[qual].append(x)
        except Exception as e:  # noqa: BLE001
            self.erro[qual] = f'{type(e).__name__}: {e}'[:200]
            log(f'captura {qual} falhou: {self.erro[qual]}')
        finally:
            self.vivo[qual] = False

    @staticmethod
    def _tirar(lista, n):
        """Tira n amostras do começo da lista de blocos (completa com zero se faltar)."""
        out, falta = [], n
        while falta and lista:
            b = lista[0]
            if len(b) <= falta:
                out.append(b)
                falta -= len(b)
                lista.pop(0)
            else:
                out.append(b[:falta])
                lista[0] = b[falta:]
                falta = 0
        if falta:
            out.append(np.zeros(falta, np.float32))
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _escrever(self):
        parte, ogg, na_parte = 0, None, 0
        primeiro_mic = False
        try:
            while True:
                parando = self.parar_ev.is_set() and not self.vivo['mic'] and not self.vivo['pc']
                time.sleep(0.25 if not parando else 0)
                with self.lock:
                    nm = sum(len(b) for b in self.buf['mic'])
                    npc = sum(len(b) for b in self.buf['pc'])
                    if nm and not primeiro_mic:
                        primeiro_mic = True              # relógio = microfone: descarta o loopback de antes dele
                        if npc > nm:
                            self._tirar(self.buf['pc'], npc - nm)
                            npc = nm
                    # mestre = microfone; se ele falhou, o som do computador
                    n = nm if (self.vivo['mic'] or nm or self.erro['mic'] is None) else npc
                    if not n:
                        if parando:
                            break
                        continue
                    m = self._tirar(self.buf['mic'], n)
                    p = self._tirar(self.buf['pc'], n)
                    excesso = sum(len(b) for b in self.buf['pc']) - SR // 2   # diferença de relógio: no máx. 0,5 s
                    if excesso > 0:
                        self._tirar(self.buf['pc'], excesso)
                self.nivel = {'mic': float(np.abs(m).max(initial=0)), 'pc': float(np.abs(p).max(initial=0))}
                est = np.stack([m, p], axis=1)
                while len(est):
                    if ogg is None:
                        parte += 1
                        ogg, na_parte = _Ogg(self.pasta / f'parte_{parte:03d}.ogg'), 0
                    k = min(len(est), PARTE_S * SR - na_parte)
                    ogg.escrever(est[:k])
                    na_parte += k
                    self.amostras += k
                    est = est[k:]
                    if na_parte >= PARTE_S * SR:
                        ogg.fechar()
                        ogg = None
                if time.time() - self.t0 > MAX_HORAS * 3600 and not self.parar_ev.is_set() and not self.auto:
                    self.auto = True
                    log(f'{self.info["id"]}: {MAX_HORAS} h gravando, parei sozinho')
                    atualizar(self.info['id'], avisos=self.info.get('avisos', []) + [f'Parada sozinha depois de {MAX_HORAS} h.'])
                    threading.Thread(target=parar_pc, daemon=True).start()
        except Exception as e:  # noqa: BLE001
            log(f'escrita falhou: {type(e).__name__}: {e}')
            atualizar(self.info['id'], erro=f'Falha ao gravar: {type(e).__name__}')
        finally:
            if ogg is not None:
                try:
                    ogg.fechar()
                except Exception:  # noqa: BLE001
                    pass
            self.fim_ev.set()

    def iniciar(self):
        self.pasta.mkdir(parents=True, exist_ok=True)
        for q in ('mic', 'pc'):
            threading.Thread(target=self._capturar, args=(q,), daemon=True).start()
        threading.Thread(target=self._escrever, daemon=True).start()

    def estado(self):
        return {**self.info, 'segundos': round(time.time() - self.t0), 'gravado_s': round(self.amostras / SR),
                'nivel_mic': round(self.nivel['mic'], 3), 'nivel_pc': round(self.nivel['pc'], 3),
                'ok_mic': self.vivo['mic'], 'ok_pc': self.vivo['pc'], 'erro_mic': self.erro['mic'], 'erro_pc': self.erro['pc']}

    def parar(self):
        self.parar_ev.set()
        self.fim_ev.wait(30)


def iniciar_pc(projeto, titulo=''):
    global _gravador
    garantir()
    with _trava:
        if _gravador is not None:
            return {'ok': False, 'erro': 'Já tem uma gravação em andamento.'}
        if not projeto_valido(projeto):
            return {'ok': False, 'erro': 'Projeto não encontrado.'}
        f = falta(computador=True)
        if f:
            return {'ok': False, 'erro': 'Faltam bibliotecas: py -m pip install --user ' + ' '.join(f)}
        info = nova('pc', projeto, titulo)
        _gravador = Gravador(info)
        _gravador.iniciar()
    time.sleep(1.5)                       # deixa as duas fontes abrirem para devolver erro na hora
    g = _gravador
    if g is not None and g.erro['mic'] and g.erro['pc']:
        parar_pc()
        return {'ok': False, 'erro': 'Não consegui abrir o microfone nem o som do computador.', 'detalhe': g.erro}
    return {'ok': True, 'gravacao': g.estado() if g else None}


def parar_pc():
    global _gravador
    with _trava:
        g, _gravador = _gravador, None
    if g is None:
        return {'ok': False, 'erro': 'Nenhuma gravação em andamento.'}
    g.parar()
    dur = round(g.amostras / SR)
    avisos = list(ler(g.info['id']).get('avisos') or [])
    if g.erro['mic']:
        avisos.append('O microfone falhou: ' + g.erro['mic'])
    if g.erro['pc']:
        avisos.append('O som do computador não foi gravado: ' + g.erro['pc'])
    atualizar(g.info['id'], estado='na fila', fim=dt.datetime.now().isoformat(timespec='seconds'), duracao_s=dur,
              avisos=avisos, apagar_audio_em=(dt.date.today() + dt.timedelta(days=DIAS_AUDIO)).isoformat())
    log(f'pc: fim {g.info["id"]} ({dur} s)')
    _fila.put(g.info['id'])
    return {'ok': True, 'id': g.info['id']}


# ------------------------------------------------------------------ gravação no celular (pedaços)
def cel_iniciar(id_, projeto, titulo='', inicio=None):
    garantir()
    if not ID_OK.match(id_ or ''):
        return {'ok': False, 'erro': 'id inválido'}
    if not projeto_valido(projeto):
        projeto = GERAL
    with _trava:
        if ler(id_):
            return {'ok': True, 'repetido': True}
        try:
            ini = dt.datetime.fromisoformat(str(inicio)[:19]).isoformat(timespec='seconds') if inicio else None
        except ValueError:
            ini = None
        nova('celular', projeto, titulo, id_=id_, inicio=ini)
    return {'ok': True}


def cel_pedaco(id_, seg, seq, corpo):
    if not ID_OK.match(id_ or '') or not (0 <= seg < 1000) or not (0 <= seq < 100000):
        return {'ok': False, 'erro': 'parâmetros inválidos'}
    info = ler(id_)
    if info is None:
        return {'ok': False, 'erro': 'gravação desconhecida', 'desconhecida': True}
    p = PASTA / id_ / f'seg_{seg:03d}_{seq:05d}.part'
    tmp = p.with_suffix('.tmp')
    tmp.write_bytes(corpo)
    os.replace(tmp, p)
    if info['estado'] != 'gravando':
        log(f'celular: pedaço {seg}/{seq} chegou depois do fim de {id_}')
    return {'ok': True}


def cel_parar(id_, contagem=None, duracao_s=None):
    if not ID_OK.match(id_ or ''):
        return {'ok': False, 'erro': 'id inválido'}
    with _trava:
        info = ler(id_)
        if info is None:
            return {'ok': False, 'erro': 'gravação desconhecida', 'desconhecida': True}
        if info['estado'] != 'gravando':
            return {'ok': True, 'repetido': True}
        avisos = list(info.get('avisos') or [])
        faltam = 0
        for seg, n in (contagem or {}).items():
            try:
                seg, n = int(seg), int(n)
            except ValueError:
                continue
            faltam += sum(1 for i in range(n) if not (PASTA / id_ / f'seg_{seg:03d}_{i:05d}.part').exists())
        if faltam:
            avisos.append(f'Faltaram {faltam} pedaço(s) de ~10 s.')
        atualizar(id_, estado='na fila', fim=dt.datetime.now().isoformat(timespec='seconds'),
                  duracao_s=int(duracao_s) if duracao_s else None, avisos=avisos,
                  apagar_audio_em=(dt.date.today() + dt.timedelta(days=DIAS_AUDIO)).isoformat())
    log(f'celular: fim {id_}')
    _fila.put(id_)
    return {'ok': True}


def _juntar_celular(id_):
    pasta = PASTA / id_
    segs = {}
    for p in pasta.glob('seg_*_*.part'):
        _, s, n = p.stem.split('_')
        segs.setdefault(int(s), []).append((int(n), p))
    saida = []
    for s in sorted(segs):
        dest = pasta / f'seg_{s:03d}.webm'
        with open(dest, 'wb') as f:
            for _, p in sorted(segs[s]):
                f.write(p.read_bytes())
        for _, p in segs[s]:
            p.unlink()
        saida.append(dest)
    return sorted(set(saida) | set(pasta.glob('seg_*.webm')))


# ------------------------------------------------------------------ processamento
def arquivos_audio(id_):
    pasta = PASTA / id_
    return sorted(pasta.glob('parte_*.ogg')) + sorted(pasta.glob('seg_*.webm'))


def carregar(arquivos):
    """Todos os pedaços -> (n, 2) float32 a 16 kHz. Pedaço com defeito: aproveita até onde der."""
    import av
    partes = []
    for arq in arquivos:
        try:
            c = av.open(str(arq))
        except Exception as e:  # noqa: BLE001
            log(f'{arq.name} não abriu: {type(e).__name__}')
            continue
        rs = av.AudioResampler(format='s16', layout='stereo', rate=SR_TEXTO)
        try:
            for fr in c.decode(audio=0):
                for o in rs.resample(fr):
                    partes.append(o.to_ndarray().reshape(-1, 2))
        except Exception as e:  # noqa: BLE001
            log(f'{arq.name}: lido até onde deu ({type(e).__name__})')
        try:
            for o in rs.resample(None):
                partes.append(o.to_ndarray().reshape(-1, 2))
        except Exception:  # noqa: BLE001
            pass
        c.close()
    if not partes:
        return np.zeros((0, 2), np.float32)
    return np.concatenate(partes).astype(np.float32) / 32768.0


def _chave_groq():
    return (os.environ.get('GROQ_API_KEY') or dados.cfg('GROQ_API_KEY') or '').strip() or None


def _ogg_mono(a):
    import av
    buf = io.BytesIO()
    c = av.open(buf, 'w', format='ogg')
    s = c.add_stream('libopus', rate=SR_TEXTO)
    s.bit_rate = 24000
    s.layout = 'mono'
    fr = av.AudioFrame.from_ndarray((np.clip(a, -1, 1) * 32767).astype(np.int16).reshape(1, -1), format='s16', layout='mono')
    fr.sample_rate = SR_TEXTO
    for p in s.encode(fr):
        c.mux(p)
    for p in s.encode(None):
        c.mux(p)
    c.close()
    return buf.getvalue()


def _groq_simples(a2, etapa):
    """Só o texto com horário, pelo Groq (pedaços de 10 min ≈ 2 MB, abaixo do limite de 25 MB por arquivo)."""
    import requests
    chave = _chave_groq()
    if not chave:
        return None
    a = np.ascontiguousarray(a2.mean(axis=1), dtype=np.float32)
    passo = 10 * 60 * SR_TEXTO
    falas = []
    for i, ini in enumerate(range(0, len(a), passo), 1):
        etapa(f'Transcrevendo ({i}/{(len(a) + passo - 1) // passo})')
        for tent in range(3):
            r = requests.post('https://api.groq.com/openai/v1/audio/transcriptions',
                              headers={'Authorization': f'Bearer {chave}'},
                              files={'file': ('audio.ogg', _ogg_mono(a[ini:ini + passo]), 'audio/ogg')},
                              data={'model': 'whisper-large-v3-turbo', 'language': 'pt', 'response_format': 'verbose_json',
                                    'temperature': '0'}, timeout=300)
            if r.status_code == 200:
                break
            if r.status_code in (429, 500, 502, 503) and tent < 2:
                time.sleep(min(float(r.headers.get('retry-after', 20)), 120))
                continue
            raise RuntimeError(f'Groq recusou: HTTP {r.status_code}')
        for s in r.json().get('segments') or []:
            falas.append({'ini': s['start'] + ini / SR_TEXTO, 'fim': s['end'] + ini / SR_TEXTO, 'texto': s['text'], 'quem': ''})
    return {'falas': falas, 'motor': 'groq'}


def mmss(x):
    x = int(x)
    return f'{x // 3600}:{x % 3600 // 60:02d}:{x % 60:02d}' if x >= 3600 else f'{x // 60:02d}:{x % 60:02d}'


def _ata(falas):
    """Resumo, decisões e ações pelo Groq (mesma chave e mesma nuvem da transcrição). Falha só vai para o log."""
    texto = '\n'.join(f'[{mmss(f["ini"])}] {f["texto"].strip()}' for f in falas)
    chave = _chave_groq()
    if not chave or len(texto) < 150:      # reunião curta demais: ata seria só repetição
        return None
    try:
        import requests
        prompt = ('Você recebe a transcrição automática (pode ter erros de palavra, sem identificação de quem falou) de uma reunião '
                  'de fábrica, em português do Brasil. Escreva a ata em Markdown, direta, sem inventar nada que não esteja no texto, '
                  'com exatamente estas seções: "### Resumo" (até 5 linhas), "### Decisões" (lista; "nenhuma identificada" se não houver), '
                  '"### Ações" (lista: o que, responsável e prazo; escreva "responsável não citado" ou "prazo não citado" quando faltar). '
                  'Se um termo parecer erro de transcrição, mantenha como está e marque com (?).')
        r = requests.post('https://api.groq.com/openai/v1/chat/completions',
                          headers={'Authorization': f'Bearer {chave}'}, timeout=120,
                          json={'model': 'openai/gpt-oss-120b', 'temperature': 0.1,
                                'messages': [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': texto[:60000]}]})
        if r.status_code != 200:
            log(f'ata não feita: HTTP {r.status_code}')
            return None
        return (r.json()['choices'][0]['message']['content'] or '').strip() or None
    except Exception as e:
        log(f'ata não feita: {type(e).__name__}: {e}')
        return None


def _escrever_md(info, res, dur, motivo=''):
    ini = dt.datetime.fromisoformat(info['inicio'])
    titulo = info.get('titulo') or 'Reunião'
    pasta = pasta_destino(info['projeto'])
    pasta.mkdir(parents=True, exist_ok=True)
    base = f'{ini:%Y-%m-%d %Hh%M} - {titulo}'
    dest, n = pasta / f'{base}.md', 2
    while dest.exists():
        dest, n = pasta / f'{base} ({n}).md', n + 1
    onde = 'no computador (esquerdo = microfone/sala, direito = som do computador)' if info['origem'] == 'pc' else 'no celular'
    apagar = info.get('apagar_audio_em')
    linhas = [f'# {titulo}', '',
              f'- **Data:** {ini:%d/%m/%Y}, {ini:%Hh%M}',
              f'- **Projeto:** {info["projeto"]}',
              f'- **Duração:** {mmss(dur)}',
              f'- **Gravada:** {onde}']
    if res is None:
        linhas += [f'- **Transcrição:** não feita ({motivo or "sem chave do Groq"}). O áudio está guardado.']
    else:
        linhas.append('- **Transcrição:** Groq (Whisper large-v3-turbo, nuvem); sem identificação de quem falou')
    for a in info.get('avisos') or []:
        linhas.append(f'- **Atenção:** {a}')
    linhas.append(f'- **Áudio:** app\\_dados\\reunioes\\{info["id"]}'
                  + (f' — apagado sozinho em {dt.date.fromisoformat(apagar):%d/%m/%Y}' if apagar else ''))
    if res is not None:
        linhas += ['', '> Transcrição automática: pode haver erros de palavra. Conferir antes de usar.',
                   '', '## Transcrição', '']
        falas = res['falas']
        ata = _ata(falas) if falas else None
        if ata:
            linhas = linhas[:-3] + ['', '## Ata (gerada por IA, conferir)', '', ata, '', '## Transcrição', '']
        if not falas:
            linhas.append('_Nenhuma fala reconhecida._')
        for f in falas:
            quem = f.get('quem') or ''
            linhas += [f'**[{mmss(f["ini"])}]** ' + (f'**{quem}:** ' if quem else '') + f['texto'].strip(), '']
    dest.write_text('\n'.join(linhas).rstrip() + '\n', encoding='utf-8')
    _copiar_nuvem(info, dest)
    return dest


def _copiar_nuvem(info, dest):
    """Cópia opcional do .md para uma pasta sincronizada (REUNIOES_COPIA no orkestra.env). Falha aqui só vai para o log."""
    raiz = (dados.cfg('REUNIOES_COPIA') or '').strip()
    if not raiz:
        return
    try:
        import shutil
        raiz = Path(raiz)
        if not raiz.is_dir():   # Drive fechado ou pasta renomeada: não cria pasta solta que não sincroniza
            log(f'cópia na nuvem não feita: pasta não encontrada ({raiz})')
            return
        pasta = raiz / (info.get('projeto') or GERAL)
        pasta.mkdir(exist_ok=True)
        alvo, n = pasta / dest.name, 2
        while alvo.exists():
            alvo, n = pasta / f'{dest.stem} ({n}){dest.suffix}', n + 1
        shutil.copy2(dest, alvo)
        log(f'cópia na nuvem: {alvo}')
    except OSError as e:
        log(f'cópia na nuvem falhou: {type(e).__name__}: {e}')


def _avisar(info, texto, titulo='Reunião pronta'):
    try:
        import celular
        celular.enviar(f'Orkestra · {titulo}', texto, 3)   # app Orkestra no celular; ntfy como reserva (se configurado)
    except Exception as e:  # noqa: BLE001
        log(f'aviso falhou: {type(e).__name__}')


def processar(id_):
    info = ler(id_)
    if info is None:
        return
    etapa = lambda t: atualizar(id_, estado='processando', etapa=t)   # noqa: E731
    try:
        f = falta()
        if f:
            raise RuntimeError('faltam bibliotecas: py -m pip install --user ' + ' '.join(f))
        etapa('Juntando o áudio')
        if info['origem'] == 'celular':
            _juntar_celular(id_)
        arqs = arquivos_audio(id_)
        a2 = carregar(arqs)
        dur = len(a2) / SR_TEXTO
        atualizar(id_, duracao_s=round(dur))
        info = ler(id_)
        res, motivo = None, ''
        if len(a2) < SR_TEXTO // 2:
            motivo = 'gravação vazia ou curta demais'
        else:
            res = _groq_simples(a2, etapa)
            if res is None:
                motivo = 'sem chave do Groq: GROQ_API_KEY no orkestra.env'
        dest = _escrever_md(info, res, dur, motivo)
        if res is None:
            estado, txt = 'só áudio', f'{info.get("titulo") or "Reunião"} ({info["projeto"]}): áudio guardado, sem transcrição ({motivo}).'
        else:
            estado, txt = 'pronta', f'{info.get("titulo") or "Reunião"} ({info["projeto"]}): transcrição pronta — {dest.name}'
        info = atualizar(id_, estado=estado, etapa='', md=str(dest), avisos=info.get('avisos') or [],
                         processado_em=dt.datetime.now().isoformat(timespec='seconds'))
        log(f'{id_}: {estado} -> {dest}')
        _avisar(info, txt, 'Reunião pronta' if res is not None else 'Reunião gravada (sem transcrição)')
    except Exception as e:  # noqa: BLE001
        log(f'{id_}: erro ao processar: {type(e).__name__}: {e}')
        atualizar(id_, estado='erro', etapa='', erro=f'{type(e).__name__}: {str(e)[:200]}')
        _avisar(ler(id_) or info, f'{info.get("titulo") or "Reunião"}: erro ao transcrever. O áudio está guardado.', 'Reunião com erro')


def reprocessar(id_):
    info = ler(id_)
    if not info or info['estado'] not in ('erro', 'só áudio') or info.get('audio_apagado'):
        return {'ok': False, 'erro': 'Não dá para reprocessar.'}
    atualizar(id_, estado='na fila', erro=None)
    _fila.put(id_)
    return {'ok': True}


def _trabalhar():
    while True:
        id_ = _fila.get()
        try:
            processar(id_)
        except Exception as e:  # noqa: BLE001
            log(f'fila: {type(e).__name__}: {e}')


# ------------------------------------------------------------------ limpeza e retomada
def limpar(hoje=None):
    """Apaga os áudios com mais de 15 dias (fica o info.json); retoma gravações largadas."""
    hoje = hoje or dt.date.today()
    apagados = []
    for info in todas():
        id_ = info['id']
        pasta = PASTA / id_
        # celular que nunca mandou "parar" (bateria acabou...): processa o que chegou depois de 6 h sem pedaço novo
        if info['origem'] == 'celular' and info['estado'] == 'gravando':
            ult = max([p.stat().st_mtime for p in pasta.glob('*')] or [0])
            if time.time() - ult > 6 * 3600:
                atualizar(id_, estado='na fila', avisos=(info.get('avisos') or []) + ['O celular não avisou o fim; processei o que chegou.'],
                          apagar_audio_em=(hoje + dt.timedelta(days=DIAS_AUDIO)).isoformat())
                _fila.put(id_)
            continue
        venc = info.get('apagar_audio_em') or (dt.date.fromisoformat(info['inicio'][:10]) + dt.timedelta(days=DIAS_AUDIO)).isoformat()
        if not info.get('audio_apagado') and info['estado'] not in ('gravando', 'na fila', 'processando') \
                and dt.date.fromisoformat(venc) <= hoje:
            for p in list(pasta.glob('*.ogg')) + list(pasta.glob('*.webm')) + list(pasta.glob('*.part')):
                p.unlink()
            atualizar(id_, audio_apagado=True, audio_apagado_em=hoje.isoformat())
            apagados.append(id_)
    if apagados:
        log(f'áudios apagados (15 dias): {", ".join(apagados)}')
    return apagados


def _retomar():
    """Servidor caiu no meio: gravação do computador ou processamento pela metade voltam para a fila."""
    for info in todas():
        if (info['origem'] == 'pc' and info['estado'] == 'gravando') or info['estado'] in ('na fila', 'processando'):
            av = list(info.get('avisos') or [])
            if info['estado'] == 'gravando':
                av.append('O servidor parou no meio da gravação; processei o que foi gravado até ali.')
            atualizar(info['id'], estado='na fila', avisos=av,
                      apagar_audio_em=info.get('apagar_audio_em') or (dt.date.today() + dt.timedelta(days=DIAS_AUDIO)).isoformat())
            _fila.put(info['id'])


def _vigiar_limpeza():
    while True:
        try:
            limpar()
        except Exception as e:  # noqa: BLE001
            log(f'limpeza: {type(e).__name__}: {e}')
        time.sleep(3600)


def garantir():
    """Sobe a fila e a limpeza uma vez (chamado no início do servidor e em cada uso)."""
    global _iniciado
    with _trava:
        if _iniciado:
            return
        _iniciado = True
        PASTA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_trabalhar, daemon=True).start()
    _retomar()
    threading.Thread(target=_vigiar_limpeza, daemon=True).start()


# ------------------------------------------------------------------ para o painel e o celular
def resumo(n=6):
    g = _gravador
    rec = []
    for i in todas():
        if g is not None and i['id'] == g.info['id']:
            continue
        rec.append({k: i.get(k) for k in ('id', 'origem', 'projeto', 'titulo', 'inicio', 'duracao_s', 'estado', 'etapa', 'md', 'erro', 'avisos', 'audio_apagado')})
        if len(rec) >= n:
            break
    return {'gravando': g.estado() if g else None, 'recentes': rec, 'falta': falta(computador=True), 'groq': bool(_chave_groq())}


def abrir_md(id_):
    info = ler(id_)
    if not info or not info.get('md') or not Path(info['md']).exists():
        return False
    os.startfile(info['md'])   # noqa: S606  (Windows: abre no programa padrão do .md)
    return True
