const api=typeof browser!=='undefined'?browser:chrome;
const $=id=>document.getElementById(id);
const keys=['heading','hint','load','all','none','send','warning','confirm','empty','permission','readError','ready','count','limit','connect','error','success','folder','busy','file','modeLabel','append','replace','workflowBusy','pending','updateRequired','total'];
const langs={
 en:['Import mods from bookmarks','Choose folders or individual Nexus Mods bookmarks. Expand folders to see nested lists.','Read / refresh bookmarks','Select all','Clear selection','Send selected mods','Add to the current list or replace it. Imports are blocked during active downloads or scans. Downloads start only in the desktop app.','Replace the current mod list? Download history and files will be kept.','No Nexus Mods bookmarks found.','Bookmark access not granted. Click Read bookmarks to try again.','Could not read bookmarks. Reload the extension and retry.','Choose mods to import.','Selected unique mods: ','Select up to 1000 unique mods and 512 KiB per import.','Open Nexus Tab Installer and connect the extension first.','Import failed. Check the connection and retry.','Mods sent to Nexus Tab Installer: ','Bookmarks','Sending…','File','Import mode','Add to list','Replace list','A scan or download is running. Your selection is kept; try again when it finishes.','The app is processing the import. Check the list before trying again.','Connect or update Nexus Tab Installer and reload the extension.',' · Total in list: '],
 ru:['Импорт модов из закладок','Выберите папки или отдельные закладки Nexus Mods. Раскройте папку, чтобы увидеть вложенные списки.','Прочитать / обновить закладки','Выбрать всё','Снять выбор','Передать выбранные моды','Добавьте моды к текущему списку или замените его. Во время загрузки или поиска импорт недоступен. Скачивание запускается только в программе.','Заменить текущий список модов? История и скачанные файлы сохранятся.','Закладки Nexus Mods не найдены.','Доступ к закладкам не предоставлен. Нажмите кнопку чтения для повторной попытки.','Не удалось прочитать закладки. Перезагрузите расширение и повторите попытку.','Выберите моды для импорта.','Выбрано уникальных модов: ','За один импорт — до 1000 уникальных модов и 512 КиБ данных.','Откройте Nexus Tab Installer и сначала подключите расширение.','Импорт не удался. Проверьте подключение и повторите попытку.','Модов передано в Nexus Tab Installer: ','Закладки','Передача…','Файл','Режим импорта','Добавить в список','Заменить список','Идёт поиск или загрузка. Выбор сохранён; повторите импорт после завершения.','Программа обрабатывает импорт. Проверьте список перед повторной попыткой.','Подключите или обновите Nexus Tab Installer и перезагрузите расширение.',' · Всего в списке: '],
 uk:['Імпорт модів із закладок','Виберіть папки або окремі закладки Nexus Mods. Розгорніть папку, щоб побачити вкладені списки.','Прочитати / оновити закладки','Вибрати все','Зняти вибір','Передати вибрані моди','Додайте моди до поточного списку або замініть його. Під час завантаження чи пошуку імпорт недоступний. Завантаження запускається лише у програмі.','Замінити поточний список модів? Історія та завантажені файли збережуться.','Закладки Nexus Mods не знайдено.','Доступ до закладок не надано. Натисніть кнопку читання для повторної спроби.','Не вдалося прочитати закладки. Перезавантажте розширення та спробуйте знову.','Виберіть моди для імпорту.','Вибрано унікальних модів: ','За один імпорт — до 1000 унікальних модів і 512 КіБ даних.','Відкрийте Nexus Tab Installer і спочатку підключіть розширення.','Імпорт не вдався. Перевірте підключення та спробуйте знову.','Модів передано в Nexus Tab Installer: ','Закладки','Передавання…','Файл','Режим імпорту','Додати до списку','Замінити список','Триває пошук або завантаження. Вибір збережено; повторіть імпорт після завершення.','Програма обробляє імпорт. Перевірте список перед повторною спробою.','Підключіть або оновіть Nexus Tab Installer і перезавантажте розширення.',' · Усього у списку: ']
};
const words=Object.fromEntries(Object.entries(langs).map(([k,v])=>[k,Object.fromEntries(keys.map((key,i)=>[key,v[i]]))]));
const receiptWords={en:{receipt:' — Open My mods in the app, check the selected count, then click Download selected.',replace:'Use only these mods (replace list)',append:'Add to existing list'},ru:{receipt:' — Список в «Мои моды». Проверьте галочки и нажмите «Скачать выбранные».',replace:'Только эти моды (заменить список)',append:'Добавить к существующему списку'},uk:{receipt:' — Список у «Мої моди». Перевірте позначки та натисніть «Завантажити вибрані».',replace:'Лише ці моди (замінити список)',append:'Додати до наявного списку'}};
for(const [lang,extra] of Object.entries(receiptWords))Object.assign(words[lang],extra);
const searchWords={
 en:{openHtml:'Open bookmarks HTML',search:'Search by folder, mod, game or ID',visibleAll:'Select results',clearAll:'Clear all selection',matches:'Matching bookmarks: ',hidden:' · Selected outside search: ',browserSource:'Source: browser bookmarks',htmlSource:'Source: HTML file — ',noMatches:'No matches. Try another search.',switchSource:'Switch source and clear the current bookmark selection?',htmlTooLarge:'HTML file exceeds 10 MiB or the supported tree size.',htmlError:'Could not read the bookmark HTML file. Export bookmarks in Netscape HTML format.',searchHint:'Search only changes the view; hidden selections are still imported.'},
 ru:{openHtml:'Открыть HTML закладок',search:'Поиск по папке, моду, игре или ID',visibleAll:'Выбрать результаты',clearAll:'Снять весь выбор',matches:'Найдено закладок: ',hidden:' · Выбрано вне поиска: ',browserSource:'Источник: закладки браузера',htmlSource:'Источник: HTML-файл — ',noMatches:'Совпадений нет. Измените запрос.',switchSource:'Сменить источник и сбросить текущий выбор закладок?',htmlTooLarge:'HTML-файл превышает 10 МиБ или допустимый размер дерева.',htmlError:'Не удалось прочитать HTML-файл закладок. Экспортируйте закладки в формате Netscape HTML.',searchHint:'Поиск меняет только отображение; скрытые выбранные закладки тоже импортируются.'},
 uk:{openHtml:'Відкрити HTML закладок',search:'Пошук за папкою, модом, грою або ID',visibleAll:'Вибрати результати',clearAll:'Зняти весь вибір',matches:'Знайдено закладок: ',hidden:' · Вибрано поза пошуком: ',browserSource:'Джерело: закладки браузера',htmlSource:'Джерело: HTML-файл — ',noMatches:'Збігів немає. Змініть запит.',switchSource:'Змінити джерело та скинути поточний вибір закладок?',htmlTooLarge:'HTML-файл перевищує 10 МіБ або допустимий розмір дерева.',htmlError:'Не вдалося прочитати HTML-файл закладок. Експортуйте закладки у форматі Netscape HTML.',searchHint:'Пошук змінює лише відображення; приховані вибрані закладки також імпортуються.'}
};
for(const [lang,extra] of Object.entries(searchWords))Object.assign(words[lang],extra);
words.en.treeTooLarge='Bookmark tree exceeds 50,000 entries or 64 nested folders. Export a smaller selection as HTML.';
words.ru.treeTooLarge='Дерево закладок превышает 50 000 записей или 64 уровня вложенности. Экспортируйте меньшую подборку в HTML.';
words.uk.treeTooLarge='Дерево закладок перевищує 50 000 записів або 64 рівні вкладеності. Експортуйте меншу добірку в HTML.';
let t=words[(navigator.language||'').slice(0,2)]||words.en;
let nodes=[],visibleNodes=[],selected=new Set(),controls=[],busy=false,source='',filename='';
let expanded=new Set(),visibleIds=new Set();
function localize(){
  for(const id of ['heading','hint','load','send','warning','modeLabel','append','replace','openHtml'])$(id).textContent=t[id];
  $('search').placeholder=t.search;$('search').setAttribute('aria-label',t.search);
  $('search').title=t.searchHint;$('none').textContent=t.clearAll;update();
}
function setStatus(message,tone='info'){$('status').textContent=message;$('status').dataset.tone=tone;}
function update(){
  for(const {box,ids} of controls){
    const n=ids.filter(id=>selected.has(id)).length;
    box.checked=n===ids.length;box.indeterminate=n>0&&n<ids.length;box.disabled=busy;
  }
  const tabs=BookmarkTree.payload(nodes,selected), n=tabs.length;
  const tooLarge=n>1000||new TextEncoder().encode(JSON.stringify({tabs,mode:$('mode').value})).length>512*1024;
  $('count').textContent=t.count+n+(tooLarge?' — '+t.limit:'');
  $('send').disabled=busy||!n||tooLarge;$('mode').disabled=busy;
  const filtering=!!$('search').value.trim();
  $('all').textContent=filtering?t.visibleAll:t.all;
  $('all').disabled=busy||!visibleIds.size;$('none').disabled=busy||!selected.size;$('load').disabled=busy;
  $('openHtml').disabled=busy;$('search').disabled=busy||!nodes.length;
  $('source').textContent=source==='browser'?t.browserSource:source==='html'?t.htmlSource+filename:'';
  const hidden=[...selected].filter(id=>!visibleIds.has(id)).length;
  $('matches').textContent=filtering?t.matches+visibleIds.size+t.hidden+hidden+'. '+t.searchHint:'';
}
function toggle(ids,checked){for(const id of ids)checked?selected.add(id):selected.delete(id);update();}
function render(node,parent){
  const folder=!!node.children;
  const ids=BookmarkTree.leaves([node]).map(n=>n.id);
  const label=document.createElement('label');
  const box=document.createElement('input');box.type='checkbox';
  label.append(box,document.createTextNode(node.title||t.folder));
  label.addEventListener('click',e=>e.stopPropagation());
  box.addEventListener('change',()=>toggle(ids,box.checked));controls.push({box,ids});
  const meta=document.createElement('span');meta.className='meta';
  if(folder){
    const details=document.createElement('details'),summary=document.createElement('summary');
    meta.textContent='('+ids.length+')';summary.append(label,meta);details.append(summary);parent.append(details);
    // Collapsed folders keep their selection without creating every descendant DOM node.
    let materialized=false;
    function reveal(){
      if(materialized)return;
      materialized=true;
      for(const child of node.children)render(child,details);
    }
    details.open=!!$('search').value.trim()||expanded.has(node.id)||!node.title;
    if(details.open)reveal();
    details.addEventListener('toggle',()=>{
      if(!details.isConnected)return;
      if(!$('search').value.trim()){if(details.open)expanded.add(node.id);else expanded.delete(node.id);}
      if(details.open&&!materialized){reveal();update();}
    });
  }else{
    label.className='leaf';meta.textContent=node.mod.key+(node.mod.fid?' · '+t.file+' '+node.mod.fid:'');label.append(meta);parent.append(label);
  }
}
function rebuild(){
  visibleNodes=BookmarkTree.filter(nodes,$('search').value);
  visibleIds=new Set(BookmarkTree.leaves(visibleNodes).map(n=>n.id));
  controls=[];$('tree').replaceChildren();
  for(const node of visibleNodes)render(node,$('tree'));
  if(nodes.length&&!visibleNodes.length){const p=document.createElement('p');p.textContent=t.noMatches;$('tree').append(p);}
  update();
}
function acceptSource(next,kind,name=''){
  const same=kind==='browser'&&source==='browser';
  if(!same&&selected.size&&!window.confirm(t.switchSource)){$('status').textContent=t.ready;return false;}
  if(same){
    const valid=new Map(BookmarkTree.leaves(next).map(n=>[n.id,n.mod]));
    selected=new Set(BookmarkTree.leaves(nodes).filter(n=>selected.has(n.id)&&valid.get(n.id)?.key===n.mod.key&&valid.get(n.id)?.fid===n.mod.fid).map(n=>n.id));
  }else{selected.clear();expanded.clear();$('search').value='';}
  nodes=next;source=kind;filename=name;rebuild();
  setStatus(nodes.length?t.ready:t.empty,nodes.length?'info':'warning');
  return true;
}
async function load(request){
  if(busy)return;
  busy=true;update();setStatus('');
  try{
    const allowed=request?await api.permissions.request({permissions:['bookmarks']}):await api.permissions.contains({permissions:['bookmarks']});
    if(!allowed){setStatus(t.permission,'warning');return;}
    acceptSource(BookmarkTree.prune(await api.bookmarks.getTree()),'browser');
  }catch(e){setStatus(['bookmark_size','bookmark_depth'].includes(e?.message)?t.treeTooLarge:t.readError,'error');}
  finally{busy=false;update();}
}
async function openFile(file){
  if(!file||busy)return;
  busy=true;update();setStatus('');
  try{
    if(file.size>10*1024*1024)throw Error('bookmark_size');
    const bytes=new Uint8Array(await file.arrayBuffer());
    const encoding=bytes[0]===255&&bytes[1]===254?'utf-16le':bytes[0]===254&&bytes[1]===255?'utf-16be':'utf-8';
    const next=BookmarkTree.parseHTML(new TextDecoder(encoding).decode(bytes));
    acceptSource(next,'html',file.name);
  }catch(e){$('status').textContent=['bookmark_size','bookmark_depth'].includes(e?.message)?t.htmlTooLarge:t.htmlError;}
  finally{busy=false;update();}
}
$('load').addEventListener('click',()=>load(true));
$('openHtml').addEventListener('click',()=> $('htmlFile').click());
$('htmlFile').addEventListener('change',()=>{const file=$('htmlFile').files[0];$('htmlFile').value='';openFile(file);});
$('search').addEventListener('input',rebuild);
$('all').addEventListener('click',()=>toggle([...visibleIds],true));
$('none').addEventListener('click',()=>{selected.clear();update();});
$('mode').addEventListener('change',update);
api.runtime.onMessage.addListener((msg,sender)=>{
  if(msg?.type==='bookmark-picker-mode'&&sender.id===api.runtime.id&&msg.url===location.href&&!busy&&['append','replace'].includes(msg.mode)){
    $('mode').value=msg.mode;update();
  }
});
$('send').addEventListener('click',async()=>{
  if(busy)return;
  const tabs=BookmarkTree.payload(nodes,selected);
  const mode=$('mode').value, body=JSON.stringify({tabs,mode});
  if(!tabs.length||tabs.length>1000||new TextEncoder().encode(body).length>512*1024)return;
  if(mode==='replace'&&!window.confirm(t.confirm))return;
  busy=true;update();setStatus(t.busy);
  try{
    const {authToken}=await api.storage.local.get('authToken');
    if(!authToken){setStatus(t.connect,'warning');return;}
    const r=await fetch('http://127.0.0.1:38471/bookmarks/import',{method:'POST',headers:{'Content-Type':'application/json','X-Nexus-Token':authToken},body});
    if(r.status===403){setStatus(t.updateRequired,'warning');return;}
    if(r.status===409){setStatus(t.workflowBusy,'warning');return;}
    if(r.status===202){setStatus(t.pending,'warning');return;}
    if(!r.ok)throw new Error('HTTP');
    const data=await r.json();
    if(data.mode!==mode||data.accepted!==tabs.length)throw new Error('Invalid response');
    setStatus(t.success+data.accepted+t.total+data.total+t.receipt,'success');
  }catch(_){setStatus(t.error,'error');}
  finally{busy=false;update();}
});
(async()=>{
  try{const saved=await api.storage.local.get('appLanguage');t=words[saved.appLanguage]||t;document.documentElement.lang=saved.appLanguage||navigator.language;}catch(_){}
  if(new URLSearchParams(location.search).get('mode')==='append')$('mode').value='append';
  localize();await load(false);
})();
