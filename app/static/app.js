// Orkestra — tela do painel. Fala só com o servidor local (127.0.0.1), sempre com a chave da sessão.
const $ = s => document.querySelector(s);
const H = {'X-Chave': window.CHAVE};
const api = (url, corpo) => fetch(url, corpo === undefined ? {headers: H}
  : {method: 'POST', headers: {...H, 'Content-Type': 'application/json'}, body: JSON.stringify(corpo)}).then(r => r.json());
const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const hora = s => s ? new Date(s * 1000).toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'}) : '';
const quando = s => {
  if (!s) return '';
  const d = new Date(s * 1000), hoje = new Date();
  const dia = d.toLocaleDateString('pt-BR', {day: '2-digit', month: '2-digit'});
  return d.toDateString() === hoje.toDateString() ? dia + ', ' + hora(s) : dia;
};
// destaque em laranja (como o amarelo do terminal): títulos, **negrito** e `código`
const md = t => esc(t).split('\n').map(l => /^#{1,4}\s/.test(l) ? `<span class="tt1">${l.replace(/^#+\s*/, '')}</span>` : l).join('\n')
  .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
const cap = t => { t = String(t || '').trim(); return t.charAt(0).toUpperCase() + t.slice(1); };
const verPessoais = () => $('#pessoais').checked;
const projPessoal = nome => D.projetos.some(p => p.nome === nome && p.pessoal);
const visivel = s => verPessoais() || !(s.pessoal || projPessoal(s.projeto));
for (const k of ['som', 'pessoais']) {   // lembra as escolhas
  const v = localStorage.getItem('mc_' + k); if (v !== null) $('#' + k).checked = v === '1';
  $('#' + k).onchange = () => { localStorage.setItem('mc_' + k, $('#' + k).checked ? '1' : '0'); atualizar(); };
}
const ESTADO = {idle: 'Espera você', busy: 'Trabalhando', shell: 'Rodando comando'};

let D = {projetos: [], sessoes: [], terminais: []};
let aba = 'painel', projSel = null, focado = null;
const anterior = {};          // estado anterior de cada sessão (para o aviso sonoro)
// Tamanho da letra dos terminais (A− / A+ no topo, lembrado). 12 = parecido com o Lucida Console 16 do PowerShell.
let TAM_FONTE = +(localStorage.getItem('mc_fonte') || 12);
function mudarFonte(d) {
  TAM_FONTE = Math.min(20, Math.max(9, TAM_FONTE + d)); localStorage.setItem('mc_fonte', TAM_FONTE);
  for (const x of Object.values(XT)) { x.term.options.fontSize = TAM_FONTE; x.ajustar(); }
}
document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('fonte-menos').onclick = () => mudarFonte(-1);
  document.getElementById('fonte-mais').onclick = () => mudarFonte(1);
});
const XT = {};                // terminais xterm abertos na tela: id -> {term, fit, ws, el}

// ------------------------------------------------------------------ som e aviso
let audio;
function bip() {
  if (!$('#som').checked) return;
  audio = audio || new AudioContext();
  [0, 0.18].forEach((t, i) => {
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = i ? 880 : 660; o.connect(g); g.connect(audio.destination);
    g.gain.setValueAtTime(0.0001, audio.currentTime + t);
    g.gain.exponentialRampToValueAtTime(0.25, audio.currentTime + t + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + t + 0.16);
    o.start(audio.currentTime + t); o.stop(audio.currentTime + t + 0.17);
  });
}
function avisar(s) {
  bip();
  const nome = s.nome || s.projeto || s.nome_auto;
  if ('Notification' in window && Notification.permission === 'granted' && document.hidden)
    new Notification('Orkestra · ' + nome, {body: (s.claude || 'Parou e espera você').slice(0, 180), tag: s.id});
}
document.addEventListener('click', () => {
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission();
}, {once: true});

// ------------------------------------------------------------------ atualização periódica
async function atualizar() {
  let r;
  try { r = await fetch('/api/painel', {headers: H}); } catch (e) { $('#resumo-topo').textContent = 'Servidor fora do ar'; return; }
  if (r.status === 403) { location.reload(); return; }   // servidor reiniciado: chave nova
  D = await r.json();
  let esperando = 0;
  for (const s of D.sessoes.filter(visivel)) {
    if (s.estado === 'idle') esperando++;
    if (anterior[s.id] && anterior[s.id] !== 'idle' && s.estado === 'idle') avisar(s);
    anterior[s.id] = s.estado;
  }
  document.title = (esperando ? `(${esperando}) ` : '') + 'Orkestra';
  await promoverChamados();
  desenharLimites();
  $('#resumo-topo').innerHTML = `${D.sessoes.filter(visivel).length} sessões · <span class="lar">${esperando} esperam você</span> · ${hora(D.agora)}`;
  desenharProjetos(); desenharPrint(); desenharLembretes(); desenharNotif(); desenharReuniao();
  if (aba === 'painel') desenharGrade();
}

function sessoesDo(projeto) { return D.sessoes.filter(s => s.projeto === projeto); }

// Grupos dos projetos. Fechado/aberto fica lembrado; "Concluído" começa fechado.
const grupoFechado = g => (localStorage.getItem('mc_g_' + g) ?? (g === 'Concluído' ? '1' : '0')) === '1';
// Projetos em CARDS que você arrasta para outro grupo ou outra posição. A ordem fica no navegador
// (mc_ordem_proj); o grupo vai para o servidor (/api/status → _dados/status_projetos.json).
const ordemProj = () => JSON.parse(localStorage.getItem('mc_ordem_proj') || '[]');
const ordenar = ps => { const o = ordemProj(), pos = n => { const i = o.indexOf(n); return i < 0 ? 1e6 : i; };
  return ps.map((p, i) => [p, i]).sort((a, b) => pos(a[0].nome) - pos(b[0].nome) || a[1] - b[1]).map(x => x[0]); };
