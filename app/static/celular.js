// Orkestra — celular. Entrada pela digital (chave de acesso); lista e responde sessões do painel.
const $ = s => document.querySelector(s);
const esc = t => String(t ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const md = t => esc(t).split('\n').map(l => /^#{1,4}\s/.test(l) ? `<span class="tt1">${l.replace(/^#+\s*/, '')}</span>` : l).join('\n')
  .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
const hora = s => s ? new Date(s * 1000).toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit'}) : '';
const ESTADO = {idle: 'Espera você', busy: 'Trabalhando', shell: 'Rodando comando', hibernada: 'Hibernada (responda para acordar)'};
const post = (url, corpo) => fetch(url, {method: 'POST', credentials: 'same-origin',
  headers: {'Content-Type': 'application/json', 'X-MC': '1'}, body: JSON.stringify(corpo || {})});
const get = url => fetch(url, {credentials: 'same-origin'});

// base64url <-> ArrayBuffer (formato das chaves de acesso)
const b2buf = s => { s = s.replace(/-/g, '+').replace(/_/g, '/'); while (s.length % 4) s += '=';
  return Uint8Array.from(atob(s), c => c.charCodeAt(0)).buffer; };
const buf2b = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

const params = new URLSearchParams(location.search);
const tokenCadastro = params.get('cadastro');
let alvo = params.get('sessao');      // id da conversa vindo do toque no aviso
let L = [], atual = null, aba = 'fala', timer = null;

function mostrar(v) {
  for (const id of ['v-entrar', 'v-lista', 'v-sessao', 'v-reuniao', 'v-resumo']) $('#' + id).hidden = id !== v;
  $('#voltar').hidden = v !== 'v-sessao'; $('#bt-sair').hidden = $('#bt-notif').hidden = v === 'v-entrar';
  $('#menu').hidden = v === 'v-entrar' || v === 'v-sessao';   // menu das áreas
  document.querySelectorAll('#menu a').forEach(a => a.classList.toggle('at', a.dataset.v === v));
  if (v !== 'v-sessao') $('#titulo').textContent = '';
}

// ------------------------------------------------------------------ entrar / cadastrar
async function inicio() {
  const e = await (await get('/auth/estado')).json();
  if (e.entrou && !tokenCadastro) { if (tokenCadastro) history.replaceState(null, '', '/'); return entrou(); }
  mostrar('v-entrar');
  $('#bt-cadastrar').hidden = !tokenCadastro;
  $('#bt-entrar').hidden = !!tokenCadastro || !e.tem_chave;
  $('#entrar-msg').textContent = tokenCadastro ? 'Toque em "Cadastrar este celular" e confirme com a digital.'
    : e.tem_chave ? 'Entre com a digital do seu celular.' : 'Nenhum celular cadastrado. Gere o QR no painel do computador.';
  if (e.travado) $('#entrar-erro').textContent = 'Muitas tentativas. Espere 15 minutos.';
}

$('#bt-cadastrar').onclick = async () => {
  $('#entrar-erro').textContent = ''; $('#bt-cadastrar').disabled = true;
  try {
    const r = await post('/auth/cadastro/opcoes', {token: tokenCadastro}); const o = await r.json();
    if (!r.ok) throw new Error(o.erro || 'Falhou');
    const publicKey = {...o, challenge: b2buf(o.challenge), user: {...o.user, id: b2buf(o.user.id)},
      excludeCredentials: (o.excludeCredentials || []).map(c => ({...c, id: b2buf(c.id)}))};
    const c = await navigator.credentials.create({publicKey});
    const cred = {id: c.id, rawId: buf2b(c.rawId), type: c.type, authenticatorAttachment: c.authenticatorAttachment,
      clientExtensionResults: c.getClientExtensionResults(),
      response: {clientDataJSON: buf2b(c.response.clientDataJSON), attestationObject: buf2b(c.response.attestationObject),
        transports: c.response.getTransports ? c.response.getTransports() : []}};
    const nome = /Android/i.test(navigator.userAgent) ? 'Celular Android' : 'Celular';
    const r2 = await post('/auth/cadastro/fim', {token: tokenCadastro, credencial: cred, nome}); const o2 = await r2.json();
    if (!r2.ok) throw new Error(o2.erro || 'Falhou');
    history.replaceState(null, '', '/'); location.reload();
  } catch (e) {
    $('#entrar-erro').textContent = e.name === 'NotAllowedError' ? 'Cancelado ou sem digital.' : (e.message || String(e));
  } finally { $('#bt-cadastrar').disabled = false; }
};

$('#bt-entrar').onclick = async () => {
  $('#entrar-erro').textContent = ''; $('#bt-entrar').disabled = true;
  try {
    const r = await post('/auth/entrar/opcoes'); const o = await r.json();
    if (!r.ok) throw new Error(o.erro || 'Falhou');
    const publicKey = {challenge: b2buf(o.challenge), rpId: o.rpId, timeout: o.timeout, userVerification: o.userVerification,
      allowCredentials: (o.allowCredentials || []).map(c => ({...c, id: b2buf(c.id)}))};
    const c = await navigator.credentials.get({publicKey});
    const cred = {id: c.id, rawId: buf2b(c.rawId), type: c.type, clientExtensionResults: c.getClientExtensionResults(),
      authenticatorAttachment: c.authenticatorAttachment,
      response: {clientDataJSON: buf2b(c.response.clientDataJSON), authenticatorData: buf2b(c.response.authenticatorData),
        signature: buf2b(c.response.signature), userHandle: c.response.userHandle ? buf2b(c.response.userHandle) : null}};
    const r2 = await post('/auth/entrar/fim', {id: o._id, credencial: cred}); const o2 = await r2.json();
    if (!r2.ok) throw new Error(o2.erro || 'Falhou');
    entrou();
  } catch (e) {
    $('#entrar-erro').textContent = e.name === 'NotAllowedError' ? 'Cancelado ou sem digital.' : (e.message || String(e));
  } finally { $('#bt-entrar').disabled = false; }
};

// Notificações (o mesmo botão do painel do computador): ✓ verde = avisa no celular quando uma sessão espera você
let notifLigada = false;
function desenharNotif(v) {
  $('#bt-notif').style.display = v === undefined ? 'none' : '';   // servidor antigo (sem a rota) = esconde o botão
  if (v === undefined) return;
  notifLigada = !!v;
  $('#bt-notif').innerHTML = `🔔 <span class="${v ? 'on' : 'off'}">${v ? '✓' : '✗'}</span>`;
}
$('#bt-notif').onclick = async () => {
  const r = await post('/api/notif', {ligar: !notifLigada}); if (r.ok) desenharNotif((await r.json()).notificacoes);
};
$('#sug-usar').onclick = () => { const c = $('#texto'); c.value = $('#sug-txt').textContent; c.focus(); };
$('#sug-enviar').onclick = async () => {
  const t = $('#sug-txt').textContent; if (!t) return;
  $('#sug-enviar').disabled = true; if (await enviar({texto: t})) $('#sug').hidden = true; $('#sug-enviar').disabled = false;
};

$('#bt-sair').onclick = async () => { await post('/auth/sair'); location.reload(); };

// ------------------------------------------------------------------ lista e sessão
async function carregar() {
  let r;
  try { r = await get('/api/sessoes'); } catch (e) { return; }   // sem rede = tenta de novo em 3 s
  if (r.status === 401) { clearInterval(timer); timer = null; return inicio(); }
  if (!r.ok) return;
  const resp = await r.json(); L = resp.lista; desenharNotif(resp.notificacoes);
  if (alvo) {
    const s = L.find(x => x.conversa === alvo || x.id === alvo); alvo = null;
    if (s) { abrir(s); return; }
  }
  if (!$('#v-lista').hidden) desenharLista();
  if (atual) { const s = L.find(x => x.conversa === atual.conversa); if (s) { atual = s; desenharSessao(); } }
}

function entrou() {
  mostrar('v-lista'); carregar(); estadoPush();
  if (!timer) timer = setInterval(carregar, 3000);
  reuAoEntrar();   // retoma o envio do áudio guardado e a gravação interrompida
}

function desenharLista() {
  $('#lista-vazia').hidden = L.length > 0;
  $('#lista').innerHTML = L.map((s, i) => `<div class="card ${s.estado === 'idle' ? 'idle' : (s.estado === 'busy' || s.estado === 'shell') ? 'busy' : ''}" data-i="${i}">
    <div class="cab"><span class="n">${esc(s.nome)}</span><span class="e">${esc(ESTADO[s.estado] || '')} · ${hora(s.desde)}</span></div>
    <div class="p">${esc(s.projeto || '')}${s.responde ? '' : ' · PowerShell (só leitura)'}</div>
    ${s.claude ? `<div class="f">${esc(s.claude.slice(0, 220))}</div>` : ''}</div>`).join('');
}
$('#lista').onclick = e => { const c = e.target.closest('.card'); if (c) abrir(L[+c.dataset.i]); };

function abrir(s) {
  atual = s; mostrar('v-sessao'); aba = 'fala'; desenharSessao();
}
$('#voltar').onclick = () => { pararVoz(); atual = null; mostrar('v-lista'); desenharLista(); };

async function desenharSessao() {
  const s = atual; if (!s) return;
  $('#titulo').innerHTML = `<span style="color:${s.estado === 'idle' ? 'var(--lar)' : 'var(--ver)'}">${esc(s.nome)}</span>`;
  document.querySelectorAll('#abas a').forEach(a => a.classList.toggle('at', a.dataset.aba === aba));
  $('#fala').hidden = aba !== 'fala'; $('#tela').hidden = aba !== 'tela';
  $('#teclas').hidden = $('#linha').hidden = !s.responde; $('#so-ver').hidden = s.responde;
  $('#abas a[data-aba="tela"]').hidden = !s.responde;
  const sug = s.responde && s.estado === 'idle' ? s.sugestao : null;
  $('#sug').hidden = !sug; if (sug && $('#sug-txt').textContent !== sug) $('#sug-txt').textContent = sug;
  if (aba === 'fala') {
    $('#fala').innerHTML = (s.pedido ? `<div class="ped">Você: ${esc(s.pedido)}</div>` : '') + md(s.claude || '(ainda sem fala do Claude)');
  } else if (s.id) {
    const r = await get('/api/tela/' + s.id); if (!r.ok) return;
    const pre = $('#tela'), fim = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
    pre.textContent = (await r.json()).tela;
    if (fim) pre.scrollTop = pre.scrollHeight;
  }
}
$('#abas').onclick = e => { const a = e.target.closest('a'); if (!a) return; aba = a.dataset.aba; desenharSessao(); };

async function enviar(corpo) {
  if (!atual || !atual.id) return;
  const r = await post('/api/enviar', {id: atual.id, ...corpo});
  if (!r.ok) { const o = await r.json().catch(() => ({})); alert(o.erro || 'Não enviou'); return false; }
  setTimeout(carregar, 800); return true;
}
// responder por VOZ — ditado do próprio Chrome (pt-BR). O texto cai na caixa para conferir antes de enviar.
// Toque no 🎤 para falar; toque de novo (ou pare de falar) para terminar. Pode ditar várias vezes: vai somando.
const Reconhecer = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null;
function pararVoz() { if (rec) { try { rec.stop(); } catch (e) {} } }
if (Reconhecer) {
  $('#bt-voz').hidden = false;
  $('#bt-voz').onclick = () => {
    if (rec) return pararVoz();
    const caixa = $('#texto'), base = caixa.value.replace(/\s+$/, ''), finais = [];
    rec = new Reconhecer(); rec.lang = 'pt-BR'; rec.continuous = true; rec.interimResults = true;
    const msg = t => { $('#voz-msg').textContent = t; $('#voz-msg').hidden = !t; };
    rec.onstart = () => { $('#bt-voz').classList.add('ouvindo'); msg('Ouvindo… toque no 🎤 para terminar.'); };
    rec.onresult = e => {
      let parcial = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        if (e.results[i].isFinal) finais[i] = e.results[i][0].transcript.trim(); else parcial += e.results[i][0].transcript;
      }
      const dito = [...finais.filter(Boolean), parcial.trim()].filter(Boolean).join(' ');
      caixa.value = (base ? base + (base.endsWith('\n') ? '' : ' ') : '') + dito;
      caixa.scrollTop = caixa.scrollHeight;
    };
    rec.onerror = e => msg(e.error === 'not-allowed' ? 'Microfone bloqueado: libere em Configurações do site no Chrome.'
      : e.error === 'no-speech' ? 'Não ouvi nada. Toque no 🎤 e fale.' : 'Erro no ditado: ' + e.error);
    rec.onend = () => { $('#bt-voz').classList.remove('ouvindo'); rec = null;
      if ($('#voz-msg').textContent.startsWith('Ouvindo')) msg(''); };
    rec.start();
  };
}

$('#bt-enviar').onclick = async () => {
  pararVoz();
  const t = $('#texto').value.trim(); if (!t) return;
  $('#bt-enviar').disabled = true;
  if (await enviar({texto: t})) $('#texto').value = '';
  $('#bt-enviar').disabled = false;
};
$('#teclas').onclick = e => { const b = e.target.closest('button'); if (b) enviar({tecla: b.dataset.t}); };

inicio();

// service worker (para o Chrome deixar "Instalar app"); se o servidor ainda não tem a rota, nada acontece
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

// avisos pelo próprio app (push do Chrome), com nome e ícone do Orkestra. A faixa aparece na lista enquanto o
// celular não estiver assinado; depois some. Servidor antigo (sem /api/push) = faixa escondida, avisos seguem no ntfy.
const PUSH_OK = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
let pushChave = null;
async function estadoPush() {
  if (!PUSH_OK) return;
  try {
    if (!pushChave) { const r = await get('/api/push/chave'); if (!r.ok) return; pushChave = (await r.json()).chave; }
    if (!pushChave) return;
    const reg = await navigator.serviceWorker.ready, a = await reg.pushManager.getSubscription();
    if (a && Notification.permission === 'granted') {
      $('#push-faixa').hidden = true;
      post('/api/push/assinar', {assinatura: a.toJSON(), nome: /Android/i.test(navigator.userAgent) ? 'Celular Android' : 'Celular'});
      return;
    }
    $('#push-faixa').hidden = false;
    if (Notification.permission === 'denied') {
      $('#push-msg').textContent = 'Avisos bloqueados neste celular. Libere em ⋮ → Informações do app → Notificações e abra o app de novo.';
      $('#bt-push').hidden = true;
    }
  } catch (e) { /* sem push: os avisos seguem pelo ntfy */ }
}
$('#bt-push').onclick = async () => {
  $('#bt-push').disabled = true;
  try {
    if (await Notification.requestPermission() !== 'granted') throw new Error('Permissão de notificação negada.');
    const reg = await navigator.serviceWorker.ready;
    const a = await reg.pushManager.getSubscription() || await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: b2buf(pushChave)});
    const r = await post('/api/push/assinar', {assinatura: a.toJSON(), nome: /Android/i.test(navigator.userAgent) ? 'Celular Android' : 'Celular'});
    if (!r.ok) throw new Error('O computador não guardou a assinatura.');
    $('#push-msg').textContent = 'Avisos ativados! Mandando um aviso de teste…'; $('#bt-push').hidden = true;
    const t = await post('/api/push/teste');
    $('#push-msg').textContent = t.ok && (await t.json()).ok ? 'Pronto: o aviso de teste deve chegar em segundos.' : 'Ativado, mas o teste não saiu. Avise o Claude.';
    setTimeout(() => { $('#push-faixa').hidden = true; }, 8000);
  } catch (e) {
    $('#push-msg').textContent = e.message || String(e);
  } finally { $('#bt-push').disabled = false; }
};

