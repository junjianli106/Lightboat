import {compile, fixed, academicRoute} from './rules.js';

const HOST='local.lightboat.bridge';
const proxy=chrome.proxy.settings;
const prefs={mode:'global', fallback:'proxy', rules:[], fav:[], last:null, auto:false, academic:null};
let port=null, seq=0, nodes=[], delay={}, active=null, guard=false, testing=null;
let error='', busy=false, queue=Promise.resolve(), idleTimer, monitorTimer, missed=0, catalogError='';
let rates={}, download=null;
const pending=new Map(), views=new Set();
const own=s=>s.levelOfControl==='controlled_by_this_extension';
const readProxy=()=>proxy.get({incognito:false});
function push(){
  const state={prefs,nodes,delay,rates,download,testing:testing?.length||0,active,guard,error,catalogError,busy};
  for (const v of views) { try {v.postMessage(state);} catch {views.delete(v);} }
}
function schedule(fn){
  queue=queue.then(fn).catch(e=>{error=e.message || '操作失败'; push();});
  return queue;
}
async function save(changes){
  const next={...prefs,...changes};
  await chrome.storage.local.set({prefs:next});
  Object.assign(prefs,next);
}
function badge(){
  const text=guard?'!':active?(active.mode==='direct'?'直':active.mode==='rules'?'分':'ON'):'';
  chrome.action.setBadgeText({text});
  chrome.action.setBadgeBackgroundColor({color:guard?'#B7452E':'#087766'});
  chrome.action.setTitle({title:'轻舟 · '+(guard?'连接中断':active?(active.mode==='direct'?'Chrome 直连':active.label):'跟随系统')});
}
function idle(){
  clearTimeout(idleTimer);
  if (!views.size && !active?.port && !testing && port && !busy){
    idleTimer=setTimeout(()=>{
      if (views.size || active?.port || testing || busy || pending.size || !port) return;
      const p=port; port=null; p.disconnect(); nodes=[]; delay={};
    },20000);
  }
}
function native(){
  if (port) return port;
  const p=chrome.runtime.connectNative(HOST);
  port=p;
  p.onMessage.addListener(msg=>{
    if(p!==port)return;
    if(msg.event==='delay' && testing?.includes(msg.node)){
      delay[msg.node]=msg.ms; push(); return;
    }
    if(msg.event==='downloading' && download && testing?.includes(msg.node)){
      download={...download,current:msg.node,index:msg.index}; push();return;
    }
    if(msg.event==='rate' && download && testing?.includes(msg.node)){
      const valid=Number.isFinite(msg.rate)&&msg.rate>0;
      rates[msg.node]={value:valid?msg.rate:null,mb:download.mb,at:Date.now()};
      chrome.storage.session.set({rates}).catch(()=>{});
      push();return;
    }
    if(msg.event==='finished'){
      if(download && !msg.cancelled && testing?.every(i=>!rates[i]?.value))
        error='本轮未获得有效下载结果，请换一个节点或使用 1 MB 重试';
      download=null;
      testing=null;
      if(msg.failed) error='测速未完成，请刷新列表后重试';
      push(); idle(); return;
    }
    if(msg.event==='lost') {schedule(async()=>{ if(active?.port===msg.port)await protect(); }); return;}
    const req=pending.get(msg.id);
    if(!req)return;
    pending.delete(msg.id);clearTimeout(req.timer);
    if(msg.ok)req.resolve(msg);else req.reject(Error(msg.error||'本地请求失败'));
  });
  p.onDisconnect.addListener(()=>{
    const detail=chrome.runtime.lastError?.message||'';
    if(port!==p)return;
    port=null;
    const why=/not found|forbidden|specified native|not registered/i.test(detail)?
      '请先运行「安装本机组件.command」':'本机组件未响应，请重试或重新安装';
    for(const req of pending.values()){clearTimeout(req.timer);req.reject(Error(why));}
    pending.clear();testing=null;download=null;nodes=[];catalogError=why;
    schedule(async()=>{if(active?.port)await protect();push();});
  });
  return p;
}
function send(op, data={}){
  const p=native(), id=++seq;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(id);reject(Error('本机响应超时，请重试'));},13000);
    pending.set(id,{resolve,reject,timer});
    try{p.postMessage({op,id,...data});}
    catch{clearTimeout(timer);pending.delete(id);reject(Error('无法访问本机组件'));}
  });
}
async function catalog(){
  try{
    const result=await send('list');
    nodes=result.nodes;catalogError='';delay={};error='';
    if(active?.node && !nodes.some(n=>n.id===active.node))
      error='原节点已从配置移除，当前会话仍在运行。请切换节点。';
  }catch(e){catalogError=e.message;nodes=[];}
}
const setProxy=async value=>{
  const before=await readProxy();
  if(!own(before)&&before.levelOfControl!=='controllable_by_this_extension')throw Error('Chrome 代理由其他扩展或管理策略控制');
  await proxy.set({value,scope:'regular'});
  const after=await readProxy();
  if(!own(after) || after.value.mode!==value.mode ||
    (value.mode==='fixed_servers' && after.value.rules?.singleProxy?.port!==value.rules.singleProxy.port))
    throw Error('Chrome 未启用这条线路，请检查其他代理扩展');
};
async function release(){
  // Clear only our own contribution, even when a higher-priority extension masks it.
  await proxy.clear({scope:'regular'});
  active=null;guard=false;missed=0;error='';badge();monitor();
  if(testing&&port)await send('cancel').catch(()=>{});
  if(port)await send('disconnect').catch(()=>{});
}
async function protect(){
  // Do not silently fall back to direct when a running helper dies.
  active=null;monitor();
  const s=await readProxy();
  if(own(s)){
    guard=true;
    await setProxy(fixed(1)).catch(()=>{});
    error='内核意外停止。请选择节点重连，或点击电源恢复系统设置';
  }else{guard=false;error='Chrome 代理已由其他设置接管';}
  badge();push();
}
async function switchTo(node, settings=prefs){
  const direct=settings.mode==='direct';
  const item=nodes.find(n=>n.id===node);
  if(!direct && !item)throw Error('请先选择可用节点');
  const old=await readProxy();
  let prepared=null, changed=false;
  try{
    if(!direct){
      const academic=settings.mode==='rules'?settings.academic:null;
      prepared=await send('prepare',{node,mode:settings.mode,rules:settings.rules,fallback:settings.fallback,academic});
      if(academic&&prepared.siteRouting!==1)throw Error('请同时更新轻舟本机组件，再重新加载扩展');
    }
    changed=true;
    await setProxy(direct?{mode:'direct'}:fixed(prepared.port,settings));
    if(prepared)await send('commit',{port:prepared.port});
  }catch(e){
    if(changed && own(await readProxy())){
      if(own(old))await proxy.set({value:old.value,scope:'regular'});
      else await proxy.clear({scope:'regular'});
    }
    if(prepared && port)await send('abort').catch(()=>{});
    throw e;
  }
  active={node:direct?null:node,label:direct?'Chrome 直连':item.name,port:prepared?.port||0,mode:settings.mode};
  guard=false;missed=0;badge();
  if(direct&&port)await send('disconnect').catch(()=>{});
  await save({mode:settings.mode,last:direct?prefs.last:node,rules:settings.rules,fallback:settings.fallback,academic:settings.academic});
  monitor();
}
async function speed(ids,mb){
  const valid=new Set(nodes.map(node=>node.id));
  if(testing)throw Error('请先结束当前测速');
  if(!Array.isArray(ids)||!ids.length||ids.length>nodes.length||!ids.every(id=>valid.has(id))||
     ![1,4,10].includes(mb))throw Error('请选择有效的节点和测试大小');
  testing=[...new Set(ids)];
  download={current:testing[0],index:1,total:testing.length,mb};
  push();
  try { await send('speed',{nodes:testing,mb}); }
  catch(e){testing=null;download=null;throw e;}
}
async function measure(ids){
  if(testing)throw Error('请等待本轮测速结束');
  testing=ids;
  for(const id of ids)delete delay[id];
  push();
  try{await send('measure',{nodes:ids});}catch(e){testing=null;throw e;}
}
function monitor(){
  clearInterval(monitorTimer);
  if(!prefs.auto||!active?.node)return;
  monitorTimer=setInterval(()=>schedule(async()=>{
    if(!prefs.auto||!active?.node||testing||busy||!nodes.some(n=>n.id===active.node))return;
    const others=prefs.fav.filter(id=>id!==active.node&&nodes.some(n=>n.id===id));
    if(!others.length)return;
    await measure([active.node,...others.slice(0,5)]);
    const saved=active;
    const check=()=>{
      if(!prefs.auto||active!==saved||!port)return;
      if(testing){setTimeout(check,750);return;}
      if(delay[saved.node]>0){missed=0;return;}
      if(delay[saved.node]!==null || ++missed<2)return;
      const next=others.slice(0,5).filter(id=>delay[id]>0).sort((a,b)=>delay[a]-delay[b])[0];
      if(next)schedule(async()=>{
        if(active===saved && prefs.auto){await switchTo(next);push();}
      });
    };
    setTimeout(check,1000);
  }),180000);
}