let arrastando = null;   // nome do projeto sendo arrastado (a lista não se redesenha no meio do arraste)
function desenharProjetos() {
  if (arrastando) return;
  const lista = D.projetos.filter(p => verPessoais() || !p.pessoal);
  $('#n-proj').textContent = lista.length;
  const item = p => {
    const ss = sessoesDo(p.nome);
    // cor do NOME = estado. Verde = trabalhando · Amarelo = aguardando você · Branco = sem sessão
    const est = ss.some(s => s.estado === 'idle') ? 'idle' : ss.some(s => s.estado === 'busy' || s.estado === 'shell') ? 'busy' : '';
    return `<div class="proj ${est} ${projSel === p.nome && aba === 'projeto' ? 'sel' : ''}" data-p="${esc(p.nome)}" draggable="true" title="Clique abre · arraste para mudar de grupo ou de posição">
      <span class="ponto ${est}"></span><span class="pn">${esc(p.nome)}</span>${ss.length > 1 ? ` <span class="fra">×${ss.length}</span>` : ''}
      <div class="d">${esc(p.ultima ? 'Alterado em ' + quando(p.ultima) : '')}</div></div>`;
  };
  if (!D.grupos) { $('#lista-proj').innerHTML = lista.map(item).join(''); return; }   // servidor antigo, ainda sem grupos
  $('#lista-proj').innerHTML = D.grupos.map(g => {
    const ps = ordenar(lista.filter(p => p.status === g));
    const fech = grupoFechado(g);
    const ativos = ps.filter(p => sessoesDo(p.nome).length).length;
    return `<div class="gz ${ps.length ? '' : 'vazio'}" data-g="${esc(g)}"><div class="grp" data-g="${esc(g)}">${fech ? '▸' : '▾'} ${esc(g)} <span class="fra">${ps.length}</span>${fech && ativos ? ` <span class="ver">● ${ativos}</span>` : ''}</div>`
      + (fech ? '' : ps.length ? ps.map(item).join('') : '<div class="gsolte">Arraste um projeto para cá</div>') + '</div>';
  }).join('');
}

// Projeto CHAMADO (sessão nova dele, no painel ou no PowerShell) entra sozinho em "Em execução" e vai para o topo.
// Cada sessão promove uma vez só: se você arrastar o projeto para outro grupo com a sessão aberta, ele fica lá.
async function promoverChamados() {
  if (!D.grupos) return;
  const vistas = new Set(JSON.parse(localStorage.getItem('mc_promovidas') || '[]'));
  const mudar = new Set();
  for (const s of D.sessoes) {
    if (!s.projeto || !s.id || vistas.has(s.id)) continue;
    vistas.add(s.id);
    const p = D.projetos.find(x => x.nome === s.projeto);
    if (p && p.status !== 'Em execução') mudar.add(p);
  }
  localStorage.setItem('mc_promovidas', JSON.stringify([...vistas].slice(-300)));
  for (const p of mudar) {
    p.status = 'Em execução';
    localStorage.setItem('mc_ordem_proj', JSON.stringify([p.nome, ...ordemProj().filter(n => n !== p.nome)]));
    try { await api('/api/status', {nome: p.nome, status: 'Em execução'}); } catch (e) { console.warn('status', p.nome, e); }
  }
}

// Arrastar e soltar: sobre um card = antes/depois dele (metade de cima/de baixo); sobre o título ou área do grupo = fim do grupo
function alvoSoltar(e) {
  const card = e.target.closest('.proj'), gz = e.target.closest('.gz');
  if (!gz) return null;
  if (card && card.dataset.p === arrastando) return {g: gz.dataset.g, proprio: true};   // soltou em cima dele mesmo: nada muda
  if (card) {
    const r = card.getBoundingClientRect();
    return {g: gz.dataset.g, card, depois: e.clientY > r.top + r.height / 2};
  }
  return {g: gz.dataset.g, inicio: !!e.target.closest('.grp')};
}
function limparMarcas() { document.querySelectorAll('#lista-proj .antes,#lista-proj .depois,#lista-proj .alvo').forEach(x => x.classList.remove('antes', 'depois', 'alvo')); }
$('#lista-proj').addEventListener('dragstart', e => {
  const c = e.target.closest('.proj'); if (!c) return;
  arrastando = c.dataset.p; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', arrastando);
  setTimeout(() => { c.classList.add('arr'); $('#lista-proj').classList.add('arrastando'); }, 0);
});
$('#lista-proj').addEventListener('dragover', e => {
  if (!arrastando) return;
  const a = alvoSoltar(e); if (!a) return;
  e.preventDefault(); e.dataTransfer.dropEffect = 'move';
  limparMarcas();
  if (a.proprio) return;
  if (a.card) a.card.classList.add(a.depois ? 'depois' : 'antes'); else document.querySelector(`.gz[data-g="${CSS.escape(a.g)}"]`)?.classList.add('alvo');
});
$('#lista-proj').addEventListener('drop', async e => {
  if (!arrastando) return;
  const a = alvoSoltar(e); if (!a) return;
  e.preventDefault();
  if (a.proprio) { arrastando = null; limparMarcas(); $('#lista-proj').classList.remove('arrastando'); desenharProjetos(); return; }
  const nome = arrastando, p = D.projetos.find(x => x.nome === nome);
  // nova ordem = todos os projetos na ordem da tela, com o arrastado reposto no lugar escolhido
  const todos = D.grupos.flatMap(g => ordenar(D.projetos.filter(x => x.status === g))).map(x => x.nome).filter(n => n !== nome);
  let i;
  if (a.card) i = todos.indexOf(a.card.dataset.p) + (a.depois ? 1 : 0);
  else {
    const doGrupo = todos.filter(n => (D.projetos.find(x => x.nome === n) || {}).status === a.g);
    i = !doGrupo.length ? todos.length : a.inicio ? todos.indexOf(doGrupo[0]) : todos.indexOf(doGrupo.at(-1)) + 1;
  }
  todos.splice(i, 0, nome);
  localStorage.setItem('mc_ordem_proj', JSON.stringify(todos));
  const mudouGrupo = p && p.status !== a.g;
  if (p) p.status = a.g;
  if (a.inicio && grupoFechado(a.g)) localStorage.setItem('mc_g_' + a.g, '0');   // soltou no título fechado: abre para mostrar
  arrastando = null; $('#lista-proj').classList.remove('arrastando'); desenharProjetos();
  if (mudouGrupo) { await api('/api/status', {nome, status: a.g}); atualizar(); }
});
$('#lista-proj').addEventListener('dragend', () => {
  if (!arrastando) return;   // já tratado no drop
  arrastando = null; limparMarcas(); $('#lista-proj').classList.remove('arrastando'); desenharProjetos();
});
// Celular (opcional): túnel até a VM, celulares cadastrados (digital) e QR de cadastro
async function desenharCelular() {
  let c; try { c = await api('/api/celular'); } catch (e) { return; }
  if (!c || !c.tunel) return;
  $('#cel-box').hidden = false;
  const T = {conectado: '<span class="ver">● Conectado</span>', conectando: '<span class="fra">● Conectando…</span>'};
  $('#cel-tunel').innerHTML = T[c.tunel.estado] || `<span class="verm" title="${esc(c.tunel.erro || '')}">● ${esc(cap(c.tunel.estado))}</span>`;
  $('#cel-lista').innerHTML = c.chaves.length ? c.chaves.map(k => `<div class="tar"><span>${esc(k.nome)} <span class="fra mini">desde ${quando(k.criado)}${k.usado ? ' · usou ' + quando(k.usado) : ''}</span></span>
      <a class="fra mini cel-rem" data-id="${esc(k.id)}" style="cursor:pointer">Remover</a></div>`).join('')
    : '<div class="fra mini">Nenhum celular cadastrado.</div>';
  $('#bt-cel').textContent = c.chaves.length ? 'Cadastrar outro celular' : 'Cadastrar celular';
  // sem PAINEL_URL o QR sairia como "None/?cadastro=...": esconde o botão e diz o que falta
  $('#bt-cel').hidden = !c.endereco;
  if (!c.endereco) $('#cel-lista').insertAdjacentHTML('beforeend', '<div class="verm mini">Falta configurar PAINEL_URL no orkestra.env antes de cadastrar (veja docs/celular.md).</div>');
}
$('#cel-lista').onclick = async e => {
  const a = e.target.closest('.cel-rem'); if (!a) return;
  if (a.dataset.conf !== '1') { a.dataset.conf = '1'; a.textContent = 'Remover?'; a.style.color = 'var(--verm)'; setTimeout(() => desenharCelular(), 3000); return; }
  await api('/api/celular/remover', {id: a.dataset.id}); desenharCelular();
};
$('#bt-cel').onclick = async () => {
  const r = await api('/api/celular/cadastro', {});
  $('#qr').innerHTML = r.svg; $('#modal-qr').hidden = false;
};
$('#qr-fechar').onclick = () => { $('#modal-qr').hidden = true; $('#qr').innerHTML = ''; desenharCelular(); };
desenharCelular(); setInterval(desenharCelular, 15000);