// ================================================================== áreas do celular
// Menu: Sessões | Reunião | Resumo. Reunião grava o microfone do celular e manda ao computador em pedaços de ~10 s;
// Resumo é só leitura (mesmos dados do painel do computador).
let vistaTimer = null;
function irPara(v) {
  clearInterval(vistaTimer); vistaTimer = null;
  mostrar(v);
  if (v === 'v-lista') desenharLista();
  else if (v === 'v-reuniao') { reuCarregar(); vistaTimer = setInterval(reuCarregar, 10000); }
  else if (v === 'v-resumo') carregarResumo();
}
$('#menu').onclick = e => { const a = e.target.closest('a'); if (a) irPara(a.dataset.v); };
$('#bt-ir-reu').onclick = () => irPara('v-reuniao');
$('#rec-faixa').onclick = () => { if (!$('#menu').hidden) irPara('v-reuniao'); };

const mmss = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : String(m).padStart(2, '0')) + ':' + String(x).padStart(2, '0'); };
const dois = n => String(n).padStart(2, '0');
const isoLocal = d => `${d.getFullYear()}-${dois(d.getMonth() + 1)}-${dois(d.getDate())}T${dois(d.getHours())}:${dois(d.getMinutes())}:${dois(d.getSeconds())}`;
const diaHora = iso => { if (!iso) return ''; const d = new Date(iso); return isNaN(d) ? iso : `${dois(d.getDate())}/${dois(d.getMonth() + 1)} ${dois(d.getHours())}:${dois(d.getMinutes())}`; };

