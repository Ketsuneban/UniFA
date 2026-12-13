'use strict'
const $=q=>document.querySelector(q),el=t=>document.createElement(t)
const token=location.hash.slice(1)||sessionStorage.session
sessionStorage.session=token
history.replaceState(null,'','/')
let icons,dir='.',mode='files',filter='',rows=[],selected,limited=false,pending=false
const kinds={fold:'folder',pak:'archive',lyr:'file-music',bd:'database',lib:'puzzle',bin:'memory',web:'web',vid:'file-video',canv:'palette',drv:'chip',src:'file-code',cfg:'file-cog','3d':'cube-outline',iso:'disc',lau:'application',pres:'file-powerpoint',run:'console',look:'palette',app:'package-variant-closed',tim:'file-question',yrl:'file-link',txt:'file-document',art:'file-image',font:'format-font',o:'chip',lyra:'palette',box:'archive',raw:'memory',tlw:'shield-lock',dax:'shield-lock',upd:'update',ban:'cancel',lik:'key-variant',rm:'file-settings'}
const folders={музыка:'music',music:'music',фотографии:'image',фото:'image',изображения:'image',photos:'image',pictures:'image',видео:'play',videos:'play',загрузки:'download',downloads:'download',проекты:'star',projects:'star'}
function folderIcon(p){const suffix=folders[name(p).toLowerCase()];return suffix?'folder-'+suffix:'folder'}
const colors={fold:'#e39a20',art:'#0baf8d',vid:'#8460dc',lyr:'#d74a95',txt:'#3a7be4',pak:'#ca7134',src:'#334b70',app:'#db3249',tim:'#8491a6'}
const collator=new Intl.Collator('ru',{numeric:true,sensitivity:'base'})
const name=p=>p.split('/').pop(),parent=p=>p.includes('/')?p.slice(0,p.lastIndexOf('/')):'.'
const join=n=>dir==='.'?n:dir+'/'+n
function size(n){let k=0;while(n>=1024&&k<4){n/=1024;k++}return +n.toFixed(1)+' '+['Б','КиБ','МиБ','ГиБ','ТиБ'][k]}
function icon(key){
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
 svg.setAttribute('viewBox','0 0 24 24');svg.innerHTML=icons[key]||icons.file;return svg
}
function button(key,title,fn,label=false){
 const b=el('button');b.title=title;b.setAttribute('aria-label',title)
 if(key)b.append(icon(key));if(label)b.append(title)
 b.onclick=fn;return b
}
async function api(...args){
 const res=await fetch('/api',{method:'POST',headers:{Authorization:'Bearer '+token},body:JSON.stringify(args)})
 if(!res.ok)throw Error(await res.text())
 return res.json()
}
function ask(title,details='',initial=null,ok='Продолжить'){
 const d=$('dialog'),input=$('#value')
 $('h2').textContent=title;$('#details').textContent=details;$('.primary').textContent=ok
 input.hidden=initial===null;input.value=initial??'';input.required=!input.hidden
 $('#cancel').onclick=()=>d.close('cancel');d.returnValue=''
 return new Promise(resolve=>{d.onclose=()=>resolve(d.returnValue==='ok'?input.value:null);d.showModal();if(!input.hidden){input.focus();input.select()}})
}
async function task(fn){
 if(pending)return
 pending=true
 try{await fn()}catch(e){await ask('Не удалось выполнить операцию',e.message,null,'Закрыть')}
 finally{pending=false}
}
function go(p='.',m='files',type=''){return task(()=>load(p,m,type))}
async function load(p,m,type){
 let data=await api(...(m==='bin'?['bin']:[m==='archive'?'archive':'list',p]))
 rows=m==='bin'?Object.entries(data.rows[0]).map(([id,a])=>({Path:a.From,id,Type:'trash',At:a.At})):
 m==='archive'?data.rows.map(x=>({Path:x.Name,Size:x.Size,Type:x.Directory?'fold':'file'})):data.rows
 rows.sort((a,b)=>Number(b.Type==='fold')-Number(a.Type==='fold')||collator.compare(a.Path,b.Path))
 limited=data.limited;selected=null;dir=p;mode=m;filter=type;$('#search').value='';draw()
}
const reload=()=>load(dir,mode,filter)
function back(){go(mode==='bin'||filter?dir:parent(dir))}
async function change(op,...args){await api(op,...args);await reload()}
function act(op){return task(async()=>{
 const p=selected?.Path
 if(op==='undo'||op==='redo')return change(op)
 if(op==='mkdir'){const n=await ask('Новая папка','Имя папки','');if(n)return change(op,join(n));return}
 if(!p)return
 if(op==='restore'){if(await ask('Восстановить файл или папку?',p,null,'Восстановить')!==null)return change(op,selected.id);return}
 if(op==='trash'){if(await ask('Переместить в корзину?',p,null,'В корзину')!==null)return change(op,p);return}
 if(op==='copy'||op==='move'||op==='extract'){
 const n=await ask(({copy:'Копировать',move:'Переместить или переименовать',extract:'Извлечь'})[op],'Новый путь от корня',op==='extract'?name(p):p)
 if(n&&op==='extract')return change(op,dir,p,n)
 if(n&&n!==p)return change(op,p,n);return
 }
 const info=(await api('inspect',p)).rows[0]
 if(op==='open'&&info.Route==='unifa')return load(p,info.Type==='fold'?'files':'archive','')
 await ask('Свойства',p+'\nТип  ·  '+info.Type+'\nРазмер  ·  '+size(info.Size)+'\nСодержимое  ·  '+info.Detected+'\nОбработчик  ·  '+info.Route+'\nID  ·  '+info.ID+(info.Mismatch?'\nРасширение не соответствует содержимому':''),null,'Готово')
})}
function draw(selectionOnly=false){
 const bin=mode==='bin',archive=mode==='archive'
 const nav=$('nav');nav.replaceChildren()
 for(const [key,title,type] of [['harddisk','Все файлы',''],['image-outline','Изображения','art'],['text-box-outline','Документы','txt'],['music-note-outline','Музыка','lyr'],['movie-outline','Видео','vid'],['archive','Архивы','pak'],['trash-can-outline','Корзина','bin']]){
 const b=button(key,title,()=>type==='bin'?go('.','bin'):go(type&&mode==='files'?dir:'.','files',type),true)
 if(bin?type==='bin':!archive&&filter===type)b.className='active'
 nav.append(b)
 }
 const crumbs=$('#crumbs');crumbs.replaceChildren(button(null,'Мои файлы',()=>go(),true))
 if(!bin&&dir!=='.'){let path='';for(const part of dir.split('/')){path=path?path+'/'+part:part;const dest=path;crumbs.append(' / ',button(null,part,()=>dest!==dir&&go(dest),true))}}
 $('h1').textContent=bin?'Корзина':filter?$('nav .active').title:dir==='.'?'Все файлы':name(dir)
 const actions=$('#actions');actions.replaceChildren()
 for(const [key,title,op] of bin?[['restore','Восстановить','restore']]:archive?[['download','Извлечь','extract']]:[['information-outline','Свойства','info'],['content-copy','Копировать','copy'],['folder-move-outline','Переместить','move'],['trash-can-outline','В корзину','trash'],['folder-plus-outline','Новая папка','mkdir']]){
 const b=button(key,title,()=>act(op));b.disabled=op!=='mkdir'&&(!selected||archive&&selected.Type==='fold');actions.append(b)
 }
 const list=$('#items');if(!selectionOnly)list.replaceChildren()
 const q=$('#search').value.toLowerCase(),visible=rows.filter(x=>(!filter||x.Type===filter)&&x.Path.toLowerCase().includes(q))
 const status=$('#status');status.textContent='Объектов · '+visible.length+(limited?'   •   Показаны первые 5000':'')+(selected?'   /   '+selected.Path:'')
 if(selectionOnly){for(const [i,tile] of [...list.children].entries())tile.classList.toggle('active',visible[i]===selected);return}
 if(!visible.length)list.append('Здесь пока пусто')
 for(const x of visible){
 const b=button(null,x.Path,()=>{if(selected===x){if(!archive&&!bin)act('open');else if(bin)act('restore');else if(x.Type!=='fold')act('extract');return}
 selected=x;draw(true)})
 b.className='tile'+(selected===x?' active':'')
 const badge=el('span'),txt=el('b'),sub=el('small')
 const suffix=name(x.Path).split('.').pop().toLowerCase()
 const special={pdf:'file-pdf-box',xlsx:'file-excel',docx:'file-word',csv:'file-table'}
 badge.className='badge';badge.style.setProperty('--c',x.Type==='txt'&&suffix==='pdf'?'#dc4453':colors[x.Type]||'#47678a')
 badge.append(icon(bin?'trash-can-outline':x.Type==='fold'?folderIcon(x.Path):special[suffix]||kinds[x.Type]))
 txt.textContent=bin||archive?x.Path:name(x.Path)
 sub.textContent=bin?new Date(x.At).toLocaleDateString('ru'):x.Type==='fold'?'Папка':size(x.Size)
 b.append(badge,txt,sub);list.append(b)
 }
}
async function init(){
 icons=await (await fetch('/mdi.json')).json()
 const bar=$('#tools'),label=el('label'),q=el('input')
 q.id='search';q.placeholder='Поиск в папке';q.oninput=()=>{selected=null;draw()};label.append(icon('magnify'),q)
 bar.append(button('arrow-up','Вверх',back),button('refresh','Обновить',()=>task(reload)),label,button('undo','Отменить',()=>act('undo')),button('redo','Повторить',()=>act('redo')),button('view-list-outline','Список или сетка',()=>$('#items').classList.toggle('list')))
 $('aside footer').append(icon('shield-lock'),'Локальный режим')
 document.onkeydown=e=>{
 if($('dialog').open||e.target===q)return
 if(e.key==='Backspace')back()
 if(e.key==='Enter'&&selected&&e.target===document.body)$('#items .active')?.click()
 if(e.ctrlKey&&['z','y'].includes(e.key)){e.preventDefault();act(e.key==='z'?'undo':'redo')}
 }
 await go()
}
init()