function desenharNotif() {
  $('#bt-notif').hidden = !D.prefs;   // servidor antigo: sem o botão até religar
  const on = !!(D.prefs && D.prefs.notificacoes);
  $('#bt-notif').innerHTML = on ? 'Notificações <span class="st-on">✓</span>' : 'Notificações <span class="st-off">✗</span>';
  $('#bt-notif').title = on ? 'Ligado: avisa no celular quando uma sessão espera você. Clique para desligar.' : 'Desligado: nada vai para o celular. Clique para ligar.';
}
$('#bt-notif').onclick = async () => {
  D.prefs = await api('/api/prefs', {notificacoes: !(D.prefs && D.prefs.notificacoes)}); desenharNotif();
};

// ------------------------------------------------------------------ Conectores: menu flutuante no topo
// Liga/desliga os conectores do Claude (claude.ai + Chrome). Vale para as sessões NOVAS; as abertas seguem como estão.
let CON = null;
function botaoConectores() {
  if (!CON || !CON.itens) return;
  const on = CON.itens.filter(i => i.ligado).length;
  $('#bt-con').innerHTML = `Conectores <span class="fra">${on}/${CON.itens.length}</span> ▾`;
}
function desenharConectores(msg) {
  const m = $('#menu-con');
  if (!CON) { m.innerHTML = '<div class="sec">CONECTORES</div><div class="fra mini">Lendo…</div>'; return; }
  botaoConectores();
  m.innerHTML = '<div class="sec">CONECTORES</div>'
    + (CON.carregando ? '<div class="fra mini">Buscando a lista no Claude (uns 10 s)…</div>' : '')
    + CON.itens.map((i, k) => `<div class="con${i.ligado ? '' : ' off'}" data-k="${k}" title="Clique para ${i.ligado ? 'desligar' : 'ligar'}">`
      + `<span class="${i.ligado ? 'st-on' : 'st-off'}">${i.ligado ? '✓' : '✗'}</span><span class="cn">${esc(i.rotulo)}</span>`
      + `<span class="fra mini">${esc(i.estado)}</span></div>`).join('')
    + (msg ? `<div class="mini verm" style="margin-top:6px">${esc(msg)}</div>` : '')
    + '<div class="fra mini con-rod">Vale para as sessões novas. Nas que já estão abertas, encerre e abra de novo.</div>'
    + '<a id="con-atu" class="fra mini">Atualizar lista</a>';
  m.querySelectorAll('.con').forEach(el => el.onclick = async () => {
    const i = CON.itens[+el.dataset.k];
    el.classList.add('esp');
    let r;
    try { r = await api('/api/conectores', {nome: i.nome, ligado: !i.ligado}); } catch (e) { r = {erro: String(e)}; }
    if (r.erro) { desenharConectores('Não mudou: ' + r.erro); return; }
    CON = r;
    desenharConectores(r.ok === false ? 'Gravou, mas a conferência não bateu. Abra de novo o menu para ver.' : '');
  });
  $('#con-atu').onclick = async () => {
    $('#con-atu').textContent = 'Atualizando (uns 10 s)…';
    try { CON = await api('/api/conectores/atualizar', {}); } catch (e) { }
    desenharConectores();
  };
  if (CON.carregando && !m.hidden) setTimeout(lerConectores, 5000);
}
async function lerConectores() {
  try { CON = await api('/api/conectores'); } catch (e) { return; }   // servidor antigo: sem o botão até religar
  $('#bt-con').hidden = false;
  if ($('#menu-con').hidden) botaoConectores(); else desenharConectores();
}
$('#bt-con').onclick = ev => {
  ev.stopPropagation();
  const m = $('#menu-con');
  if (!m.hidden) { m.hidden = true; return; }
  const r = $('#bt-con').getBoundingClientRect();
  m.style.top = (r.bottom + 6) + 'px';
  m.style.left = Math.max(8, Math.min(r.left, window.innerWidth - 308)) + 'px';
  m.hidden = false;
  desenharConectores();
  lerConectores();
};
$('#menu-con').onclick = ev => ev.stopPropagation();
document.addEventListener('click', () => { $('#menu-con').hidden = true; });
document.addEventListener('keydown', ev => { if (ev.key === 'Escape') $('#menu-con').hidden = true; });
lerConectores();