// ------------------------------------------------------------------ reunião: estado (localStorage) e fila (IndexedDB)
// Estado da gravação em andamento: {id, projeto, titulo, inicio, seg, contagem: {seg: nº de pedaços}, acumulado, desde, ultimo}.
// A fila guarda, em ordem, o que ainda não chegou no computador: iniciar → pedaços → parar. Só sai da fila o que o
// computador aceitou; sem rede, tenta de novo a cada 5 s, quando a internet volta e quando o app abre.
const REU_CHAVE = 'orq_reuniao';
const REU = {rec: null, stream: null, lock: null, parando: false, cadeia: Promise.resolve(), enviando: false, tick: null,
  projetos: null, ultimoProj: localStorage.getItem('orq_reu_proj') || 'Geral', envioTimer: null, enviados: 0};
const reuEst = () => { try { return JSON.parse(localStorage.getItem(REU_CHAVE) || 'null'); } catch (e) { return null; } };
const reuSalvar = e => e ? localStorage.setItem(REU_CHAVE, JSON.stringify(e)) : localStorage.removeItem(REU_CHAVE);
const reuSegundos = e => (e.acumulado || 0) + (e.desde ? (Date.now() - e.desde) / 1000 : 0);
const reuErro = t => { $('#reu-erro').textContent = t || ''; };

