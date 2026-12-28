import assert from 'node:assert/strict';
import fs from 'node:fs';
const code=fs.readFileSync(new URL('../extension/rules.js',import.meta.url));
const {compile,domains,fixed}=await import('data:text/javascript;base64,'+code.toString('base64'));
assert.deepEqual(domains('*.EXAMPLE.com\nexample.com, 例子.测试'),['example.com','xn--fsqu00a.xn--0zwm56d']);
for (const s of ['#foo','example.com:80','https://test.invalid/a','foo@bar.com','host.invalid/path','foo..invalid','xxx?token=test']) assert.throws(()=>domains(s));
assert.throws(()=>compile({fallback:'direct',block:'example.com',proxy:'example.com'}));
const p=compile({fallback:'proxy',direct:'example.com',block:'ads.example.com'});
assert.equal(p.rules[0].action,'block');
assert.equal(fixed(34567).rules.singleProxy.host,'127.0.0.1');
assert.throws(()=>fixed(0));
console.log('Domain rules, conflicts, IDN and local proxy tests passed.');

const exact=compile({fallback:'proxy',direct:'192.0.2.19',proxy:'192.0.2.20',block:'192.0.2.21'});
const local=fixed(12345,{mode:'rules',...exact}).rules.bypassList;
assert(local.includes('192.0.2.19'));
assert(!local.includes('192.0.2.20')&&!local.includes('192.0.2.21'));
assert(!fixed(12345,{mode:'global',...exact}).rules.bypassList.includes('192.0.2.19'));
for (const s of ['192.0.2.999','192.0.2.4:80','*.192.0.2.4','192.0.2.0/24','0x7f000001','127.1']) assert.throws(()=>domains(s));
console.log('IPv4 exact bypass passed.');

const {academicRoute}=await import('data:text/javascript;base64,'+code.toString('base64'));
const nodes=[{id:'one'},{id:'two'}];
const example={hosts:'scholar.google.com\nSCHOLAR.GOOGLE.COM.HK',primary:'one',backup:'two'};
const academic=academicRoute(example,exact.rules,nodes);
assert.deepEqual(academic.hosts,['scholar.google.com','scholar.google.com.hk']);
assert.equal(academicRoute(null,[],nodes),null);
assert.equal(academicRoute({...example,backup:''},[],nodes).backup,null);
assert(fixed(3333,{...exact,mode:'rules',academic}).rules.bypassList.includes('192.0.2.19'));
for(const invalid of [{primary:''},{primary:'three'},{backup:'one'},{backup:'three'},...['','*.example.org','localhost','192.0.2.19','https://example.org','x.local','example.org:99'].map(hosts=>({hosts}))])
  assert.throws(()=>academicRoute({...example,...invalid},[],nodes));
for(const action of ['direct','block'])
  assert.throws(()=>academicRoute(example,[{host:'google.com',action}],nodes));
assert.deepEqual(academicRoute(example,[{host:'google.com',action:'proxy'}],nodes),academic);
console.log('Academic route defaults, validation, inherited conflicts, matching and bypass passed.');