// ------------------------------------------------------------------ gravação de reunião
// O servidor grava (microfone = canal esquerdo, som do computador = direito). Sem D.reuniao: quadro escondido.
const mmss = s => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60, d = n => String(n).padStart(2, '0');
  return (h ? h + ':' + d(m) : d(m)) + ':' + d(x); };
const diaHora = iso => iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 16)}` : '';
let reuBase = null;   // {s, t}: o cronômetro anda sozinho entre as atualizações
function nivel(n, ok, erro) {
  if (erro) return '<span class="verm">falhou</span>';
  if (!ok) return '<span class="fra">abrindo…</span>';
  return `<span class="niv"><i style="width:${Math.min(100, Math.round(Math.sqrt(n || 0) * 140))}%"></i></span>`;
}
function desenharReuniao() {
  const R = D.reuniao; $('#reu-box').hidden = !R; $('#reu-topo').hidden = !(R && R.gravando);
  if (!R) return;
  const g = R.gravando;
  $('#bt-reu').innerHTML = g ? '■ Parar gravação' : '● Iniciar gravação da reunião';
  $('#bt-reu').classList.toggle('gravando', !!g);
  reuBase = g ? {s: g.segundos, t: Date.now()} : null;
  $('#reu-agora').innerHTML = g ? `<div class="reu-g"><span class="rec"></span> <b class="reu-cron">${mmss(g.segundos)}</b> · ${esc(g.projeto)}${g.titulo ? ' · ' + esc(g.titulo) : ''}</div>
    <div class="mini fra reu-niv">Microfone ${nivel(g.nivel_mic, g.ok_mic, g.erro_mic)} Computador ${nivel(g.nivel_pc, g.ok_pc, g.erro_pc)}</div>` : '';
  $('#reu-topo').innerHTML = g ? `<span class="rec"></span> Gravando <span class="reu-cron">${mmss(g.segundos)}</span>` : '';
  const est = r => {
    if (r.estado === 'pronta') return `<span class="ver">Pronta</span><a class="reu-a" data-abrir="${esc(r.id)}">Abrir transcrição</a>`;
    if (r.estado === 'processando') return `<span class="ama">${r.etapa ? esc(r.etapa) : 'Transcrevendo'}…</span>`;
    if (r.estado === 'na fila') return '<span class="ama">Na fila para transcrever</span>';
    if (r.estado === 'gravando') return '<span class="verm">● Gravando no celular</span>';
    const de_novo = r.audio_apagado ? '' : `<a class="reu-a" data-repro="${esc(r.id)}">Tentar de novo</a>`;
    if (r.estado === 'só áudio') return `<span class="fra">Só o áudio (sem transcrição)</span>${r.md ? `<a class="reu-a" data-abrir="${esc(r.id)}">Abrir</a>` : ''}${de_novo}`;
    return `<span class="verm" title="${esc(r.erro || '')}">Erro ao transcrever</span>${de_novo}`;
  };
  const req = [];
  if (R.falta && R.falta.length) req.push(`Para gravar no computador, instale: <code>py -m pip install --user ${esc(R.falta.join(' '))}</code>`);
  if (!R.groq) req.push('Sem GROQ_API_KEY no orkestra.env: grava só o áudio, sem transcrição.');
  $('#reu-req').innerHTML = req.join('<br>');
  $('#reu-lista').innerHTML = R.recentes.length ? R.recentes.map(r => `<div class="reu-i">
      <div class="reu-t"><span class="fra">${diaHora(r.inicio)}</span> ${esc(r.titulo || 'Reunião')} <span class="fra">· ${esc(r.projeto)}${r.origem === 'celular' ? ' · celular' : ''}${r.duracao_s ? ' · ' + mmss(r.duracao_s) : ''}</span></div>
      <div class="mini">${est(r)}</div></div>`).join('') : '<div class="fra mini" style="margin-top:6px">Nenhuma reunião gravada ainda.</div>';
}
setInterval(() => {
  if (!reuBase) return;
  const t = mmss(reuBase.s + (Date.now() - reuBase.t) / 1000);
  document.querySelectorAll('.reu-cron').forEach(el => el.textContent = t);
}, 1000);
$('#bt-reu').onclick = async () => {
  if (D.reuniao && D.reuniao.gravando) {
    if (!confirm('Parar a gravação da reunião? A transcrição começa em seguida.')) return;
    $('#bt-reu').disabled = true;
    try { await api('/api/reuniao/parar', {}); } finally { $('#bt-reu').disabled = false; }
    atualizar(); return;
  }
  const atual = aba === 'projeto' && projSel ? projSel : 'Geral';
  const nomes = ['Geral', ...D.projetos.filter(p => verPessoais() || !p.pessoal).map(p => p.nome).filter(n => n !== 'Geral')];
  $('#r-proj').innerHTML = nomes.map(n => `<option ${n === atual ? 'selected' : ''}>${esc(n)}</option>`).join('');
  $('#r-tit').value = ''; $('#r-erro').textContent = '';
  $('#modal-reu').hidden = false; $('#r-tit').focus();
};
$('#r-cancela').onclick = () => $('#modal-reu').hidden = true;
$('#r-tit').onkeydown = e => { if (e.key === 'Enter') $('#r-ok').click(); if (e.key === 'Escape') $('#r-cancela').click(); };
$('#r-ok').onclick = async () => {
  $('#r-ok').disabled = true; $('#r-erro').textContent = 'Abrindo o microfone e o som do computador…';
  let r;
  try { r = await api('/api/reuniao/iniciar', {projeto: $('#r-proj').value, titulo: $('#r-tit').value.trim()}); }
  catch (e) { r = {ok: false, erro: 'O servidor não respondeu (precisa ser religado para ter a gravação?).'}; }
  $('#r-ok').disabled = false;
  if (!r.ok) { $('#r-erro').textContent = r.erro || 'Não consegui iniciar.'; return; }
  $('#modal-reu').hidden = true; atualizar();
};
$('#reu-lista').onclick = async e => {
  const a = e.target.closest('[data-abrir],[data-repro]'); if (!a) return;
  if (a.dataset.abrir) api('/api/reuniao/abrir', {id: a.dataset.abrir});
  else { await api('/api/reuniao/reprocessar', {id: a.dataset.repro}); atualizar(); }
};
$('#reu-topo').onclick = () => $('#reu-box').scrollIntoView({behavior: 'smooth'});


function desenharLembretes() {
  // linhas do MEMORY.md (memória do Claude Code) com a palavra LEMBRAR
  $('#lembretes').innerHTML = (D.lembretes || []).filter(l => verPessoais() || !l.pessoal).map(l =>
    `<div class="lem"><span class="azul">▸</span> ${esc(l.texto)} <span class="fra">· ${esc(l.projeto)}</span></div>`).join('')
    || '<div class="fra mini">Nenhum. Escreva LEMBRAR numa linha do MEMORY.md do Claude Code.</div>';
}

// ------------------------------------------------------------------ limites da conta (gravados pela linha de status do Claude Code)
function desenharLimites() {
  const L = D.limites;
  if (!L) { $('#limites').innerHTML = '<span class="fra">Limites: aparecem após a próxima resposta do Claude</span>'; return; }
  const um = (rot, x, longo) => {
    if (!x) return '';
    const p = Math.round(x.used_percentage || 0), cor = p >= 85 ? 'var(--verm)' : 'var(--cla)';   // laranja Claude; vermelho só no fim
    const d = new Date((x.resets_at || 0) * 1000);
    const volta = longo ? d.toLocaleDateString('pt-BR', {weekday: 'short', day: '2-digit', month: '2-digit'}) + ' ' + d.getHours() + 'h'
      : d.toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'});
    return `<span class="lim" title="Volta a 0% em ${volta}">${rot}<span class="barra"><i style="width:${p}%;background:${cor}"></i></span>
      <b style="color:${cor}">${p}%</b><span class="fra">Volta ${volta}</span></span>`;
  };
  $('#limites').innerHTML = um('5h', L.cinco_horas, false) + um('Semana', L.semana, true)
    + `<span class="fra" title="Atualiza a cada resposta de qualquer sessão">· ${hora(L.gravado)}</span>`;
}

// ------------------------------------------------------------------ grade de sessões
function desenharGrade() {
  const g = $('#grade');
  const vivos = new Set();
  // 1) terminais abertos pelo painel (interativos)
  for (const t of D.terminais) {
    const s = D.sessoes.find(x => x.terminal === t.id);
    if (!verPessoais() && (s?.pessoal || projPessoal(t.projeto))) continue;
    vivos.add('t' + t.id);
    let el = document.getElementById('t' + t.id);
    if (!el) { el = criarJanelaTerminal(t); g.prepend(el); }
    el.classList.toggle('espera', s?.estado === 'idle'); el.classList.toggle('trab', s?.estado === 'busy' || s?.estado === 'shell');
    el.dataset.sid = s?.id || '';
    if (!el.querySelector('.n input')) el.querySelector('.n').textContent = cap(s?.nome || t.nome);
    el.querySelector('.e').innerHTML = s ? `<span class="ponto ${s.estado}"></span>${ESTADO[s.estado] || s.estado} · ${hora(s.desde)}`
      : (t.vivo ? '<span class="fra">Iniciando…</span>' : '<span class="fra">Encerrada</span>');
  }
  // 2) sessões abertas no PowerShell (só leitura: última fala)
  for (const s of D.sessoes.filter(x => !x.terminal && visivel(x))) {
    const id = 's' + s.id; vivos.add(id);
    let el = document.getElementById(id);
    if (!el) {
      el = document.createElement('div'); el.className = 'jan'; el.id = id;
      el.innerHTML = `<div class="tit"><span class="n"></span><span class="fra mini">PowerShell</span><span class="e"></span>
        <button title="Dar outro nome" data-ren>✎</button><button title="Ampliar" data-amp>⤢</button></div><div class="txt"></div><div class="rod">Aberta numa janela do PowerShell: responda lá. Sessões novas, abra aqui pelo painel.</div>`;
      g.appendChild(el);
    }
    el.classList.toggle('espera', s.estado === 'idle'); el.classList.toggle('trab', s.estado === 'busy' || s.estado === 'shell');
    el.dataset.sid = s.id;
    if (!el.querySelector('.n input')) el.querySelector('.n').textContent = cap(s.nome || s.nome_auto);
    el.querySelector('.e').innerHTML = `<span class="ponto ${s.estado}"></span>${ESTADO[s.estado] || s.estado} · ${hora(s.desde)}`;
    const txt = (s.pedido ? `<div class="ped">Você: ${esc(s.pedido)}</div>` : '') + md(s.claude || '');
    const box = el.querySelector('.txt');
    if (box.dataset.h !== txt) { box.innerHTML = txt; box.dataset.h = txt; }
  }
  for (const el of [...g.children]) if (!vivos.has(el.id)) { fecharXT(el.id.slice(1)); el.remove(); }
  $('#vazio').hidden = g.children.length > 0;
  g.classList.toggle('um', !!focado && !!document.getElementById(focado));
  for (const el of g.children) el.hidden = !!focado && g.classList.contains('um') && el.id !== focado;
  // colunas pela quantidade de janelas — 2 e 3 lado a lado, 4 em 2×2, 5–6 em 3×2, 7–9 em 3×3, mais = 4 colunas
  const n = [...g.children].filter(el => !el.hidden).length;
  const cols = g.classList.contains('um') || n <= 1 ? 1 : n <= 3 ? n : n === 4 ? 2 : n <= 9 ? 3 : 4;
  g.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
  for (const x of Object.values(XT)) x.ajustar();
}

// O que o Claude escreve em NEGRITO (o importante) sai em AMARELO no terminal, como no console do Windows.
// Troca só o negrito sem cor própria: acrescenta a cor 93 (amarelo #f9f1a5) e devolve a cor padrão quando o negrito acaba.
function realceNegrito() {
  let negrito = false, cor = false, pus = false, resto = '';
  const sgr = params => {
    const p = params === '' ? ['0'] : params.split(';');
    for (let i = 0; i < p.length; i++) {
      const n = +p[i] || 0;
      if (n === 0) { negrito = false; cor = false; pus = false; }
      else if (n === 1) negrito = true;
      else if (n === 22) negrito = false;
      else if ((n >= 30 && n <= 37) || (n >= 90 && n <= 97)) { cor = true; pus = false; }
      else if (n === 39) { cor = false; pus = false; }
      else if (n === 38 || n === 48) { if (n === 38) { cor = true; pus = false; } i += p[i + 1] === '5' ? 2 : p[i + 1] === '2' ? 4 : 0; }
    }
    let extra = '';
    if (negrito && !cor && !pus) { extra = ';93'; pus = true; }
    else if (pus && !negrito) { extra = ';39'; pus = false; }
    return '\x1b[' + (params === '' ? '0' : params) + extra + 'm';
  };
  return txt => {
    txt = resto + txt; resto = '';
    const m = txt.match(/\x1b(\[[0-9;:?]*)?$/);          // sequência cortada no fim do pedaço: espera o próximo
    if (m) { resto = m[0]; txt = txt.slice(0, m.index); }
    return txt.replace(/\x1b\[([0-9;]*)m/g, (_, prm) => sgr(prm));
  };
}

function criarJanelaTerminal(t) {
  const el = document.createElement('div'); el.className = 'jan'; el.id = 't' + t.id;
  el.innerHTML = `<div class="tit"><span class="n">${esc(cap(t.nome))}</span><span class="fra mini">${esc(t.projeto || '')}</span>
    <span class="e"></span><button title="Dar outro nome" data-ren>✎</button><button title="Ampliar" data-amp>⤢</button><button title="Encerrar a sessão" data-fim>✕</button></div><div class="term"></div>`;
  // Igual à janela do PowerShell: Lucida Console fina (o console não engrossa o negrito, só clareia a cor)
  // e a paleta do Windows Terminal — amarelo #f9f1a5 e azul #3b78ff, fundo preto.
  const term = new Terminal({fontFamily: '"Lucida Console", Consolas, monospace', fontSize: TAM_FONTE, fontWeight: 'normal',
    fontWeightBold: 'normal', drawBoldTextInBrightColors: true, cursorBlink: true, allowProposedApi: true, scrollback: 5000,
    theme: {background: '#000000', foreground: '#cccccc', cursor: '#cccccc', selectionBackground: '#3a3a3a',
      black: '#0c0c0c', red: '#c50f1f', green: '#13a10e', yellow: '#f9f1a5', blue: '#3b78ff', magenta: '#881798', cyan: '#3a96dd', white: '#cccccc',
      brightBlack: '#767676', brightRed: '#e74856', brightGreen: '#16c60c', brightYellow: '#f9f1a5', brightBlue: '#3b78ff',
      brightMagenta: '#b4009e', brightCyan: '#61d6d6', brightWhite: '#f2f2f2'}});
  const fit = new FitAddon.FitAddon(); term.loadAddon(fit);
  term.loadAddon(new Unicode11Addon.Unicode11Addon()); term.unicode.activeVersion = '11';
  // ENTER — com texto digitado, 1 Enter = nova linha (parágrafo, não envia); 2 Enters seguidos = envia.
  // Sem texto digitado (menus de escolha, setas, prompt vazio) o Enter envia na hora, como antes.
  // Ctrl+Enter = envia já; Shift+Enter = sempre nova linha. A nova linha vai como Ctrl+J, que o Claude aceita sem enviar.
  let compondo = false, quebra = false;
  const mandar = d => ws.readyState === 1 && ws.send(JSON.stringify({t: 'i', d}));
  term.attachCustomKeyEventHandler(e => {   // Ctrl+C com texto selecionado = copiar (sem interromper o Claude)
    if (e.type === 'keydown' && e.ctrlKey && e.key === 'c' && term.hasSelection()) {
      navigator.clipboard.writeText(term.getSelection()); term.clearSelection(); return false;
    }
    if (e.key === 'Enter' && !e.altKey && !e.metaKey) {
      if (e.type !== 'keydown') return false;
      if (e.ctrlKey) { mandar('\r'); compondo = quebra = false; }
      else if (e.shiftKey) { mandar('\n'); }
      else if (quebra) { mandar('\x7f\r'); compondo = quebra = false; }   // apaga a linha em branco e envia
      else if (compondo) { mandar('\n'); quebra = true; }
      else mandar('\r');
      return false;
    }
    if (e.type === 'keydown' && !['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(e.key)) {
      quebra = false;
      if (['ArrowUp', 'ArrowDown', 'Escape'].includes(e.key)) compondo = false;
    }
    return true;
  });
  const ws = new WebSocket(`ws://${location.host}/ws/terminal/${t.id}?chave=${encodeURIComponent(window.CHAVE)}`);
  const realce = realceNegrito();
  ws.onmessage = m => { const x = JSON.parse(m.data); if (x.t === 'o') term.write(realce(x.d)); };
  term.onData(d => {
    if (d === '\x03' || d === '\x15') compondo = false;
    else if (d.charCodeAt(0) >= 32 && d !== '\x7f') compondo = true;   // letras ou texto colado
    mandar(d);
  });
  const zerarEnter = () => { compondo = quebra = false; };
  let ult = '';
  const ajustar = () => {
    if (el.hidden || !el.isConnected) return;
    try { fit.fit(); } catch (e) { return; }
    const k = term.rows + 'x' + term.cols;
    if (k !== ult && ws.readyState === 1) { ult = k; ws.send(JSON.stringify({t: 'r', l: term.rows, c: term.cols})); }
  };
  ws.onopen = () => setTimeout(ajustar, 50);
  XT[t.id] = {term, fit, ws, el, ajustar, zerarEnter, estado: null};
  setTimeout(() => { term.open(el.querySelector('.term')); ajustar(); term.focus(); }, 0);
  return el;
}