let _db = null;
function reuDb() {
  if (_db) return Promise.resolve(_db);
  return new Promise((ok, falha) => {
    const r = indexedDB.open('orkestra', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('fila', {keyPath: 'n', autoIncrement: true});
    r.onsuccess = () => { _db = r.result; ok(_db); };
    r.onerror = () => falha(r.error);
  });
}
async function filaOp(modo, f) {
  const db = await reuDb();
  return new Promise((ok, falha) => {
    const tx = db.transaction('fila', modo); let res;
    const q = f(tx.objectStore('fila')); if (q) q.onsuccess = () => { res = q.result; };
    tx.oncomplete = () => ok(res); tx.onerror = tx.onabort = () => falha(tx.error);
  });
}
// Põe na fila na ordem em que as coisas acontecem (a cadeia garante que o "parar" entra depois do último pedaço)
function filaPor(item) {
  REU.cadeia = REU.cadeia.then(() => filaOp('readwrite', st => st.add(item)))
    .catch(e => reuErro('Não consegui guardar o áudio no celular: ' + (e && e.message || e)))
    .then(() => { reuEnviar(); });
  return REU.cadeia;
}

async function reuMandar(it) {
  const extra = {id: it.id, projeto: it.projeto, titulo: it.titulo, inicio: it.inicio};
  if (it.tipo === 'iniciar') return post('/api/reuniao/iniciar', extra);
  if (it.tipo === 'parar') return post('/api/reuniao/parar', {id: it.id, contagem: it.contagem, duracao_s: it.duracao_s});
  return fetch(`/api/reuniao/pedaco?id=${encodeURIComponent(it.id)}&seg=${it.seg}&seq=${it.seq}`, {method: 'POST',
    credentials: 'same-origin', headers: {'X-MC': '1', 'Content-Type': it.blob.type || 'application/octet-stream'}, body: it.blob});
}
async function reuEnviar() {
  if (REU.enviando) return;
  REU.enviando = true;
  try {
    for (;;) {
      const it = ((await filaOp('readonly', st => st.getAll(null, 1))) || [])[0];
      if (!it) break;
      let r = null;
      try { r = await reuMandar(it); } catch (e) { r = null; }
      if (r && r.status === 410 && it.tipo !== 'iniciar') {   // o computador não conhece a gravação: manda o início de novo
        try { const r2 = await reuMandar({...it, tipo: 'iniciar'}); if (r2.ok) continue; } catch (e) { /* sem rede */ }
        break;
      }
      if (r && r.status === 401) { reuFilaMsg('Entre de novo com a digital para enviar o áudio guardado.'); return; }
      if (!r || r.status >= 500 || r.status === 403 || r.status === 404 || r.status === 408 || r.status === 429) break;   // tenta depois
      if (!r.ok) reuErro('O computador recusou uma parte da gravação (' + r.status + ').');   // erro definitivo: não trava a fila
      await filaOp('readwrite', st => st.delete(it.n));
      REU.enviados++;
      if (it.tipo === 'parar') setTimeout(reuCarregar, 1500);
    }
  } catch (e) {
    reuErro('Fila de envio: ' + (e && e.message || e));
  } finally { REU.enviando = false; reuFilaMsg(); }
}
async function reuFilaMsg(txt) {
  let n = 0;
  try { n = await filaOp('readonly', st => st.count()); } catch (e) { /* sem IndexedDB */ }
  const el = $('#reu-fila');
  el.classList.toggle('pend', n > 0 || !!txt);
  el.textContent = txt || (n ? `⏳ ${n} parte(s) guardada(s) neste celular esperando envio ao computador…`
    : REU.enviados ? '✓ Tudo enviado ao computador.' : '');
}

// ------------------------------------------------------------------ reunião: gravar
async function reuSegurarTela() {
  try {
    if ('wakeLock' in navigator && !REU.lock) {
      REU.lock = await navigator.wakeLock.request('screen');
      REU.lock.addEventListener('release', () => { REU.lock = null; });
    }
  } catch (e) { /* sem Wake Lock: fica o aviso para não bloquear */ }
}
function reuSoltarTela() { if (REU.lock) { REU.lock.release().catch(() => {}); REU.lock = null; } }

// Abre o microfone e começa um segmento (cada segmento é um arquivo .webm completo; pedaços em ordem dentro dele)
async function reuGravarSegmento(e, antes) {
  const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: true}});
  const mime = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/webm'].find(t => MediaRecorder.isTypeSupported(t)) || '';
  let rec;
  try { rec = new MediaRecorder(stream, mime ? {mimeType: mime, audioBitsPerSecond: 32000} : {audioBitsPerSecond: 32000}); }
  catch (x) { stream.getTracks().forEach(t => t.stop()); throw x; }
  const seg = e.seg;
  rec.ondataavailable = ev => {
    if (!ev.data || !ev.data.size) return;
    const est = reuEst(); if (!est || est.id !== e.id) return;
    const seq = (est.contagem[seg] || 0); est.contagem[seg] = seq + 1; est.ultimo = Date.now(); reuSalvar(est);
    filaPor({tipo: 'pedaco', id: est.id, seg, seq, blob: ev.data, projeto: est.projeto, titulo: est.titulo, inicio: est.inicio});
  };
  rec.onstop = () => {
    stream.getTracks().forEach(t => t.stop());
    if (REU.rec === rec) { REU.rec = null; REU.stream = null; }
    const est = reuEst();
    if (est && est.id === e.id) { est.acumulado = reuSegundos(est); est.desde = null; reuSalvar(est); }
    if (REU.parando) reuFinalizar();
    else if (est) reuErro('A gravação parou sozinha (outro app pegou o microfone ou o celular bloqueou). O que já foi gravado está guardado.');
    reuDesenhar();
  };
  if (antes) antes();
  e.desde = Date.now(); reuSalvar(e);
  REU.rec = rec; REU.stream = stream;
  rec.start(10000);   // pedaço de 10 s: se o app for fechado à força, perde no máximo ~10 s
  reuSegurarTela(); reuDesenhar();
}

