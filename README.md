<p align="center">
  <img src="docs/banner.svg" alt="Orkestra — o maestro das suas sessões do Claude Code" width="100%">
</p>

<p align="center">
  <b>Rode vários Claude Code ao mesmo tempo, numa tela só, sem perder nenhum.</b><br>
  Painel local para Windows · sessões lado a lado · avisos quando o Claude espera você · retomada de qualquer conversa · celular opcional
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB">
  <img alt="Claude Code" src="https://img.shields.io/badge/Claude%20Code-CLI-D97757">
  <img alt="Licença MIT" src="https://img.shields.io/badge/licen%C3%A7a-MIT-green">
</p>

---

## O problema

Quem usa o Claude Code de verdade acaba com cinco, seis janelas do terminal abertas: um projeto gerando planilha, outro
escrevendo código, outro esperando você responder uma pergunta. E aí:

- você não sabe **qual sessão está esperando você** e qual ainda está trabalhando;
- uma janela fechada por engano leva junto o fio da conversa;
- cada projeto novo começa do zero, sem o resumo do que já foi decidido;
- os limites da conta (5 horas e semana) só aparecem quando já acabaram.

## O que o Orkestra faz

O Orkestra é um **painel local** que roda no seu computador (só em `127.0.0.1`) e rege todas as sessões do Claude Code
como uma orquestra:

| | |
|---|---|
| 🎼 **Sessões lado a lado** | Cada sessão é um terminal de verdade (o mesmo `claude` de sempre) dentro do painel, em grade: 2, 3, 4… janelas. Ampliar, renomear e encerrar com um clique. |
| 🟢 **Quem espera você** | Cor por estado: **verde** trabalhando, **amarelo** esperando você. Aviso sonoro quando uma sessão termina e quer resposta. |
| 📁 **Projetos com memória** | Cada subpasta da sua pasta de trabalho vira um projeto, com resumo, últimas decisões, arquivos recentes e o texto de retomada. |
| ⏪ **Retomar qualquer conversa** | Lista as conversas anteriores de cada projeto (últimos 120 dias) e reabre com `claude -r` num clique. |
| 💤 **Hibernação** | Sessão parada há 45 min hiberna sozinha, sem gastar memória, e volta de onde parou quando você clica. Se o computador reiniciar, o painel reabre o que estava aberto. |
| 📊 **Limites da conta** | Barras de uso das 5 horas e da semana no topo, lidas pela linha de status do próprio Claude Code. |
| 🔌 **Conectores** | Liga e desliga os servidores MCP de cada sessão por um menu, sem editar JSON. |
| 🖼️ **Prints direto na sessão** | Tirou um print (Win+Shift+S)? O painel guarda e copia o caminho para você colar na conversa. |
| ⏰ **Lembretes e tarefas** | Linhas com `LEMBRAR` na memória do Claude viram lembretes; as tarefas agendadas do Windows aparecem com ✓ ou ✕. |
| 🧠 **Opus ou Sonnet** | Escolha o modelo padrão de cada sessão. |
| 📱 **Celular (opcional)** | Acompanhe e responda as sessões pelo celular, como um app instalado (PWA), com entrada pela digital e notificação quando o Claude espera você. |
| 🎙️ **Gravar reunião no computador (opcional)** | Botão no painel, com cronômetro e indicador vermelho. Grava só o áudio — microfone (sala) + som do computador (quem fala pela chamada) — e, ao parar, transcreve com horário para a pasta `Reuniões` do projeto escolhido. |
| 🎙️ **Gravar reunião pelo celular (opcional)** | O mesmo pelo app do celular: o áudio vai ao computador em pedaços de 10 s; sem internet, fica guardado no celular e é enviado depois. |
| 🗂️ **Resumo no celular (opcional)** | Projetos por grupo, lembretes e tarefas agendadas no app do celular, só leitura. |

Tudo isso **sem nuvem obrigatória, sem conta nova e sem banco de dados**: o Orkestra lê o que o Claude Code já grava
na sua máquina (`~/.claude`) e as pastas dos seus projetos.

---

## Do que você precisa

### Para o painel no computador (o essencial)

