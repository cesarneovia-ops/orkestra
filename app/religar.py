# Orkestra — religa o servidor do painel sem perder as sessões.
# Uso: pythonw religar.py   (ou pedir ao Claude "religar o painel"). Roda solto: pode ser chamado de dentro de uma
# sessão do próprio painel (ela fecha junto e volta sozinha).
# 1) espera 3 s; 2) fecha o servidor que escuta na 8765 (as sessões do painel fecham junto);
# 3) sobe o servidor de novo com ambiente LIMPO (sem NO_COLOR/CLAUDE_CODE_* herdados de uma sessão do Claude);
# 4) o servidor novo reabre as sessões de _dados/abertas.json com `claude -r` e a página recarrega sozinha.
import os, subprocess, sys, time
from pathlib import Path

APP = Path(__file__).resolve().parent
SEM_JANELA = 0x08000000
SOLTO = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _porta():
    try:
        return int((APP / '_dados' / 'porta.txt').read_text().strip())
    except (OSError, ValueError):
        return 8765


PORTA = _porta()


def log(msg):
    with open(APP / '_dados' / 'servidor.log', 'a', encoding='utf-8') as f:
        f.write(time.strftime('%d/%m %H:%M:%S ') + msg + '\n')


def pid_servidor(porta=None):
    porta = porta or PORTA
    out = subprocess.run(['netstat', '-ano', '-p', 'TCP'], capture_output=True, text=True, creationflags=SEM_JANELA).stdout
    for l in out.splitlines():
        p = l.split()
        if len(p) >= 5 and p[1] == f'127.0.0.1:{porta}' and p[3].upper() in ('LISTENING', 'ESCUTANDO'):
            return int(p[4])
    return None


def main():
    time.sleep(3)
    pid = pid_servidor()
    if pid:
        log(f'religar: fechando o servidor (pid {pid})')
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, creationflags=SEM_JANELA)
        for _ in range(40):
            if not pid_servidor():
                break
            time.sleep(0.25)
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ('NO_COLOR', 'FORCE_COLOR', 'TERM', 'COLORTERM') and not k.upper().startswith('CLAUDE_CODE')}
    pyw = Path(sys.executable).with_name('pythonw.exe')
    exe = str(pyw) if pyw.exists() else 'pythonw.exe'
    subprocess.Popen([exe, str(APP / 'servidor.py')], cwd=str(APP), env=env, creationflags=SOLTO | SEM_JANELA, close_fds=True)
    log('religar: servidor novo iniciado')


if __name__ == '__main__':
    main()
