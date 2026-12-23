(() => {
"use strict";
const cfg=window.COLLECTOR_CONFIG||{};
const configured=cfg.SUPABASE_URL?.startsWith("https://")&&!cfg.SUPABASE_URL.includes("YOUR-PROJECT")&&cfg.SUPABASE_ANON_KEY&&!cfg.SUPABASE_ANON_KEY.includes("YOUR_");
const sb=configured&&window.supabase?window.supabase.createClient(cfg.SUPABASE_URL,cfg.SUPABASE_ANON_KEY):null;
const $=s=>document.querySelector(s);
const state={user:null,profile:null,items:[],categories:[],page:"catalog",selected:null,history:[]};
const roles={owner:"Владелец коллекции",guest:"Гость",admin:"Администратор",archivist:"Архивариус"};
const statuses=["В коллекции","Продан","Обменян"];
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const can=(...r)=>!!state.profile&&r.includes(state.profile.role);
function msg(t,error=false){const d=document.createElement("div");d.className="message"+(error?" error":"");d.textContent=t;$("#messages").replaceChildren(d);setTimeout(()=>{if(d.isConnected)d.remove()},5000)}
function modal(title,html){$("#modalTitle").textContent=title;$("#modalBody").innerHTML=html;$("#modalBackdrop").hidden=false}
function closeModal(){$("#modalBackdrop").hidden=true;$("#modalBody").replaceChildren()}
function nav(){document.querySelectorAll("[data-page]").forEach(a=>a.addEventListener("click",e=>{e.preventDefault();go(a.dataset.page)}))}
function go(p){state.page=p;const titles={catalog:"Каталог коллекции",categories:"Категории коллекции",history:"История изменений",users:"Пользователи и роли"};$("#pageTitle").textContent=titles[p]||titles.catalog;render()}
function updateAccount(){
 const p=state.profile;$("#accountName").textContent=p?.username||state.user?.email||"Гость";
 $("#accountRole").textContent=p?roles[p.role]||"Гость":"Только просмотр";
 $("#authButton").hidden=!!state.user;$("#logoutButton").hidden=!state.user;
 document.querySelectorAll(".role-owner").forEach(e=>e.hidden=!can("owner","admin"));
 document.querySelectorAll(".role-history").forEach(e=>e.hidden=!can("owner","archivist","admin"));
 document.querySelectorAll(".role-admin").forEach(e=>e.hidden=!can("admin"));
}
function showLoadError(error){
 console.error("COLLECTOR loading error:",error);
 const message=error?.message||String(error)||"Неизвестная ошибка";
 $("#appContent").innerHTML=`<div class="form-card"><h2>Не удалось загрузить каталог</h2><p>${esc(message)}</p><p>Проверьте подключение к интернету и настройки Supabase.</p><button class="btn" id="retryLoad">Повторить загрузку</button></div>`;
 $("#retryLoad")?.addEventListener("click",()=>load());
}
function withTimeout(promise,label,ms=15000){
 return Promise.race([
  promise,
  new Promise((_,reject)=>setTimeout(()=>reject(new Error(`Превышено время ожидания: ${label} (${ms/1000} сек.).`)),ms))
 ]);
}
async function load(){
 if(!sb){$("#appContent").innerHTML='<div class="form-card"><h2>Подключите Supabase</h2><p>Откройте файл <b>config.js</b> и укажите URL проекта и публичный anon key. Затем выполните SQL из <b>schema.sql</b> в Supabase SQL Editor.</p></div>';return}
 $("#appContent").innerHTML='<div class="empty">Подключение к базе данных…</div>';
 try{
  const sessionResult=await withTimeout(sb.auth.getSession(),"получение сессии");
  if(sessionResult.error)throw sessionResult.error;
  state.user=sessionResult.data?.session?.user||null;
  await withTimeout(loadProfile(),"загрузка профиля");
  await withTimeout(loadData(),"загрузка каталога");
  updateAccount();render();
 }catch(error){showLoadError(error)}
}
async function loadProfile(){
 state.profile=null;
 if(!state.user)return;
 const {data,error}=await sb.from("profiles").select("*").eq("id",state.user.id).maybeSingle();
 if(error)throw error;
 state.profile=data;
}
async function loadData(){
 const categoriesQuery=sb.from("categories").select("*").order("category_name");
 const itemsQuery=sb.from("items").select("*,categories(category_name),photos(id,storage_path,created_at)").order("created_at",{ascending:false});
 const [c,i]=await withTimeout(Promise.all([categoriesQuery,itemsQuery]),"запрос категорий и предметов");
 if(c.error)throw c.error;
 if(i.error)throw i.error;
 state.categories=c.data||[];
 state.items=i.data||[];
}
function photoUrl(item){const p=item.photos?.[0];if(!p)return "";return sb.storage.from("collector-photos").getPublicUrl(p.storage_path).data.publicUrl}
function render(){
 updateAccount();
 if(state.page==="categories"&&can("owner","admin"))return renderCategories();
 if(state.page==="users"&&can("admin"))return renderUsers();
 if(state.page==="history"&&can("owner","archivist","admin"))return renderHistory();
 state.page="catalog";$("#pageTitle").textContent="Каталог коллекции";renderCatalog();
}
function renderCatalog(){
 const years=[...new Set(state.items.map(x=>x.year).filter(Boolean))].sort((a,b)=>b-a);
 $("#appContent").innerHTML=`<div class="stats"><div class="stat"><span>Всего предметов</span><b>${state.items.length}</b></div><div class="stat"><span>Категорий</span><b>${state.categories.length}</b></div><div class="stat"><span>В коллекции</span><b>${state.items.filter(x=>x.status==="В коллекции").length}</b></div><div class="stat"><span>Продано / обменяно</span><b>${state.items.filter(x=>x.status!=="В коллекции").length}</b></div></div>
 <div class="toolbar"><input id="q" placeholder="Поиск по названию и описанию"><select id="cat"><option value="">Все категории</option>${state.categories.map(c=>`<option value="${c.id}">${esc(c.category_name)}</option>`).join("")}</select><select id="year"><option value="">Любой год</option>${years.map(y=>`<option>${y}</option>`).join("")}</select><select id="status"><option value="">Все статусы</option>${statuses.map(s=>`<option>${s}</option>`).join("")}</select><button class="btn btn-light" id="reset">Сбросить</button></div>
 <div class="sectionhead"><div><h2>Предметы собрания</h2><span class="muted" id="count">Найдено: ${state.items.length}</span></div><div class="actions">${can("owner")?'<button class="btn btn-light" id="export">↓ Экспорт CSV</button><button class="btn" id="addItem">＋ Добавить предмет</button>':""}</div></div><div class="grid" id="itemsGrid"></div>`;
 const filter=()=>{const q=$("#q").value.toLocaleLowerCase(),cat=$("#cat").value,year=$("#year").value,status=$("#status").value;
 const rows=state.items.filter(x=>(!q||(x.title+" "+(x.description||"")).toLocaleLowerCase().includes(q))&&(!cat||x.category_id===cat)&&(!year||String(x.year)===year)&&(!status||x.status===status));
 $("#count").textContent="Найдено: "+rows.length;
 $("#itemsGrid").innerHTML=rows.length?rows.map(x=>`<article class="item"><a class="cover" href="#" data-detail="${x.id}">${photoUrl(x)?`<img src="${photoUrl(x)}" alt="${esc(x.title)}">`:'<span class="cover-placeholder">✧</span>'}<span class="tag">${esc(x.categories?.category_name||"Без категории")}</span></a><div class="itembody"><h3><a href="#" data-detail="${x.id}">${esc(x.title)}</a></h3><p>${esc((x.description||"Описание пока не добавлено").slice(0,115))}</p><div class="itemmeta"><span>${x.year||"Год не указан"}</span><span>${esc(x.status)}</span></div></div></article>`).join(""):'<div class="empty"><b>Предметы не найдены</b>Измените параметры поиска.</div>';
 $("#itemsGrid").querySelectorAll("[data-detail]").forEach(a=>a.addEventListener("click",e=>{e.preventDefault();detail(a.dataset.detail)}));
 };
 ["q","cat","year","status"].forEach(id=>$("#"+id).addEventListener("input",filter));$("#reset").onclick=()=>{["q","cat","year","status"].forEach(id=>$("#"+id).value="");filter()};
 $("#addItem")?.addEventListener("click",()=>itemForm());$("#export")?.addEventListener("click",exportCsv);filter();
}
function detail(id){
 const x=state.items.find(v=>v.id===id);if(!x)return;
 const img=photoUrl(x);
 modal("Карточка предмета",`<div class="detail"><div class="detail-photo">${img?`<img src="${img}" alt="${esc(x.title)}">`:'<span class="cover-placeholder">✧</span>'}</div><div class="detail-info"><div class="eyebrow">${esc(x.categories?.category_name||"")}</div><h2>${esc(x.title)}</h2><p>${esc(x.description||"Описание не добавлено.")}</p><dl><dt>Год выпуска / издания</dt><dd>${x.year||"Не указан"}</dd><dt>Статус</dt><dd>${esc(x.status)}</dd><dt>Добавлено</dt><dd>${new Date(x.created_at).toLocaleString("ru-RU")}</dd><dt>Изменено</dt><dd>${new Date(x.updated_at).toLocaleString("ru-RU")}</dd></dl><div class="item-actions">${can("owner","archivist")?'<button class="btn" id="editItem">Редактировать</button>':""}${can("admin")?'<button class="btn btn-danger" id="deleteItem">Удалить</button>':""}</div></div></div>`);
 $("#editItem")?.addEventListener("click",()=>itemForm(x));$("#deleteItem")?.addEventListener("click",async()=>{if(!confirm("Удалить предмет?"))return;const {error}=await sb.from("items").delete().eq("id",x.id);if(error)return msg(error.message,true);closeModal();msg("Предмет удалён.");await loadData();render()});
}
function itemForm(x=null){
 const editing=!!x;
 modal(editing?"Редактирование карточки":"Новый предмет",`<form id="itemForm"><label>Название предмета *<input name="title" maxlength="180" required value="${esc(x?.title||"")}"></label><label>Категория *<select name="category_id" required>${state.categories.map(c=>`<option value="${c.id}" ${x?.category_id===c.id?"selected":""}>${esc(c.category_name)}</option>`).join("")}</select></label><label>Год выпуска / издания<input name="year" type="number" min="0" max="2100" value="${x?.year||""}"></label><label>Описание и характеристики<textarea name="description" rows="4">${esc(x?.description||"")}</textarea></label>${editing?`<label>Статус<select name="status">${statuses.map(s=>`<option ${x.status===s?"selected":""}>${s}</option>`).join("")}</select></label>`:""}<label>Фотография предмета (JPG, PNG, WEBP; до 5 МБ)<input name="photo" type="file" accept=".jpg,.jpeg,.png,.webp"></label><div class="modal-actions"><button class="btn">${editing?"Сохранить изменения":"Сохранить предмет"}</button><button type="button" class="btn btn-light" id="cancelForm">Отмена</button></div></form>`);
 $("#cancelForm").onclick=closeModal;
 $("#itemForm").onsubmit=async e=>{e.preventDefault();const f=new FormData(e.currentTarget),title=f.get("title").trim(),yr=f.get("year");if(!title)return msg("Укажите название.",true);if(yr&&(+yr<0||+yr>2100))return msg("Проверьте год.",true);
 const payload={title,category_id:f.get("category_id"),year:yr?+yr:null,description:f.get("description").trim(),...(editing?{status:f.get("status")}:{created_by:state.user.id})};
 let result=editing?await sb.from("items").update(payload).eq("id",x.id).select().single():await sb.from("items").insert(payload).select().single();
 if(result.error)return msg(result.error.message,true);const item=result.data;
 const file=f.get("photo");if(file&&file.size){if(file.size>5*1024*1024)return msg("Файл больше 5 МБ.",true);if(!["image/jpeg","image/png","image/webp"].includes(file.type))return msg("Разрешены JPG, PNG и WEBP.",true);
 const path=`${item.id}/${crypto.randomUUID()}-${file.name.replace(/[^a-zA-Z0-9._-]/g,"_")}`;const up=await sb.storage.from("collector-photos").upload(path,file,{upsert:false});if(up.error)return msg("Карточка сохранена, но фото не загружено: "+up.error.message,true);
 const ins=await sb.from("photos").insert({item_id:item.id,storage_path:path,file_name:file.name});if(ins.error)return msg("Карточка сохранена, но запись фото не добавлена: "+ins.error.message,true)}
 closeModal();msg(editing?"Карточка обновлена.":"Предмет добавлен.");await loadData();go("catalog");
 };
}
function renderCategories(){
 $("#appContent").innerHTML=`<section class="form-card"><h2>Добавить категорию</h2><form id="catForm"><label>Название категории<input name="category_name" required maxlength="100" placeholder="Например, Марки"></label><label>Описание<input name="description"></label><button class="btn">Создать категорию</button></form></section><section class="form-card"><h2>Справочник категорий</h2>${state.categories.map(c=>`<div class="list-row"><b>${esc(c.category_name)}</b><div class="actions"><button class="btn btn-light" data-rename="${c.id}">Переименовать</button>${can("owner","admin")?`<button class="btn btn-danger" data-remove="${c.id}">Удалить</button>`:""}</div></div>`).join("")||'<p class="muted">Категорий пока нет.</p>'}</section>`;
 $("#catForm").onsubmit=async e=>{e.preventDefault();const f=new FormData(e.currentTarget);const {error}=await sb.from("categories").insert({category_name:f.get("category_name").trim(),description:f.get("description").trim()});if(error)return msg(error.message,true);msg("Категория добавлена.");await loadData();render()};
 document.querySelectorAll("[data-rename]").forEach(b=>b.onclick=async()=>{const c=state.categories.find(v=>v.id===b.dataset.rename),name=prompt("Новое название категории:",c.category_name);if(!name?.trim())return;const {error}=await sb.from("categories").update({category_name:name.trim()}).eq("id",c.id);if(error)return msg(error.message,true);await loadData();render()});
 document.querySelectorAll("[data-remove]").forEach(b=>b.onclick=async()=>{const c=state.categories.find(v=>v.id===b.dataset.remove);if(!confirm(`Удалить категорию «${c.category_name}»?`))return;const {error}=await sb.from("categories").delete().eq("id",c.id);if(error)return msg(error.message,true);await loadData();render()});
}
async function renderUsers(){
 const {data,error}=await sb.from("profiles").select("id,username,role,created_at").order("username");if(error){msg(error.message,true);return}
 $("#appContent").innerHTML=`<section class="form-card"><h2>Управление доступом</h2><p class="muted">Новые аккаунты получают роль «Гость». Администратор может изменить роль каждого пользователя.</p><div class="table-wrap"><table class="simple-table"><thead><tr><th>Пользователь</th><th>Дата регистрации</th><th>Роль</th><th></th></tr></thead><tbody>${(data||[]).map(u=>`<tr><td>${esc(u.username||"Без имени")}</td><td>${new Date(u.created_at).toLocaleDateString("ru-RU")}</td><td><select data-role="${u.id}">${Object.entries(roles).map(([k,v])=>`<option value="${k}" ${u.role===k?"selected":""}>${v}</option>`).join("")}</select></td><td><button class="btn btn-light" data-save-role="${u.id}">Сохранить</button></td></tr>`).join("")}</tbody></table></div></section>`;
 document.querySelectorAll("[data-save-role]").forEach(b=>b.onclick=async()=>{const id=b.dataset.saveRole,role=document.querySelector(`[data-role="${id}"]`).value;const {error}=await sb.rpc("set_collector_role",{target_user_id:id,new_role:role});if(error)return msg(error.message,true);msg("Роль обновлена.");});
}
async function renderHistory(){
 const {data,error}=await sb.from("change_history").select("*,profiles(username)").order("changed_at",{ascending:false}).limit(250);if(error){msg(error.message,true);return}
 $("#appContent").innerHTML=`<section class="form-card"><h2>Журнал действий</h2>${(data||[]).map(h=>`<div class="history-row"><b>${esc(h.change_description)}</b><span>${esc(h.profiles?.username||"Система")} · ${new Date(h.changed_at).toLocaleString("ru-RU")}</span>${h.field_name?`<p>${esc(h.field_name)}: «${esc(h.old_value||"—")}» → «${esc(h.new_value||"—")}»</p>`:""}</div>`).join("")||'<p class="muted">Записей пока нет.</p>'}</section>`;
}
function exportCsv(){
 const rows=[["Название","Категория","Год выпуска/издания","Описание","Статус","Дата создания","Дата изменения"],...state.items.map(x=>[x.title,x.categories?.category_name||"",x.year||"",x.description||"",x.status,x.created_at,x.updated_at])];
 const csv="\uFEFF"+rows.map(r=>r.map(v=>'"'+String(v??"").replace(/"/g,'""')+'"').join(";")).join("\r\n");
 const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));const a=document.createElement("a");a.href=url;a.download="collector_catalog.csv";a.click();URL.revokeObjectURL(url);
}
function authForm(mode){
 modal(mode==="register"?"Создание аккаунта":"Вход в COLLECTOR",`<form id="authForm">${mode==="register"?'<label>Имя пользователя<input name="username" required minlength="3" maxlength="64"></label>':""}<label>Email<input name="email" type="email" required autocomplete="email"></label><label>Пароль<input name="password" type="password" required minlength="8" autocomplete="${mode==="register"?"new-password":"current-password"}"></label><div class="modal-actions"><button class="btn">${mode==="register"?"Зарегистрироваться":"Войти"}</button><button type="button" class="btn btn-light" id="switchAuth">${mode==="register"?"Уже есть аккаунт? Войти":"Создать аккаунт"}</button></div></form>`);
 $("#switchAuth").onclick=()=>authForm(mode==="register"?"login":"register");
 $("#authForm").onsubmit=async e=>{e.preventDefault();const f=new FormData(e.currentTarget),email=f.get("email"),password=f.get("password");let r;
 if(mode==="register")r=await sb.auth.signUp({email,password,options:{data:{username:f.get("username").trim()}}});else r=await sb.auth.signInWithPassword({email,password});
 if(r.error)return msg(r.error.message,true);closeModal();if(mode==="register"&&!r.data.session)msg("Аккаунт создан. Проверьте почту и подтвердите email, если подтверждение включено в Supabase.");else msg(mode==="register"?"Аккаунт создан. Назначена роль «Гость».":"Вы вошли.");await loadProfile();await loadData();render();
 };
}
$("#authButton").onclick=()=>{if(!sb)return msg("Сначала настройте Supabase.",true);authForm("login")};
$("#logoutButton").onclick=async()=>{await sb.auth.signOut();state.user=null;state.profile=null;await loadData();go("catalog");msg("Вы вышли из аккаунта.")};
$("#modalClose").onclick=closeModal;$("#modalBackdrop").addEventListener("click",e=>{if(e.target.id==="modalBackdrop")closeModal()});
nav();load();
})();