// Accept DNS names and literal IPv4 addresses. Disallow URL credentials, paths, ports and rule syntax.
function ipv4(host){
  const parts = host.split('.');
  return parts.length===4 && parts.every(x=>/^(0|[1-9][0-9]{0,2})$/u.test(x)&&Number(x)<256);
}

export function domains(text) {
  const names = [];
  for (const token of text.split(/[\s，,]+/u).filter(Boolean)) {
    const s = token.toLowerCase().replace(/^\*\./u,'').replace(/\.$/u,'');
    if (!s || /[\/\\@:#?%\[\]]/u.test(s)) throw Error('只填域名，不含网址、端口或路径');
    let host;
    try { host = new URL('https://' + s).hostname; } catch { throw Error('请检查域名拼写'); }
    if (!host || host.length>253 || !host.split('.').every(l=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/u.test(l)))
      throw Error('域名格式无效，例如 example.com');
    if(ipv4(host) && (s!==host || token.startsWith('*.'))) throw Error('请使用完整的四段 IPv4 地址');
    if (!names.includes(host)) names.push(host);
  }
  return names;
}

export function compile(input) {
  if (!['proxy','direct'].includes(input.fallback)) throw Error('请选择默认线路');
  const seen = new Set(), rules = [];
  for (const action of ['proxy','direct','block']) {
    for (const host of domains(input[action] || '')) {
      if (seen.has(host)) throw Error('同一个域名不能设置多种操作');
      seen.add(host);
      rules.push({host,action});
    }
  }
  if (rules.length>300) throw Error('最多支持 300 条规则');
  // Specific names precede parent domains.
  rules.sort((a,b)=>b.host.length-a.host.length);
  return {rules, fallback:input.fallback};
}

export function academicRoute(input,rules,nodes){
  if(!input)return null;
  if(typeof input.hosts!=='string'||input.hosts.includes('*'))throw Error('学术网站只接受完整域名，不含通配符');
  const hosts=domains(input.hosts);
  if(!hosts.length||hosts.length>20)throw Error('请填写 1 到 20 个学术网站域名');
  for(const h of hosts){
    if(ipv4(h)||!h.includes('.')||h.endsWith('.local')||h.endsWith('.localhost'))
      throw Error('学术网站只接受完整域名');
    if(rules.some(r=>r.action!=='proxy'&&(r.host===h||h.endsWith('.'+r.host))))
      throw Error('学术网站与直连或拦截规则冲突，请检查 '+h);
  }
  const {primary,backup}=input;
  if(!nodes.some(n=>n.id===primary))throw Error('请选择用过且能正常检索的首选节点');
  if(backup&&!nodes.some(n=>n.id===backup))throw Error('请重新选择备用节点');
  if(primary===backup)throw Error('请选择不同的首选和备用节点');
  return {hosts,primary,backup:backup||null};
}

export function fixed(port, settings={}) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('本地端口无效');
  // Only the literal IPs the user explicitly marked direct in rule mode.
  const direct=settings.mode==='rules' ? (settings.rules||[])
    .filter(r=>r.action==='direct' && ipv4(r.host)).map(r=>r.host) : [];
  return {mode:'fixed_servers',rules:{
    singleProxy:{scheme:'http',host:'127.0.0.1',port},
    bypassList:['<local>','localhost','*.localhost','*.local','127.0.0.0/8','[::1]','10.0.0.0/8',
      '172.16.0.0/12','192.168.0.0/16','169.254.0.0/16','fc00::/7','fe80::/10',...new Set(direct)]
  }};
}