| Ferramenta | Para quê | Custo |
|---|---|---|
| **Windows 10 ou 11** | O painel usa o terminal do Windows (ConPTY) e as tarefas agendadas | — |
| **Python 3.11 ou mais novo** | Roda o servidor local | Grátis |
| **[Claude Code](https://docs.anthropic.com/claude-code) (CLI)** | As sessões em si: o Orkestra abre o mesmo `claude` que você já usa | Plano Claude Pro ou Max (ou chave de API) |
| **Google Chrome** (ou Edge) | A tela do painel, aberta como app | Grátis |

É só isso. **Não precisa de Groq, Supabase, n8n, Docker, banco de dados nem servidor na nuvem** para o painel funcionar.

### Para gravar reuniões (opcional)

| Ferramenta | Para quê | Custo |
|---|---|---|
| **Bibliotecas de áudio** (`numpy`, `av`, `requests`; `soundcard` para gravar no computador) | Gravar, juntar e converter o áudio (já estão no `requirements.txt`) | Grátis |
| **[Groq](https://console.groq.com)** (opcional, conta gratuita) | Transcrever o áudio (Whisper large-v3-turbo). Coloque a chave em `GROQ_API_KEY` no `orkestra.env`. Sem chave, o Orkestra grava e guarda só o áudio | Grátis no plano gratuito |

O áudio fica em `app/_dados/reunioes/` por 15 dias e é apagado sozinho. A transcrição vai para
`<WORKSPACE>\<Projeto>\Reuniões\AAAA-MM-DD HHhMM - <título>.md` ("Geral" → `<WORKSPACE>\Reuniões`). É só o texto
com horário, sem identificar quem falou. **Avise os participantes antes de gravar** e só use a transcrição pela nuvem
se isso for permitido para você.

### Para usar no celular (opcional)

| Ferramenta | Para quê | Custo |
|---|---|---|
| **Uma VM Linux pequena com IP público** | Ponto de encontro entre o celular e o seu computador. Ex.: Google Cloud `e2-micro`, Oracle Cloud Free, AWS Lightsail, qualquer VPS de US$ 4–5 | Grátis a ~US$ 5/mês |
| **[Caddy](https://caddyserver.com)** na VM | HTTPS automático (Let's Encrypt) na frente do túnel | Grátis |
| **Um nome de domínio** | O endereço do app. Pode ser um domínio seu ou um gratuito do tipo `<ip>.sslip.io` | Grátis a ~US$ 10/ano |
| **OpenSSH** (já vem no Windows) | Túnel de **saída** do computador até a VM: nada fica exposto na sua rede | Grátis |
| **Celular com digital** (Android + Chrome) | Entrar no app com a biometria (WebAuthn) e receber os avisos | — |
| [ntfy](https://ntfy.sh) | *Opcional*: canal reserva de aviso, se você já usa | Grátis |

Os avisos no celular saem pelo **próprio app** (Web Push): as chaves são geradas sozinhas na primeira vez. Não precisa de
Firebase, de conta em serviço de notificação nem de WhatsApp.

---

## Instalação (5 minutos)

```powershell
# 1. Baixe o código
git clone https://github.com/luis-c-mariano/orkestra.git
cd orkestra

# 2. Instale as dependências
py -m pip install -r requirements.txt

# 3. Crie a sua configuração (todas as chaves são opcionais)
copy orkestra.env.example orkestra.env
notepad orkestra.env
```

No `orkestra.env`, o principal é dizer **onde ficam os seus projetos**:

```ini
WORKSPACE=C:\Users\voce\Documents\Projetos
```

Cada subpasta dessa pasta vira um projeto no painel. Depois:

```powershell
# 4. Abra o painel (sobe o servidor sem janela e abre a tela)
.\"Abrir Orkestra.vbs"
```

Dica: crie um atalho do `Abrir Orkestra.vbs` na área de trabalho ou na pasta `shell:startup` para o painel subir com o Windows.

### Barras de limite da conta (recomendado)

Para as barras de uso das 5 horas e da semana, aponte a linha de status do Claude Code para o Orkestra, em
`%USERPROFILE%\.claude\settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "py \"C:/caminho/para/orkestra/app/linha_status.py\""
  }
}
```

Ela não imprime nada no rodapé das sessões; só grava os limites para o painel. Para mostrar também no rodapé, troque
`MOSTRAR = False` por `True` no início do arquivo.

### Religar sem perder as sessões

```powershell
pyw app\religar.py
```

O servidor fecha, sobe de novo e reabre as sessões que estavam abertas, com `claude -r`. Pode pedir isso ao próprio
Claude de dentro de uma sessão do painel.

---

## Convenções que deixam o painel mais esperto

O Orkestra não exige nada disso, mas aproveita quando existe:

| Se você tiver… | O painel mostra |
|---|---|
| `README.md`, `LEIA-ME.md` ou `CLAUDE.md` na pasta do projeto | O primeiro parágrafo como resumo do projeto |
| Um arquivo `RETOMADA*.md` na pasta do projeto | O texto de retomada na página do projeto, para continuar de onde parou |
| Uma skill do Claude Code (`~/.claude/skills/*/SKILL.md`) com a linha ``Pasta: `C:\...\NomeDoProjeto` `` | O resumo e as decisões registradas na skill; o atalho `/skill` do projeto |
| Uma linha com a palavra `LEMBRAR` no `MEMORY.md` da memória do Claude | Um lembrete na coluna da direita |
| Pastas listadas em `PASTAS_PESSOAIS` | Projetos escondidos por padrão (caixa **Pessoais** no topo mostra) |

Os projetos podem ser arrastados entre grupos (Em execução, Aguardando terceiros, Rodando sozinho, Sob demanda, Standby,
Concluído), e o painel lembra a escolha.

---

## Celular

O passo a passo completo (VM, Caddy, túnel e cadastro da digital) está em **[docs/celular.md](docs/celular.md)**.

Em resumo:

```
celular ──HTTPS──▶ Caddy na VM ──▶ túnel SSH de saída ──▶ Orkestra no seu computador (127.0.0.1:8767)
```

- O computador **liga para fora**: nenhuma porta aberta no roteador, nada exposto na rede da empresa.
- A VM só repassa: não guarda conversa, código nem chave.
- Entrada pela **digital** (WebAuthn/passkey), sessão de 12 horas, e o QR de cadastro vale por 5 minutos e uma vez só.

---

## Segurança

- O servidor escuta **só em `127.0.0.1`**. A cada vez que sobe, ele gera uma chave nova, e toda chamada confere a
  chave, o `Host` e a `Origin`.
- As sessões são o `claude` oficial, com as **suas permissões** do Claude Code: o Orkestra não aprova nada por você.
- Dados do painel (sessões abertas, nomes, chaves do celular) ficam em `app/_dados/`, que está no `.gitignore`.
- O `orkestra.env` também está no `.gitignore`: **nunca publique o seu**.

---

## Estrutura

```
orkestra/
├── Abrir Orkestra.vbs      # abre o painel (sobe o servidor sem janela)
├── orkestra.env.example    # modelo de configuração
├── requirements.txt
├── app/
│   ├── servidor.py         # servidor local (aiohttp) e terminais (pywinpty)
│   ├── dados.py            # leitura de projetos, skills, sessões, tarefas e lembretes
│   ├── conectores.py       # menu de servidores MCP
│   ├── linha_status.py     # grava os limites da conta (statusLine do Claude Code)
│   ├── religar.py          # religa sem perder sessões
│   ├── celular.py          # avisos no celular (Web Push e ntfy opcional)
│   ├── celular_web.py      # app do celular: digital, túnel e PWA
│   ├── reuniao.py          # gravação de reunião (computador e celular) e transcrição pelo Groq
│   └── static/             # telas (xterm.js incluso em static/vendor)
└── docs/
    ├── celular.md
    └── Caddyfile.example
```

## Perguntas frequentes

**Funciona no Mac ou no Linux?** Ainda não: os terminais usam o ConPTY do Windows e a lista de tarefas usa o Agendador
do Windows. Contribuições são bem-vindas.

**Gasta mais do meu plano?** Não. Cada sessão é um `claude` comum; o painel só mostra e organiza.

**Preciso de chave de API?** Não, se você já usa o Claude Code com plano Pro ou Max.

**Posso fechar o navegador?** Pode. As sessões continuam rodando no servidor local; ao abrir de novo, está tudo lá.

**A gravação de reunião precisa do navegador aberto?** No computador, não: quem grava é o servidor local. Se ele cair
no meio, o que já foi gravado é transcrito quando ele voltar. No celular, mantenha o app aberto e a tela ligada.

---

## Créditos

- Criado por **Luis Mariano**.
- Terminais na tela com [xterm.js](https://xtermjs.org) (MIT), incluso em `app/static/vendor`.
- Feito com o próprio Claude Code, para reger o Claude Code.

## Licença

[MIT](LICENSE): use, modifique e distribua à vontade.
