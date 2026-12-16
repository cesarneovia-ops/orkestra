# Orkestra no celular

Acompanhe as sessões, leia o que o Claude respondeu, responda e receba um aviso quando uma sessão espera você, tudo
pelo celular, como um app instalado.

```
celular ──HTTPS──▶ Caddy na VM (:443) ──▶ 127.0.0.1:8767 na VM ══ túnel SSH ══▶ 127.0.0.1:8767 no seu computador
```

O seu computador **abre a conexão para fora** (túnel SSH reverso). Não precisa abrir porta no roteador nem expor nada
na rede. A VM só repassa o tráfego: não guarda conversa, código nem chave.

## O que você vai precisar

- Uma VM Linux pequena com IP público (Debian/Ubuntu). Uma `e2-micro` do Google Cloud ou qualquer VPS de US$ 4–5 basta.
- Um nome de domínio apontando para o IP da VM. Sem domínio, use o gratuito `<ip-da-vm>.sslip.io`
  (ex.: `203-0-113-10.sslip.io`).
- No computador: o Orkestra já rodando e o OpenSSH (vem com o Windows 10/11).
- Celular Android com Chrome e digital cadastrada.

## 1. Na VM: usuário só para o túnel

```bash
sudo adduser --disabled-password --gecos "" tunel
sudo mkdir -p /home/tunel/.ssh && sudo chmod 700 /home/tunel/.ssh
```

No computador, crie uma chave **só para o túnel**:

```powershell
ssh-keygen -t ed25519 -f $env:USERPROFILE\.ssh\orkestra_tunel -N '""' -C orkestra-tunel
Get-Content $env:USERPROFILE\.ssh\orkestra_tunel.pub
```

Na VM, cole a chave pública em `/home/tunel/.ssh/authorized_keys`, **com restrições** (só pode abrir o túnel, nada mais):

```
restrict,port-forwarding,permitlisten="127.0.0.1:8767",command="/bin/false" ssh-ed25519 AAAA... orkestra-tunel
```

```bash
sudo chmod 600 /home/tunel/.ssh/authorized_keys && sudo chown -R tunel:tunel /home/tunel/.ssh
```

> Não precisa de `GatewayPorts`: o túnel escuta só em `127.0.0.1` da VM, e quem fala com o mundo é o Caddy.

Recomendado: no `sshd` da VM, um `ClientAliveInterval 20` e `ClientAliveCountMax 3` para derrubar logo um túnel morto
(queda de energia, troca de Wi-Fi) e liberar a porta para a reconexão.

## 2. Na VM: Caddy com HTTPS

```bash
sudo apt install -y caddy
sudo cp Caddyfile.example /etc/caddy/Caddyfile   # ajuste o domínio
sudo systemctl reload caddy
```

Modelo: [Caddyfile.example](Caddyfile.example). Libere as portas **80 e 443** no firewall da VM.

## 3. No computador: aceitar a VM uma vez

O túnel confere a identidade da VM (`StrictHostKeyChecking=yes`). Faça uma conexão manual uma vez para gravar a VM em
`known_hosts`:

```powershell
ssh -i $env:USERPROFILE\.ssh\orkestra_tunel tunel@203.0.113.10
```

Confira a impressão digital, responda `yes`. A conexão fecha em seguida (o usuário não tem shell), e é isso mesmo.

## 4. No `orkestra.env`

```ini
PAINEL_URL=https://orkestra.seudominio.com
VM_SSH=tunel@203.0.113.10
# TUNEL_CHAVE=%USERPROFILE%\.ssh\orkestra_tunel   (padrão)
```

Religue o painel (`pyw app\religar.py`). Na coluna da direita aparece **Celular · ● Conectado**.

## 5. Cadastrar o celular

1. No painel, clique em **Cadastrar celular**: aparece um QR (vale 5 minutos e uma vez só).
2. Leia o QR com a câmera do celular e confirme com a digital.
3. No Chrome do celular: menu ⋮ → **Instalar app** (ou "Adicionar à tela inicial").
4. Abra o app e toque em **Notificações** para ligar os avisos.

Pronto: quando uma sessão parar e esperar você, o celular avisa. Toque no aviso para abrir direto na sessão.

## Menu do app

- **Sessões**: as sessões do painel, para acompanhar e responder.
- **Reunião** (opcional): escolha o projeto e toque em **Iniciar reunião**. O app grava o microfone do celular (Opus) e
  manda o áudio ao computador em pedaços de 10 s. Sem internet, os pedaços ficam guardados no celular e são enviados
  quando a rede volta. Se o app fechar no meio, ao abrir de novo aparece **Continuar gravando** ou **Parar e enviar**.
  Mantenha a tela ligada (o app pede para ela não apagar). A transcrição segue as mesmas regras do computador
  (veja "Para gravar reuniões" no README).
- **Resumo**: projetos por grupo, lembretes e tarefas agendadas, só leitura.

## Segurança

- Entrada só pela **digital** (WebAuthn/passkey), presa ao seu domínio; sessão de 12 horas.
- Toda ação que altera algo exige a `Origin` certa e um cabeçalho próprio do app.
- As chaves do aviso (VAPID) são geradas no seu computador, em `app/_dados/`, e nunca saem dele (só a pública vai ao celular).
- Para tirar um celular: botão **Remover** ao lado dele no painel.

## ntfy (opcional)

Se você já usa o [ntfy](https://ntfy.sh), preencha `NTFY_URL` e `NTFY_TOPICO` (e `NTFY_TOKEN`, se o tópico for
protegido). Ele vira a reserva: recebe o aviso só quando o app do celular não aceitou (ex.: app ainda não instalado).
