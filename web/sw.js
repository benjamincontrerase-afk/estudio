// Solo para las notificaciones. No guarda nada: la app siempre se pide al PC.
self.addEventListener('install',()=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('push',e=>{let d={};try{d=e.data.json()}catch{}
  e.waitUntil(self.registration.showNotification(d.titulo||'Estudio',{body:d.texto||'',icon:'/icono.png',data:{ir:d.ir||'',cuenta:d.cuenta||''}}))});
self.addEventListener('notificationclick',e=>{e.notification.close();const d=e.notification.data||{};
  e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(async cs=>{const c=cs[0];if(c){await c.focus();c.postMessage(d)}else await self.clients.openWindow(`/?ir=${encodeURIComponent(d.ir)}&cuenta=${encodeURIComponent(d.cuenta)}`)}))});