function fecharXT(id) {
  const x = XT[id]; if (!x) return;
  x.ws.close(); x.term.dispose(); delete XT[id];
}

$('#grade').addEventListener('click', async e => {
  const jan = e.target.closest('.jan'); if (!jan) return;
  if (e.target.matches('[data-ren]') && jan.dataset.sid) {
    const n = jan.querySelector('.n'), atual = n.textContent;
    n.innerHTML = `<input value="${esc(atual)}">`;
    const inp = n.querySelector('input'); inp.focus(); inp.select();
    const fim = async salvar => {
      if (salvar) await api('/api/nome', {id: jan.dataset.sid, nome: inp.value});
      n.textContent = cap(salvar ? inp.value || atual : atual); atualizar();
    };
    inp.onkeydown = ev => { if (ev.key === 'Enter') fim(true); if (ev.key === 'Escape') fim(false); ev.stopPropagation(); };
    inp.onblur = () => n.querySelector('input') && fim(false);
    return;
  }
  if (e.target.matches('[data-amp]')) { focado = focado === jan.id ? null : jan.id; desenharGrade(); setTimeout(desenharGrade, 60); }
  if (e.target.matches('[data-fim]')) {
    if (e.target.dataset.conf !== '1') {  // dois cliques para encerrar, sem caixa de confirmação do navegador
      e.target.dataset.conf = '1'; e.target.textContent = 'Encerrar?'; e.target.style.color = 'var(--verm)';
      setTimeout(() => { e.target.dataset.conf = ''; e.target.textContent = '✕'; e.target.style.color = ''; }, 3000);
      return;
    }
    await api(`/api/sessao/${jan.id.slice(1)}/encerrar`, {}); if (focado === jan.id) focado = null; atualizar();
  }
});
window.addEventListener('resize', () => Object.values(XT).forEach(x => x.ajustar()));