async function command(m){
  if(m.op==='dismiss'){error='';push();return;}
  busy=true;error='';push();
  try{
    switch(m.op){
      case 'refresh': {
        if(testing)break;
        await catalog();
        // A provider can rotate its credentials without changing a node name.
        if(active?.node && nodes.some(n=>n.id===active.node))await switchTo(active.node);
        break;
      }
      case 'star': {
        if(!nodes.some(n=>n.id===m.id))break;
        const fav=prefs.fav.includes(m.id)?prefs.fav.filter(x=>x!==m.id):[...prefs.fav,m.id];
        await save({fav});break;
      }
      case 'connect':await switchTo(m.id,{...prefs,mode:prefs.mode==='direct'?'global':prefs.mode});break;
      case 'power':if(active||guard)await release();else await switchTo(nodes.find(n=>n.id===prefs.last)?.id||nodes[0]?.id);break;
      case 'mode':{
        if(!['global','rules','direct'].includes(m.mode))break;
        if(active) await switchTo(nodes.find(n=>n.id===prefs.last)?.id||nodes[0]?.id,{...prefs, mode:m.mode});
        else await save({mode:m.mode});
        break;
      }
      case 'rules': {
        const parsed=compile(m.data);
        parsed.academic=academicRoute(m.academic,parsed.rules,nodes);
        if(active?.mode==='rules')await switchTo(active.node,{...prefs,...parsed});
        else await save(parsed);
        await save({auto:!!m.auto});monitor();
        break;
      }
      case 'speed':await speed(m.ids,m.mb);break;
      case 'measure':if(Array.isArray(m.ids)&&m.ids.length)await measure(m.ids);break;
      case 'cancel':if(testing)await send('cancel');break;
    }
  }catch(e){error=e.message;}
  finally{busy=false;push();idle();}
}
schedule(async()=>{
  const stored=await chrome.storage.local.get('prefs');
  Object.assign(prefs,stored.prefs||{});
  const memory=await chrome.storage.session.get('rates');
  rates=memory.rates||{};
  const current=await readProxy();
  if(own(current)) {
    // A cold worker cannot trust a stale local port. Direct mode has no local port.
    if(current.value.mode==='direct')active={mode:'direct',port:0,node:null,label:'Chrome 直连'};
    else {guard=true;await protect();}
  }
  badge();
});
chrome.runtime.onStartup.addListener(()=>schedule(async()=>{if(!active||active.mode==='direct')await release();push();}));
chrome.runtime.onInstalled.addListener(()=>schedule(async()=>{if(!active||active.mode==='direct')await release();push();}));
chrome.runtime.onConnect.addListener(view=>{
  if(view.name!=='popup'||view.sender?.id!==chrome.runtime.id)return;
  views.add(view);clearTimeout(idleTimer);
  view.onMessage.addListener(m=>schedule(()=>command(m)));
  view.onDisconnect.addListener(()=>{views.delete(view);idle();});
  schedule(async()=>{
    if(!nodes.length&&!testing)await command({op:'refresh'});else push();
  });
});
proxy.onChange.addListener(()=>schedule(async()=>{
  if((active||guard)&&!own(await readProxy())){
    await release();error='其他设置已接管 Chrome 代理';push();
  }
}));