$('#bt-reu-iniciar').onclick = async () => {
  reuErro('');
  if (reuEst()) return reuDesenhar();
  if (!window.MediaRecorder || !navigator.mediaDevices) return reuErro('Este navegador não consegue gravar áudio.');
  const projeto = $('#reu-proj').value || 'Geral', titulo = $('#reu-tit').value.trim().slice(0, 80);
  const id = 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  const e = {id, projeto, titulo, inicio: isoLocal(new Date()), seg: 0, contagem: {}, acumulado: 0, desde: null, ultimo: null};
  localStorage.setItem('orq_reu_proj', projeto); REU.ultimoProj = projeto;
  $('#bt-reu-iniciar').disabled = true;
  try {
    // só entra na fila depois que o microfone abriu (senão ficaria uma reunião vazia no computador)
    await reuGravarSegmento(e, () => { reuSalvar(e); filaPor({tipo: 'iniciar', id, projeto, titulo, inicio: e.inicio}); });
    $('#reu-tit').value = '';
  } catch (x) {
    reuSalvar(null);
    reuErro(x.name === 'NotAllowedError' ? 'Microfone bloqueado: libere em ⋮ → Configurações do site → Microfone.'
      : 'Não consegui abrir o microfone: ' + (x.message || x));
  } finally { $('#bt-reu-iniciar').disabled = false; reuDesenhar(); }
};