// ------------------------------------------------------------------ cantinho do print
function desenharPrint() {
  const p = D.print || {};
  $('#print-vazio').hidden = !!p.arquivo;
  $('#print-img').hidden = !p.arquivo;
  $('#print-hora').textContent = p.arquivo ? '· ' + quando(p.quando) : '';
  if (p.arquivo && $('#print-img').dataset.a !== p.arquivo) {
    $('#print-img').src = `/api/print/${p.arquivo}?chave=${encodeURIComponent(window.CHAVE)}`;
    $('#print-img').dataset.a = p.arquivo;
  }
  const dest = D.terminais.filter(t => t.vivo);
  $('#print-acao').hidden = !p.arquivo || !dest.length;
  $('#print-dica').hidden = !p.arquivo;
  const atual = $('#print-dest').value;
  $('#print-dest').innerHTML = dest.map(t => `<option value="${t.id}">Para ${esc(cap(D.sessoes.find(s => s.terminal === t.id)?.nome || t.nome))}</option>`).join('');
  if (dest.some(t => t.id === atual)) $('#print-dest').value = atual;
}
$('#bt-print').onclick = async () => {
  const id = $('#print-dest').value;
  await api('/api/print/enviar', {terminal: id});
  const x = XT[id]; if (x) x.term.focus();
};
$('#print-img').onclick = async () => {  // copia o caminho do print para colar numa sessão do PowerShell
  const r = await api('/api/painel'); const a = r.print?.arquivo; if (!a) return;
  const caminho = (await api('/api/print/caminho?nome=' + encodeURIComponent(a))).caminho;
  await navigator.clipboard.writeText(caminho);
  $('#print-dica').textContent = 'Caminho copiado: cole na sessão (Ctrl+V).';
};

