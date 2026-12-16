# Orkestra — linha de status do Claude Code (configurada em ~\.claude\settings.json, vale para todas as sessões).
# Recebe do Claude Code, a cada atualização, os dados da sessão; quando vêm os limites da conta (5 h e semana),
# grava em _dados\limites.json para as barras do topo do painel. Nunca pode falhar nem demorar.
# Por padrão não imprime nada no rodapé das sessões (os limites já aparecem no topo do painel).
# Para mostrar também no rodapé: MOSTRAR = True.
MOSTRAR = False
import json, os, sys, time

try:
    sys.stdout.reconfigure(encoding='utf-8')
    d = json.loads(sys.stdin.read() or '{}')
    rl = d.get('rate_limits') or {}
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_dados')
    if rl:
        os.makedirs(pasta, exist_ok=True)
        tmp = os.path.join(pasta, f'limites.{os.getpid()}.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'cinco_horas': rl.get('five_hour'), 'semana': rl.get('seven_day'), 'gravado': time.time()}, f)
        os.replace(tmp, os.path.join(pasta, 'limites.json'))
    else:  # sessão ainda sem resposta: mostra o último valor conhecido
        try:
            with open(os.path.join(pasta, 'limites.json'), encoding='utf-8') as f:
                g = json.load(f)
            rl = {'five_hour': g.get('cinco_horas'), 'seven_day': g.get('semana')}
        except (OSError, ValueError):
            rl = {}

    def parte(rot, x):
        if not x:
            return ''
        p = round(x.get('used_percentage') or 0)
        cor = '31' if p >= 85 else '33' if p >= 60 else '32'
        volta = time.strftime('%H:%M' if rot == '5h' else '%d/%m %Hh', time.localtime(x.get('resets_at') or 0))
        return f'\x1b[{cor}m{rot} {p}%\x1b[0m\x1b[90m (volta {volta})\x1b[0m'

    partes = [x for x in (parte('5h', rl.get('five_hour')), parte('Semana', rl.get('seven_day'))) if x]
    print(' · '.join(partes) if MOSTRAR else '')
except Exception:  # noqa: BLE001
    print('')