$('#bt-reu-parar').onclick = () => {
  if (!reuEst()) return;
  if (!confirm('Parar a gravação e enviar para o computador transcrever?')) return;
  REU.parando = true;
  if (REU.rec && REU.rec.state !== 'inactive') REU.rec.stop();   // o onstop guarda o último pedaço e finaliza
  else reuFinalizar();
};
$('#bt-reu-encerrar').onclick = () => { if (confirm('Encerrar e enviar o que já foi gravado?')) { REU.parando = true; reuFinalizar(); } };
$('#bt-reu-continuar').onclick = async () => {
  const e = reuEst(); if (!e) return;
  reuErro(''); e.seg = (e.seg || 0) + 1;
  try { await reuGravarSegmento(e); }
  catch (x) { reuErro(x.name === 'NotAllowedError' ? 'Microfone bloqueado: libere em ⋮ → Configurações do site → Microfone.'
    : 'Não consegui abrir o microfone: ' + (x.message || x)); }
};

function reuFinalizar() {
  const e = reuEst(); REU.parando = false;
  if (!e) return;
  filaPor({tipo: 'parar', id: e.id, contagem: e.contagem, duracao_s: Math.round(reuSegundos(e)), projeto: e.projeto, titulo: e.titulo, inicio: e.inicio});
  reuSalvar(null); reuSoltarTela(); reuErro('');
  reuDesenhar();
}