// ------------------------------------------------------------------ abas, projeto, tarefas
function mostrar(qual) {
  aba = qual;
  $('#v-painel').hidden = qual !== 'painel'; $('#v-projeto').hidden = qual !== 'projeto'; $('#v-tarefas').hidden = qual !== 'tarefas';
  document.querySelectorAll('#abas a').forEach(a => a.classList.toggle('at', a.dataset.aba === qual));
  desenharProjetos();
  if (qual === 'painel') { desenharGrade(); setTimeout(() => Object.values(XT).forEach(x => x.ajustar()), 30); }
}
// clicar no resumo das tarefas ("Todas rodaram bem" ou as falhas) abre a lista completa, a mais recente primeiro
$('#tarefas-res').onclick = () => { mostrar('tarefas'); desenharTarefas(true); };
$('#abas').onclick = e => { const a = e.target.closest('a'); if (!a) return; mostrar(a.dataset.aba); if (aba === 'tarefas') desenharTarefas(true); };

$('#lista-proj').onclick = e => {
  const g = e.target.closest('.grp');
  if (g) { localStorage.setItem('mc_g_' + g.dataset.g, grupoFechado(g.dataset.g) ? '0' : '1'); desenharProjetos(); return; }
  const p = e.target.closest('.proj'); if (p) abrirProjeto(p.dataset.p);
};

