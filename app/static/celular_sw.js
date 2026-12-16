// Orkestra — service worker do app do celular. Não guarda nada em cache (as sessões são ao vivo):
// só existe para o Chrome aceitar "Instalar app" e para mostrar um aviso claro quando não há conexão.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;   // API e arquivos: direto da rede, como sempre
  e.respondWith(fetch(e.request).catch(() => new Response(
    '<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<body style="background:#000;color:#e6e6e6;font:15px monospace;padding:30px;text-align:center">' +
    '<h2 style="color:#d77757">✻ Orkestra</h2><p>Sem conexão com a internet.</p><p>Tente de novo em instantes.</p></body>',
    {headers: {'Content-Type': 'text/html; charset=utf-8'}})));
});

// avisos pelo próprio app (push do Chrome). O computador manda {titulo, texto, url, tag}; o aviso sai com o
// nome e o ícone do Orkestra. Tocar no aviso abre (ou traz para frente) o app já na sessão que espera você.
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = {texto: e.data ? e.data.text() : ''}; }
  e.waitUntil(self.registration.showNotification(d.titulo || 'Orkestra', {
    body: d.texto || 'Uma sessão espera você.', icon: '/static/icone-192.png', badge: '/static/icone-badge.png',
    tag: d.tag || 'orkestra', renotify: true, vibrate: [200, 100, 200], data: {url: d.url || '/'}}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || '/', self.location.origin);
  if (url.origin !== self.location.origin) url.href = self.location.origin + '/';
  e.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(abertas => {
    for (const c of abertas) if (new URL(c.url).origin === url.origin && 'focus' in c) return c.navigate(url.href).then(w => (w || c).focus());
    return self.clients.openWindow(url.href);
  }));
});