function reuDesenhar() {
  const e = reuEst(), gravando = !!(e && REU.rec && REU.rec.state === 'recording');
  $('#reu-novo').hidden = !!e; $('#reu-gravando').hidden = !gravando; $('#reu-pendente').hidden = !e || gravando || REU.parando;
  $('#rec-faixa').hidden = !e;
  if (e) {
    $('#rec-proj').textContent = ' · ' + e.projeto + (e.titulo ? ' — ' + e.titulo : '');
    $('#reu-qual').textContent = e.projeto + (e.titulo ? ' — ' + e.titulo : '');
    $('#rec-faixa').firstChild.nextSibling.textContent = gravando ? ' Gravando reunião · ' : ' Gravação interrompida · ';
  }
  const cron = () => { const x = reuEst(); if (!x) return; const t = mmss(reuSegundos(x)); $('#reu-cron').textContent = t; $('#rec-cron').textContent = t; };
  cron();
  if (gravando && !REU.tick) REU.tick = setInterval(cron, 1000);
  if (!gravando && REU.tick) { clearInterval(REU.tick); REU.tick = null; }
}

// Ao sair da tela (bloqueio, trocar de app): manda o que já foi gravado para a fila, para não perder nada
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') { if (REU.rec && REU.rec.state === 'recording') { try { REU.rec.requestData(); } catch (e) { /* ok */ } } }
  else { if (REU.rec) reuSegurarTela(); reuDesenhar(); reuEnviar(); }
});
window.addEventListener('pagehide', () => { if (REU.rec && REU.rec.state === 'recording') { try { REU.rec.requestData(); } catch (e) { /* ok */ } } });
window.addEventListener('online', () => reuEnviar());

function reuAoEntrar() {
  const e = reuEst();
  if (e && !REU.rec && e.desde) {   // o app fechou no meio: conta o tempo até o último pedaço guardado
    e.acumulado = (e.acumulado || 0) + Math.max(0, ((e.ultimo || e.desde) - e.desde) / 1000); e.desde = null; reuSalvar(e);
  }
  reuDesenhar(); reuEnviar();
  if (!REU.envioTimer) REU.envioTimer = setInterval(reuEnviar, 5000);
  if (e && !REU.rec) irPara('v-reuniao');
}

// ------------------------------------------------------------------ reunião: projetos e últimas reuniões (do computador)
const REU_ESTADO = {pronta: ['ok', '✓ Transcrição pronta'], 'na fila': ['ama', 'Na fila para transcrever'], processando: ['ama', 'Processando'],
  gravando: ['verm', '● Gravando'], 'só áudio': ['ama', 'Só o áudio (sem transcrição)'], erro: ['verm', '✕ Erro']};
async function reuCarregar() {
  let d;
  try { const r = await get('/api/reuniao'); if (r.status === 401) return inicio(); if (!r.ok) throw new Error(r.status); d = await r.json(); }
  catch (e) { $('#reu-lista').innerHTML = '<div class="fra mini">Não consegui falar com o computador agora.</div>'; return; }
  const sel = $('#reu-proj'), nomes = (d.projetos || []).map(p => p.nome);
  if (JSON.stringify(nomes) !== JSON.stringify(REU.projetos)) {
    REU.projetos = nomes;
    sel.innerHTML = (d.projetos || []).map(p => `<option>${esc(p.nome)}</option>`).join('');
    sel.value = nomes.includes(REU.ultimoProj) ? REU.ultimoProj : 'Geral';
  }
  const pc = d.pc_gravando ? '<div class="ri"><div class="t verm">● O computador está gravando uma reunião agora.</div></div>' : '';
  const l = d.recentes || [];
  $('#reu-lista').innerHTML = pc + (l.length ? l.map(i => {
    const [cls, txt] = REU_ESTADO[i.estado] || ['fra', i.estado];
    const det = i.estado === 'processando' && i.etapa ? ' — ' + i.etapa : i.estado === 'erro' && i.erro ? ': ' + i.erro : '';
    return `<div class="ri"><div class="t">${esc(i.titulo || 'Reunião')}</div>
      <div class="d">${esc(diaHora(i.inicio))} · ${esc(i.projeto)} · ${i.origem === 'celular' ? 'celular' : 'computador'}${i.duracao_s ? ' · ' + mmss(i.duracao_s) : ''}</div>
      <div class="d"><span class="${cls}">${esc(txt + det)}</span>${i.estado === 'pronta' ? ' · a transcrição está na pasta Reuniões do projeto' : ''}</div>
      ${(i.avisos || []).map(a => `<div class="d ama">! ${esc(a)}</div>`).join('')}</div>`;
  }).join('') : '<div class="fra mini">Nenhuma reunião gravada ainda.</div>');
}