async function abrirProjeto(nome) {
  projSel = nome; mostrar('projeto');
  const v = $('#v-projeto'); v.innerHTML = '<div class="fra" style="padding:20px">Carregando…</div>';
  const p = await api('/api/projeto?nome=' + encodeURIComponent(nome));
  if (p.erro) { v.innerHTML = `<div class="verm">${esc(p.erro)}</div>`; return; }
  const ss = sessoesDo(nome);
  const li = arr => arr.length ? '<ul>' + arr.map(x => `<li>${esc(x)}</li>`).join('') + '</ul>' : '<div class="fra">—</div>';
  const st = (D.projetos.find(x => x.nome === nome) || {}).status;
  v.innerHTML = `<div class="painel pcab"><h1>${esc(p.nome)}</h1>
      <span class="fra">${p.skill ? 'Skill /' + esc(p.skill) : 'Sem skill'} · Alterado em ${quando(p.ultima)}</span>
      <select data-status ${D.grupos ? '' : 'hidden'} title="Grupo do projeto na lista à esquerda">${(D.grupos || []).map(g => `<option ${g === st ? 'selected' : ''}>${esc(g)}</option>`).join('')}</select>
      <span style="margin-left:auto"></span>
      ${ss.map(s => `<span><span class="ponto ${s.estado}"></span>${esc(cap(s.nome || s.nome_auto))} ${ESTADO[s.estado] || ''}</span>`).join(' ')}
      <button class="bt" data-pasta>Abrir pasta</button><button class="bt ch" data-nova>+ Sessão neste projeto</button></div>
    <div class="pgrid">
      <div class="painel"><div class="sec">RESUMO</div>${li(p.resumo_todo || [])}</div>
      <div class="painel"><div class="sec">ÚLTIMAS DECISÕES</div>${li((p.decisoes || []).slice(-6).reverse())}</div>
      <div class="painel"><div class="sec">ARQUIVOS RECENTES</div>${(p.arquivos || []).map(a =>
        `<div class="arq" data-c="${esc(a.caminho)}"><span>${esc(a.nome)}</span><span class="fra">${quando(a.quando)}</span></div>`).join('')}</div>
    </div>
    <div class="painel pconv"><div class="sec">CONVERSAS ANTERIORES</div><div data-conv class="fra">Carregando…</div></div>
    ${p.retomada_texto ? `<div class="painel pret"><div class="sec">RETOMADA · ${esc((p.retomada || '').split('\\').pop())}</div>${esc(p.retomada_texto)}</div>`
      : p.leiame ? `<div class="painel pret"><div class="sec">LEIA-ME</div>${esc(p.leiame)}</div>` : ''}`;
  v.querySelector('[data-nova]').onclick = () => novaSessao(nome, nome);
  v.querySelector('[data-status]').onchange = async e => { await api('/api/status', {nome, status: e.target.value}); atualizar(); };
  api('/api/conversas?projeto=' + encodeURIComponent(nome)).then(r => {
    const l = r.lista || [], box = v.querySelector('[data-conv]'); if (!box) return;
    box.classList.toggle('fra', !l.length);
    box.innerHTML = l.length ? l.map(c => `<div class="conv"><span class="cq">${quando(c.quando)}</span>
        <span class="cn">${esc(cap(c.nome))}</span><span class="cp fra">${esc(c.pedido)}</span>
        ${c.aberta ? '<span class="ver">Aberta</span>' : `<button class="bt" data-ret="${esc(c.id)}" data-nome="${esc(cap(c.nome))}">Retomar</button>`}</div>`).join('')
      : 'Nenhuma conversa deste projeto nos últimos 120 dias.';
    box.querySelectorAll('[data-ret]').forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = 'Abrindo…';
      const r2 = await api('/api/sessao', {projeto: nome, nome: b.dataset.nome, retomar: b.dataset.ret});
      if (r2.erro) { b.textContent = cap(r2.erro); return; }
      focado = null; mostrar('painel'); await atualizar();
      if (r2.id) setTimeout(() => XT[r2.id]?.term.focus(), 300);
    });
  });
  v.querySelector('[data-pasta]').onclick = () => api('/api/abrir', {projeto: nome});
  v.querySelectorAll('.arq').forEach(a => a.onclick = () => api('/api/abrir', {caminho: a.dataset.c}));
}

async function desenharTarefas(cheio) {
  const r = await api('/api/tarefas');
  const l = r.lista || [];
  const falhas = l.filter(t => !t.ok);
  $('#tarefas-res').innerHTML = (falhas.length ? falhas.map(t => `<div class="tar"><span class="verm">✕ ${esc(t.nome)}</span><span class="fra">${esc(t.resultado)}</span></div>`).join('')
    : '<div class="tar"><span class="ver">✓ Todas rodaram bem</span></div>') + `<div class="fra mini">${l.length} tarefas do Windows</div>`;
  const ord = [...l].sort((a, b) => (b.ultima || '').localeCompare(a.ultima || ''));
  if (cheio) $('#v-tarefas').innerHTML = `<div class="painel" style="padding:10px"><div class="sec">TAREFAS AGENDADAS DO WINDOWS · ${l.length} · ÚLTIMA EXECUÇÃO PRIMEIRO</div><table class="tt"><tr><th></th><th>Tarefa</th><th>Última</th><th>Resultado</th><th>Próxima</th></tr>
    ${ord.map(t => `<tr><td>${t.ok ? '<span class="ver">✓</span>' : '<span class="verm">✕</span>'}</td><td>${esc(t.nome)}</td>
      <td>${esc((t.ultima || '').replace('T', ' ').slice(0, 16))}</td><td>${esc(t.estado === 'Disabled' ? 'Desativada' : t.resultado)}</td>
      <td>${esc((t.proxima || '').replace('T', ' ').slice(0, 16))}</td></tr>`).join('')}</table></div>`;
}

// ------------------------------------------------------------------ nova sessão
function novaSessao(projeto, nome) {
  $('#m-proj').innerHTML = '<option value="">(sem projeto)</option>' + D.projetos.map(p =>
    `<option ${p.nome === projeto ? 'selected' : ''}>${esc(p.nome)}</option>`).join('');
  $('#m-nome').value = nome || '';
  $('#m-erro').textContent = '';
  $('#modal').hidden = false; $('#m-nome').focus();
}
$('#m-proj').onchange = () => { if (!$('#m-nome').value) $('#m-nome').value = $('#m-proj').value; };
$('#bt-nova').onclick = () => novaSessao(aba === 'projeto' ? projSel : '', aba === 'projeto' ? projSel : '');
$('#m-cancela').onclick = () => $('#modal').hidden = true;
$('#m-nome').onkeydown = e => { if (e.key === 'Enter') $('#m-ok').click(); if (e.key === 'Escape') $('#m-cancela').click(); };
$('#m-ok').onclick = async () => {
  const projeto = $('#m-proj').value, nome = $('#m-nome').value.trim() || projeto || 'painel';
  $('#m-erro').textContent = '';
  let r;
  try { r = await api('/api/sessao', {projeto, nome}); } catch (e) { r = {erro: String(e)}; }
  if (r.erro) { $('#m-erro').textContent = 'A sessão não abriu: ' + r.erro; return; }
  $('#modal').hidden = true;
  focado = null; mostrar('painel'); await atualizar();
  if (r.id) setTimeout(() => XT[r.id]?.term.focus(), 300);
};

atualizar(); desenharTarefas(false);
setInterval(atualizar, 3000);
setInterval(() => desenharTarefas(aba === 'tarefas'), 300000);
