self.addEventListener('push',event=>{let data={title:'JAMES BUSINESS',body:'Ou gen yon nouvo alèt.',url:'/admin#koman'};try{if(event.data)data={...data,...event.data.json()};}catch(e){}event.waitUntil(self.registration.showNotification(data.title,{body:data.body,icon:'/static/james-business-icon.svg',badge:'/static/james-business-icon.svg',tag:'james-business-alert',renotify:true,vibrate:[250,100,250],data:{url:data.url||'/admin#koman'}}));});
self.addEventListener('notificationclick',event=>{event.notification.close();const target=new URL(event.notification.data?.url||'/admin#koman',self.location.origin).href;event.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(list=>{for(const client of list){if(new URL(client.url).origin===self.location.origin){client.focus();return client.navigate(target);}}return clients.openWindow(target);}));});

// Pass-through fetch handler: bay Chrome yon fetch handler san chanje repons sit la.
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const requestUrl = new URL(event.request.url);
  if (requestUrl.origin !== self.location.origin) return;
  event.respondWith(fetch(event.request));
});
