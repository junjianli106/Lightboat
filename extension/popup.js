import {compile,academicRoute} from './rules.js';

const $=id=>document.getElementById(id);
const port=chrome.runtime.connect({name:'popup'});
let state, starsOnly=false, sortMode=0, saving=false, toastTimer, lastError='';
const send=(op,params={})=>port.postMessage({op,...params});
const actions=['proxy','direct','block'];
function toast(message,keep=false){
  clearTimeout(toastTimer);
  $('toast').hidden=false;$('toast').querySelector('span').textContent=message;
  if(!keep)toastTimer=setTimeout(()=>{$('toast').hidden=true;},3500);
}
$('toast').querySelector('button').onclick=()=>{$('toast').hidden=true;send('dismiss');};
const regions=[
  [/香港|Hong Kong/i,'🇭🇰'],[/台湾|台灣|Taiwan/i,'🇹🇼'],[/日本|Japan|东京|大阪/i,'🇯🇵'],
  [/新加坡|Singapore|狮城/i,'🇸🇬'],[/美国|美國|United States|洛杉矶|纽约/i,'🇺🇸'],
  [/韩国|韓國|Korea/i,'🇰🇷'],[/德国|Germany/i,'🇩🇪'],[/英国|伦敦|London/i,'🇬🇧'],
  [/法国|France/i,'🇫🇷'],[/澳大利亚|澳洲|Sydney/i,'🇦🇺'],[/加拿大|Canada/i,'🇨🇦'],
  [/印度|India\b/i,'🇮🇳'],[/荷兰|Netherlands/i,'🇳🇱'],[/俄罗斯|Russia/i,'🇷🇺'],
  [/泰国|Thailand/i,'🇹🇭'],[/马来西亚|Malaysia/i,'🇲🇾'],[/越南|Vietnam/i,'🇻🇳']
];
function title(node){
  const flag=node.name.match(/[\u{1F1E6}-\u{1F1FF}]{2}/u)?.[0]||regions.find(([r])=>r.test(node.name))?.[1];
  const parts=node.name.replace(/[\u{1F1E6}-\u{1F1FF}]{2}/gu,'').split(/[|｜]/u).map(s=>s.trim()).filter(Boolean);
  return {flag,name:parts[0]||node.name,hint:[node.type.toUpperCase(),...parts.slice(1)].join(' · ')};
}
const el=(tag,cls,text)=>{
  const element=document.createElement(tag);element.className=cls;
  if(text!=null)element.textContent=text;
  return element;
};
function icon(name){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const use=document.createElementNS(svg.namespaceURI,'use');
  use.setAttribute('href','#i-'+name);svg.appendChild(use);
  return svg;
}
function pressed(button,on){button.setAttribute('aria-pressed',String(on));}
function visible(){
  const q=$('q').value.toLowerCase().trim();
  return state.nodes.filter(n=>(!starsOnly||state.prefs.fav.includes(n.id))&&
    (n.name+' '+n.type).toLowerCase().includes(q));
}
function renderList(){
  if(!state)return;
  const {delay,rates,download,prefs,active,testing,busy,catalogError}=state;
  const list=$('list'), nodes=visible();
  const byRate=sortMode===2||(sortMode===0&&nodes.some(n=>rates[n.id]?.value)&&!nodes.some(n=>delay[n.id]));
  const metric=n=>byRate?-(rates[n.id]?.value||0):(delay[n.id]||Infinity);
  const best=nodes.filter(n=>byRate?rates[n.id]?.value>0:delay[n.id]>0).sort((a,b)=>metric(a)-metric(b))[0];
  if(sortMode&&!testing)nodes.sort((a,b)=>metric(a)-metric(b));
  $('count').textContent=(starsOnly?'收藏':'节点')+' · '+nodes.length;
  $('best').textContent=byRate?'连接下载最快':'连接延迟最低';
  $('speed').disabled=busy||(!download&&(!!testing||!nodes.length));
  $('speed').textContent=download?'停止 '+download.index+'/'+download.total:'测网速';
  $('speed').classList.toggle('stop',!!download);
  $('speed').title=download?'停止当前下载和后续测试':'选择节点测试下载速度，不改变当前连接';
  $('best').hidden=!best||!!testing;
  if(best){$('best').title='连接 '+best.name;$('best').onclick=()=>send('connect',{id:best.id});}
  $('best').disabled=busy;
  $('measure').disabled=busy||!!download||(!testing&&!nodes.length);
  $('measure').querySelector('span').textContent=testing&&!download?'停止':'测延迟';
  $('measure').title=testing?'停止本轮测速':'通过列表中的节点访问 Google 测试地址';
  pressed($('favorites'),starsOnly);
  pressed($('sort'),sortMode!==0);$('sort').querySelector('span').textContent=['默认排序','延迟优先','网速优先'][sortMode];
  $('sort').title='切换为'+['延迟优先','网速优先','默认排序'][sortMode];
  const fragment=document.createDocumentFragment();
  if(!nodes.length){
    const empty=el('div','empty');
    const msg=catalogError?'暂时无法读取节点':busy?'正在加载…':starsOnly&&!prefs.fav.length?'还没有收藏':'没有匹配的节点';
    empty.append(el('b','',msg),el('span','',catalogError||(busy?'请稍候':starsOnly?'点节点右侧的星标即可收藏':'试试其他地区或协议')));
    fragment.append(empty);
  }
  const previous=list.scrollTop;
  const focus=list.contains(document.activeElement)?document.activeElement.dataset.focus:null;
  for(const n of nodes){
    const {flag,name,hint}=title(n), selected=active?.node===n.id;
    const row=el('div','row'+(selected?' active':''));
    const btn=el('button','choose'),label=el('span','description');
    btn.title=(selected?'当前节点 · ':'点击连接 · ')+n.name;btn.dataset.focus='c'+n.id;
    pressed(btn,selected);btn.disabled=busy;
    btn.append(el('span','flag'+(flag?'':' other'),flag||'◎'));
    label.append(el('span','name',name),el('span','hint',hint));
    btn.append(label);
    if(selected)btn.append(icon('check'));
    btn.onclick=()=>{if(!selected)send('connect',{id:n.id});};
    const ms=delay[n.id],tone=ms==null?(ms===null?'bad':''):ms<150?'good':ms<350?'fair':'bad';
    const ping=el('button','delay '+tone,ms===null?'超时':ms!==undefined?ms+' ms':'延迟');
    ping.title='经此节点检测延迟';ping.dataset.focus='p'+n.id;
    ping.setAttribute('aria-label','检测 '+name+' 延迟');ping.disabled=busy||!!testing;
    ping.onclick=()=>send('measure',{ids:[n.id]});
    const star=el('button','star'),fav=prefs.fav.includes(n.id);
    star.dataset.focus='s'+n.id;star.append(icon('star'));pressed(star,fav);
    star.title=fav?'取消收藏':'收藏';star.setAttribute('aria-label',star.title+' '+name);
    star.onclick=()=>send('star',{id:n.id});
    const sample=rates[n.id], value=sample?.value;
    const running=download?.current===n.id;
    const rate=el('button','rate'+(value?' measured':'')+(running?' running':''),
      running?'测速中…':value?(value<0.01?'<0.01':value.toFixed(value>=10?1:2))+' MB/s':sample?'重测':'测速');
    rate.title=sample? (value?'约 '+(value*8).toFixed(1)+' Mbps':'未获得有效样本')+' · '+sample.mb+' MB · '+new Date(sample.at).toLocaleTimeString()+' · 点击重测':'测试此节点的下载速度';
    rate.dataset.focus='r'+n.id;
    rate.setAttribute('aria-label',name+' 下载测速 '+rate.textContent);
    rate.disabled=busy||!!testing;rate.onclick=()=>speedOptions(n.id);
    row.append(btn,ping,rate,star);fragment.append(row);
  }
  list.replaceChildren(fragment);list.scrollTop=previous;
  if(focus)Array.from(list.querySelectorAll('button')).find(b=>b.dataset.focus===focus)?.focus({preventScroll:true});
}
function paint(){
  const {active,prefs,nodes,busy,guard,error,testing,catalogError}=state;
  const direct=prefs.mode==='direct';
  const last=nodes.find(n=>n.id===prefs.last)||nodes[0];
  const current=nodes.find(n=>n.id===active?.node);
  const summary=$('academicSummary');
  summary.hidden=!prefs.academic||active?.mode!=='rules';
  if(!summary.hidden){
    const selected=nodes.find(n=>n.id===prefs.academic.primary);
    summary.querySelector('b').textContent=selected?title(selected).name:'请检查节点';
    summary.querySelector('small').textContent=(prefs.academic.backup?'已设备用':'固定线路')+'  ›';
    summary.title=prefs.academic.hosts.join(' · ');
  }
  $('edit').disabled=$('route').disabled=summary.disabled=busy;
  $('hero').className=guard?'guard':active?'on':'';
  $('state').textContent=guard?'已暂停 · 请恢复或重连':active?'仅 Chrome · 已启用':busy?'处理中…':'未接管 Chrome';
  $('headline').textContent=guard?'连接中断':current?title(current).name:active?.label||'跟随系统';
  $('headline').title=active?.label||'';
  $('sub').textContent=guard?'点击电源恢复系统设置':active?
    (direct?'跳过系统代理':(active.mode==='rules'?'规则分流':'全局代理')+'  ·  '+(current?.type.toUpperCase()||'仅 Chrome')) :
    direct?'点击电源启用 Chrome 直连':last?'点击电源连接 · '+title(last).name:'保持当前网络设置';
  const power=$('power');
  power.disabled=busy||(!active&&!guard&&!direct&&!last);
  power.title=(active||guard)?'恢复系统设置':direct?'启用 Chrome 直连':'连接 '+(last?.name||'节点');
  power.setAttribute('aria-label',power.title);pressed(power,!!active);
  $('refresh').disabled=busy||!!testing;
  $('refresh').title=catalogError?'重试读取配置':'重新读取 Clash Verge 当前配置';
  document.querySelectorAll('[data-mode]').forEach(btn=>{
    pressed(btn,btn.dataset.mode===prefs.mode);btn.disabled=busy;
  });
  $('save').disabled=busy;
  if($('speedDialog').open)updateBudget();
  renderList();
  if(saving&&!busy){
    saving=false;
    if(!error){back();toast(prefs.mode==='rules'?'分流设置已保存':'设置已保存。选择「规则分流」即可使用域名规则');}
  }
  if(error&&error!==lastError)toast(error,guard);else if(lastError&&!error)$('toast').hidden=true;
  lastError=error;
}
function setAcademicVisible(){
  $('academicOptions').hidden=!$('academic').checked;
  $('academicHint').hidden=$('academic').checked;
}
$('academic').onchange=setAcademicVisible;
$('copyCurrent').onclick=()=>{if(state.active?.node)$('primary').value=state.active.node;};
function populateChoices(field,selected){
  const select=$(field);
  select.replaceChildren(new Option(field==='primary'?'请选择首选节点':'不使用备用节点', ''));
  for(const n of state.nodes)select.add(new Option(n.name,n.id));
  if(selected&&!state.nodes.some(n=>n.id===selected))select.add(new Option('节点已移除，请重新选择',selected));
  select.value=selected||'';
}
function openSettings(){
  if(!state)return;
  const p=state.prefs;
  $('academic').checked=!!p.academic;
  $('academicHosts').value=(p.academic?.hosts||['scholar.google.com','scholar.google.com.hk']).join('\n');
  populateChoices('primary',p.academic?.primary);
  populateChoices('backup',p.academic?.backup);
  $('copyCurrent').disabled=!state.nodes.some(n=>n.id===state.active?.node);
  setAcademicVisible();
  $('fallback').value=p.fallback;
  for(const a of actions)$(a).value=p.rules.filter(r=>r.action===a).map(r=>r.host).join('\n');
  $('auto').checked=p.auto;
  $('settings').hidden=false;$('home').hidden=true;$('toast').hidden=true;
  $('form').scrollTop=0;
}
function back(){$('settings').hidden=true;$('home').hidden=false;$('toast').hidden=true;}
$('edit').onclick=$('route').onclick=$('academicSummary').onclick=openSettings;
$('back').onclick=back;
$('save').onclick=()=>{
  const data={fallback:$('fallback').value};
  for(const a of actions)data[a]=$(a).value;
  const academic=$('academic').checked?{hosts:$('academicHosts').value,primary:$('primary').value,backup:$('backup').value}:null;
  try{academicRoute(academic,compile(data).rules,state.nodes);}catch(e){toast(e.message);return;}
  saving=true;
  send('rules',{data,auto:$('auto').checked,academic});
};
$('q').oninput=()=>{$('list').scrollTop=0;renderList();};
$('power').onclick=()=>send('power');
$('measure').onclick=()=>state?.testing?send('cancel'):send('measure',{ids:visible().map(n=>n.id)});
$('refresh').onclick=()=>send('refresh');
$('favorites').onclick=()=>{starsOnly=!starsOnly;$('list').scrollTop=0;renderList();};
$('sort').onclick=()=>{sortMode=(sortMode+1)%3;$('list').scrollTop=0;renderList();};
document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{if(state&&state.prefs.mode!==b.dataset.mode)send('mode',{mode:b.dataset.mode});});
port.onMessage.addListener(m=>{state=m;paint();});
port.onDisconnect.addListener(()=>{void chrome.runtime.lastError;toast('扩展连接已中断，请重新打开面板',true);});

