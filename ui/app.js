'use strict'
const $=q=>document.querySelector(q),el=t=>document.createElement(t)
let token=location.hash.slice(1)||sessionStorage.session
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
 try{await fn()}catch(e){log('Ошибка операции');await ask('Не удалось выполнить операцию',e.message,null,'Закрыть')}
 finally{pending=false}
}
function go(p='.',m='files',type=''){return task(()=>load(p,m,type))}
async function load(p,m,type){
 let data=await api(...(m==='bin'?['bin']:[m==='archive'?'archive':'list',p]))
 rows=m==='bin'?Object.entries(data.rows[0]||{}).map(([id,a])=>({Path:a.From,id,Type:'trash',At:a.At})):
 m==='archive'?data.rows.map(x=>({Path:x.Name,Size:x.Size,Type:x.Directory?'fold':'file'})):data.rows
 rows.sort((a,b)=>Number(b.Type==='fold')-Number(a.Type==='fold')||collator.compare(a.Path,b.Path))
 limited=data.limited;selected=null;dir=p;mode=m;filter=type;$('#search').value='';$('#path').value=dir;$('#path').readOnly=m!=='files';log('Объектов  '+rows.length);draw()
}
const reload=()=>load(dir,mode,filter)
function back(){go(mode==='bin'||filter?dir:parent(dir))}
async function change(op,...args){await api(op,...args);log(titles[op]||op);await reload()}
async function annotate(item){
 const d=$('#annotation')
 $('#subject').textContent=item.Path
 $('#favorite').checked=!!item.Favorite
 $('#tags').value=item.Tags?.join(', ')||item.Tag||''
 $('#color').value=item.Color||''
 $('#note').value=item.Note||''
 $('#dismiss').onclick=()=>d.close('cancel')
 d.returnValue=''
 const save=await new Promise(resolve=>{
   d.onclose=()=>resolve(d.returnValue==='save')
   d.showModal()
 })
 if(!save)return
 const data={Favorite:$('#favorite').checked,Tags:$('#tags').value.split(',').map(t=>t.trim()).filter(Boolean),
   Color:$('#color').value,Note:$('#note').value}
 await change('annotate',item.Path,item.Key,JSON.stringify(data))
}
function act(op){return task(async()=>{
 const p=selected?.Path, identity=selected?.Key
 if(op==='undo'||op==='redo')return change(op)
 if(op==='mkdir'){const n=await ask('Новая папка','Имя папки','');if(n)return change(op,join(n));return}
 if(op==='touch'){const n=await ask('Новый файл','Имя файла','Заметка.txt');if(n)return change(op,join(n));return}
 if(!p)return
 if(op==='annotate'&&mode==='files')return annotate(selected)
 if(op==='restore-as'&&mode==='bin'){
   const id=selected.id
   const target=await ask('Восстановить как','Новый путь от корня',p)
   if(target)return change(op,id,target)
   return
 }
 if(op==='pack'){
 const n=await ask('Архив с содержимым','Имя архива',name(p)+'.pak')
 if(n)return change(op,join(n),JSON.stringify([{Path:p,Key:identity}]))
 return
 }
 if(op==='unpack'){
 const n=await ask('Извлечь всё','Новая папка',name(p)+' (1)')
 if(n)return change(op,p,join(n))
 return
 }
 if(op==='restore'){if(await ask('Восстановить файл или папку?',p,null,'Восстановить')!==null)return change(op,selected.id);return}
 if(op==='trash'){if(await ask('Переместить в корзину?',p,null,'В корзину')!==null)return change('trash-if',p,identity);return}
 if(op==='copy'||op==='move'||op==='extract'){
 const n=await ask(({copy:'Копировать',move:'Переместить или переименовать',extract:'Извлечь'})[op],'Новый путь от корня',op==='extract'?name(p):p)
 if(n&&op==='extract')return change(op,dir,p,n)
 if(n&&n!==p)return change(op+'-if',p,n,identity);return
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
 toolbar()
 const list=$('#items');if(!selectionOnly)list.replaceChildren()
 const q=$('#search').value.toLowerCase(),visible=rows.filter(x=>(!filter||x.Type===filter)&&[x.Path,x.Tag,x.Note].some(v=>v?.toLowerCase().includes(q)))
 $('#count').textContent='Объектов　 '+visible.length;const status=$('#status');status.textContent='Объектов · '+visible.length+(limited?'   •   Показаны первые 5000':'')+(selected?'   /   '+selected.Path:'')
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
 txt.textContent=bin||archive?x.Path:(x.Favorite?'★ ':'')+name(x.Path)
 if(x.Tag)b.title+=' · '+x.Tag
 sub.textContent=x.Type==='fold'||bin?'—':size(x.Size)
 const col=value=>{const cell=el('span');cell.className='extra';cell.textContent=value;return cell}
 const modified=bin?x.At:x.Modified?x.Modified/1e6:null
 b.append(badge,txt,col(x.Type==='fold'?'DIR':x.Type.toUpperCase()),sub,
   col(modified?new Date(modified).toLocaleDateString('ru'):'—'),col(x.Type==='fold'?'D':bin?'—':'A'))
 list.append(b)
 }
}
function log(message){
 const row=el('li'),list=$('ol')
 row.textContent=new Date().toLocaleTimeString('ru')+'  '+message;list.append(row)
 if(list.children.length>12)list.firstChild.remove()
}
const titles={annotate:'Метки','restore-as':'Восстановление',open:'Просмотр',info:'Свойства',move:'Перенос',copy:'Копия',mkdir:'Создать',
 trash:'Удалить',restore:'Вернуть',extract:'Извлечь',undo:'Отменить',redo:'Повторить'}
function closeSession(){
 if(pending)return
 token='';sessionStorage.removeItem('session');location.replace('about:blank')
}
const functions=[
 ['Помощь',()=>task(()=>ask('UniFA','Выберите объект и действие. Путь задаётся относительно разрешённой папки. Удаление выполняется через корзину. F10 закрывает клиент. Сервер завершается в терминале.',null,'Готово'))],
 ['Меню',()=>$('nav button').focus()],
 ['Просмотр',()=>act('open'),'open'],['Свойства',()=>act('info'),'info'],
 ['Копия',()=>act('copy'),'copy'],['Перенос',()=>act('move'),'move'],
 ['Создать',()=>act('mkdir'),'mkdir'],['Удалить',()=>act('trash'),'trash'],
 ['Фильтр',()=>$('#search').focus()],['Выход',closeSession]
]
function binding(i){
 if(mode==='bin'&&i===2)return ['Вернуть',()=>act('restore'),'restore']
 if(mode==='archive'&&i===2)return ['Извлечь',()=>act('extract'),'extract']
 if(mode!=='files'&&i>=3&&i<=7)return null
 return functions[i]
}
function toolbar(){
 const tools=$('#actions'),keys=$('#keys')
 tools.replaceChildren();keys.replaceChildren()
 for(let i=0;i<functions.length;i++){
  const group=binding(i)
  if(!group)continue
  const [title,fn,op]=group,key='F'+(i+1)
  const disabled=!!op&&op!=='mkdir'&&(!selected||mode==='archive'&&selected.Type==='fold')
  const b=button(null,title,fn,true),badge=el('kbd');badge.textContent=key;b.prepend(badge);b.disabled=disabled;keys.append(b)
  if(i>=1&&i<=7){const t=button(null,key+' '+title,fn,true);t.disabled=disabled;tools.append(t)}
 }
 if(mode==='files'){
 tools.append(button(null,'Новый файл',()=>act('touch'),true))
 if(selected)tools.append(button(null,'Метки',()=>act('annotate'),true))
 if(selected)tools.append(button(null,'Упаковать',()=>act('pack'),true))
 if(selected?.Type==='pak')tools.append(button(null,'Извлечь всё',()=>act('unpack'),true))
 }
 if(mode==='bin'&&selected)tools.append(button(null,'Вернуть как',()=>act('restore-as'),true))
 tools.append(button(null,'Обновить',()=>task(reload),true))
}
async function init(){
 icons=await (await fetch('/mdi.json')).json()
 const q=$('#search');q.oninput=()=>{selected=null;draw()}
 $('#path').onkeydown=e=>{if(e.key==='Enter')go(e.target.value||'.')}
 for(const [title,fn] of [['Файл',()=>go()],['Вверх',back],['Вид',()=>$('#items').classList.toggle('list')],
   ['Отменить',()=>act('undo')],['Повторить',()=>act('redo')],['Справка',functions[0][1]]]){
   $('#menu').append(button(null,title,fn,true))
 }
 document.onkeydown=e=>{
  if($('dialog[open]')||e.altKey||e.metaKey)return
  if(/^F([1-9]|10)$/.test(e.key)){
    e.preventDefault();const index=Number(e.key.slice(1))-1
    const action=binding(index)
    if(action&&(!action[2]||action[2]==='mkdir'||selected&&!(mode==='archive'&&selected.Type==='fold')))action[1]()
    return
  }
  if(e.target.matches('input'))return
  if(e.key==='Backspace'){e.preventDefault();back()}
  if(e.key==='Enter'&&selected&&e.target===document.body)$('#items .active')?.click()
  if(e.ctrlKey&&['z','y'].includes(e.key)){e.preventDefault();act(e.key==='z'?'undo':'redo')}
 }
 log('Сеанс открыт')
 await go()
}
init()