// ------------------------------------------------------------------ Resumo das tarefas (projetos por grupo, lembretes, tarefas do Windows)
let RESC = null;
const quandoT = iso => !iso ? '' : iso < '2000' ? 'nunca rodou' : `${iso.slice(8, 10)}/${iso.slice(5, 7)} ${iso.slice(11, 16)}`;
const verPess = () => localStorage.getItem('orq_pessoais') === '1';
async function carregarResumo() {
  if (!RESC) $('#v-resumo').innerHTML = '<div class="fra">Carregando o resumo…</div>';
  try {
    const r = await get('/api/resumo');
    if (r.status === 401) return inicio();
    RESC = r.ok ? await r.json() : {erro: 'O computador ainda não tem o resumo para o celular (religue o servidor).'};
  } catch (e) { RESC = {erro: 'Não consegui falar com o computador agora.'}; }
  if (!$('#v-resumo').hidden) desenharResumo();
}
function desenharResumo() {
  const d = RESC || {}, vp = verPess();
  if (d.erro) { $('#v-resumo').innerHTML = `<div class="verm">✕ ${esc(d.erro)}</div>`; return; }
  const dia = t => t ? new Date(t * 1000).toLocaleDateString('pt-BR', {day: '2-digit', month: '2-digit'}) : '';
  const abertos = ['Em execução', 'Aguardando terceiros'];
  const grupos = (d.grupos || []).map(g => {
    const ps = g.projetos.filter(p => vp || !p.pessoal);
    if (!ps.length) return '';
    return `<details class="rg"${abertos.includes(g.nome) ? ' open' : ''}><summary>${esc(g.nome)} · ${ps.length}</summary>
      ${ps.map(p => `<div class="rp">${esc(p.nome)}${p.ultima ? ` <span class="fra mini">· mexido ${dia(p.ultima)}</span>` : ''}
        ${p.resumo && p.resumo[0] ? `<div class="d">${esc(p.resumo[0])}</div>` : ''}</div>`).join('')}</details>`;
  }).join('');
  const lemb = (d.lembretes || []).filter(l => vp || !l.pessoal);
  const tar = d.tarefas || [], falhas = tar.filter(t => !t.ok);
  $('#v-resumo').innerHTML = `<div class="dtopo"><label class="chk"><input type="checkbox" id="res-pess"${vp ? ' checked' : ''}> Mostrar pessoais</label>
      <span class="fra"></span><button class="bt" id="res-atual">Atualizar</button></div>
    <div class="sec">PROJETOS POR GRUPO</div>${grupos || '<div class="fra mini">Nenhum projeto.</div>'}
    <div class="sec">LEMBRETES · ${lemb.length}</div>
    ${lemb.length ? lemb.map(l => `<div class="rl">${l.projeto ? `<b>${esc(l.projeto)}</b> — ` : ''}${esc(l.texto)}</div>`).join('') : '<div class="fra mini">Nenhum lembrete.</div>'}
    <div class="sec">TAREFAS AGENDADAS DO WINDOWS · ${tar.length}</div>
    ${falhas.length ? `<div class="verm mini">✕ ${falhas.length} com problema no último resultado</div>` : tar.length ? '<div class="ok mini">✓ Todas rodaram bem</div>' : ''}
    ${tar.map(t => `<div class="rt"><span class="${t.ok ? 'ok' : 'verm'}">${t.ok ? '✓' : '✕'}</span><span class="n">${esc(t.nome)}</span>
      <span class="fra">${esc(quandoT(t.ultima))}${t.ok ? '' : ' · ' + esc(t.resultado)}</span></div>`).join('')}`;
  $('#res-pess').onchange = ev => { localStorage.setItem('orq_pessoais', ev.target.checked ? '1' : '0'); desenharResumo(); };
  $('#res-atual').onclick = ev => { ev.target.disabled = true; ev.target.textContent = 'Atualizando…'; carregarResumo(); };
}