const chosen=new Set();
let mb=4, poolAtOpen=[], optionsShown=[];
function updateBudget(){
  const n=chosen.size;
  $('selectedCount').textContent=n+' / '+optionsShown.length;
  $('budget').textContent='测试数据共 '+(mb*n)+' MB，协议开销另计。可随时停止。';
  $('budget').classList.toggle('large',mb*n>=100);
  $('startSpeed').disabled=!n||state.busy||!!state.testing;
  $('startSpeed').textContent=n?'开始测速 · '+n+' 个节点':'请先选择节点';
  $('clearSelection').disabled=!n;
  $('selectAll').disabled=n===state.nodes.length;
  $('selectFiltered').disabled=n===poolAtOpen.length&&poolAtOpen.every(item=>chosen.has(item.id));
  document.querySelectorAll('[data-mb]').forEach(b=>pressed(b,Number(b.dataset.mb)===mb));
  for(const input of $('speedList').querySelectorAll('input'))input.checked=chosen.has(input.value);
}
function showOptions(pool){
  optionsShown=pool;
  const frag=document.createDocumentFragment();
  for(const n of pool){
    const item=el('label','speedOption'),input=el('input','');
    input.type='checkbox';input.value=n.id;
    input.onchange=()=>{if(input.checked)chosen.add(n.id);else chosen.delete(n.id);updateBudget();};
    item.append(input,el('span','name',n.name),el('small','',n.type.toUpperCase()));
    frag.append(item);
  }
  $('speedList').replaceChildren(frag);
  $('speedList').scrollTop=0;
  updateBudget();
}
function speedOptions(single){
  if(!state||state.testing||state.busy)return;
  const pool=visible();
  if(!pool.length)return;
  const first=single||[state.active?.node,state.prefs.last].find(id=>pool.some(n=>n.id===id))||pool[0].id;
  poolAtOpen=[...pool.filter(x=>x.id===first), ...pool.filter(x=>x.id!==first)];
  chosen.clear();chosen.add(first);mb=4;
  $('selectFiltered').hidden=pool.length===state.nodes.length;
  $('selectFiltered').textContent='仅选筛选结果 ('+pool.length+')';
  $('selectAll').textContent='全选 ('+state.nodes.length+')';
  showOptions(poolAtOpen);
  $('speedDialog').showModal();
}
function selectGroup(pool){
  chosen.clear();
  for(const node of pool)chosen.add(node.id);
  showOptions(pool);
}
$('selectAll').onclick=()=>selectGroup(state.nodes);
$('selectFiltered').onclick=()=>selectGroup(poolAtOpen);
$('clearSelection').onclick=()=>{chosen.clear();updateBudget();};
$('closeSpeed').onclick=()=>$('speedDialog').close();
document.querySelectorAll('[data-mb]').forEach(b=>b.onclick=()=>{mb=Number(b.dataset.mb);updateBudget();});
$('startSpeed').onclick=()=>{
  if(!chosen.size||state.busy||state.testing)return;
  $('speedDialog').close();
  send('speed',{ids:[...chosen],mb});
};
$('speed').onclick=()=>state?.download?send('cancel'):speedOptions();
