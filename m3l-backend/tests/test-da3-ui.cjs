const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const handlers = {}, elements = new Map(), timers = [];
class Element {
  constructor() { this.value=''; this.textContent=''; this.hidden=false; this.disabled=false; this.children=[]; }
  addEventListener(type, fn) { handlers[this.id+':'+type] = fn; }
  removeAttribute(name) { delete this[name]; }
  replaceChildren() { this.children=[]; }
  append(child) { this.children.push(child); }
}
const document = {querySelector(selector) {
  if (!elements.has(selector)) { const element=new Element(); element.id=selector; elements.set(selector,element); }
  return elements.get(selector);
},createElement(){return new Element()}};
let fetchImpl, historyItems=[], historyImpl;
const context=vm.createContext({document,URL,window:{location:{origin:'http://127.0.0.1:8000'}},
  fetch(...args){return args[0].endsWith('/history') ? (historyImpl ? historyImpl(...args) : Promise.resolve(response(200,{jobs:historyItems}))) : fetchImpl(...args)},
  setTimeout(fn,ms){const t={fn,ms};timers.push(t);return t},clearTimeout(t){const i=timers.indexOf(t);if(i>=0)timers.splice(i,1)},console});
const source=fs.readFileSync(path.join(__dirname,'../m3l_backend/static/da3-reconstruction.js'),'utf8').replace('export function','function');
vm.runInContext(source,context);
const tick=()=>new Promise(r=>setImmediate(r));
const el=id=>elements.get('#'+id);
const response=(code,body)=>({status:code,ok:code>=200&&code<300,json:async()=>body});
const scan={id:'scan-a',frameMetadataUrl:'/meta'};
const job='11111111-1111-4111-8111-111111111111';
const goodUrl=`/api/scans/scan-a/da3-reconstruction/${job}/point-cloud`;
let available=[], selected=[];
context.hooks={onAvailable:url=>available.push(url),onView:(url,scan)=>selected.push([url,scan.id])};
const ui=vm.runInContext('createDA3Reconstruction(hooks)',context);

(async()=>{
  let submitted;
  fetchImpl=async(url,options)=>{
    if (options?.method==='POST') { submitted=JSON.parse(options.body); return response(202,{status:'queued'}); }
    return response(200,{status:'unavailable'});
  };
  ui.selectScan(scan); await tick();await tick();
  assert.equal(el('da3-frame-indices').disabled,false);
  assert.equal(el('da3-start').disabled,false);
  await handlers['#da3-start:click']();await tick();await tick();
  assert.deepEqual(submitted,{}); // blank explicitly asks backend to auto-select
  el('da3-frame-indices').value='678, 718, 758, 837'; handlers['#da3-frame-indices:input']();
  assert.equal(el('da3-start').disabled,false);
  await handlers['#da3-start:click']();await tick();await tick();
  assert.deepEqual(submitted,{frameIndices:[678,718,758,837]});
  for (const bad of ['1, 1, 3','1, 2','-1, 2, 3','1,,2,3','1.5,2,3','1,2,3,4,5,6']) {
    el('da3-frame-indices').value=bad; handlers['#da3-frame-indices:input']();
    assert.equal(el('da3-start').disabled,true,`must reject ${bad}`);
  }
  el('da3-frame-indices').value='1 2 3';handlers['#da3-frame-indices:input']();
  fetchImpl=async(_url,options)=>options?.method==='POST'?response(409,{detail:'已有任务正在运行'}):response(200,{status:'unavailable'});
  await handlers['#da3-start:click']();await tick();
  assert.match(el('da3-status').textContent,/已有任务正在运行/);
  assert.equal(el('da3-start').disabled,false);

  historyItems=[{status:'completed',jobId:job,pointCloudUrl:goodUrl,frameIndices:[678,718,758,837]}];
  fetchImpl=async()=>response(200,historyItems[0]);
  ui.selectScan(scan);await tick();await tick();
  assert.equal(el('view-da3').disabled,false);
  assert.equal(el('da3-download').hidden,false);
  assert.match(el('da3-status').textContent,/678、718、758、837/);
  assert.equal(el('da3-start').hidden,false); // new job may coexist with old artifacts
  assert.ok(available.some(url=>url?.includes(job)));
  handlers['#view-da3:click']();assert.equal(selected[0][1],scan.id);

  // A new job leaves the previous cloud available while queued, then offers its own result.
  const nextJob='22222222-2222-4222-8222-222222222222';
  let completed=false;
  fetchImpl=async(_url,options)=>options?.method==='POST'?response(202,{status:'queued'}):
    completed?response(200,{status:'completed',jobId:nextJob,pointCloudUrl:goodUrl.replace(job,nextJob),frameIndices:[2,4,6]}):response(200,{status:'queued'});
  await handlers['#da3-start:click']();await tick();await tick();
  assert.equal(el('view-da3').disabled,false);
  assert.match(el('da3-status').textContent,/上一份/);
  assert.ok(timers.length);
  historyItems=[{status:'completed',jobId:nextJob,pointCloudUrl:goodUrl.replace(job,nextJob),frameIndices:[2,4,6]},...historyItems];
  completed=true;timers.shift().fn();await tick();await tick();
  assert.match(el('da3-status').textContent,/2、4、6/);
  assert.ok(available.at(-1).includes(job)); // user was viewing previous job
  assert.equal(el('da3-history').value,job);
  assert.equal(el('da3-history').children.length,2);
  el('da3-history').value=nextJob; handlers['#da3-history:change']();
  assert.ok(available.at(-1).includes(nextJob));
  assert.ok(el('da3-download').href.includes(nextJob));
  handlers['#view-da3:click'](); assert.ok(selected.at(-1)[0].includes(nextJob));

  for(const bad of ['https://evil.example/api/scans/scan-a/da3-reconstruction/'+job+'/point-cloud',goodUrl+'?x=1',goodUrl.replace(job,'22222222-2222-4222-8222-222222222222')]) {
    historyItems=[];
    fetchImpl=async()=>response(200,{status:'completed',jobId:job,pointCloudUrl:bad});
    ui.selectScan(scan);await tick();await tick();
    assert.equal(el('view-da3').disabled,true);assert.equal(el('da3-download').hidden,true);
  }
  // A fresh visit defaults to the newest completed history, even with a job running.
  historyItems=[{status:'completed',jobId:nextJob,pointCloudUrl:goodUrl.replace(job,nextJob),frameIndices:[2,4,6]},
    {status:'completed',jobId:job,pointCloudUrl:goodUrl,frameIndices:[678,718,758,837]}];
  fetchImpl=async()=>response(200,{status:'running'});
  ui.selectScan(scan);await tick();await tick();
  assert.equal(el('da3-history').value,nextJob);
  assert.ok(el('da3-download').href.includes(nextJob));
  assert.equal(el('view-da3').disabled,false);
  // An old history response must not leak into a newly selected scan.
  let resolveHistory;
  const jobB='33333333-3333-4333-8333-333333333333';
  const urlB=`/api/scans/scan-b/da3-reconstruction/${jobB}/point-cloud`;
  historyImpl=url=>url.includes('scan-a')?new Promise(resolve=>{resolveHistory=resolve}):Promise.resolve(response(200,{jobs:[{status:'completed',jobId:jobB,frameIndices:[3,4,5],pointCloudUrl:urlB}]}));
  ui.selectScan(scan);await tick();
  ui.selectScan({id:'scan-b',frameMetadataUrl:'/meta'});await tick();await tick();
  assert.equal(el('da3-history').value,jobB);
  resolveHistory(response(200,{jobs:historyItems}));await tick();await tick();
  assert.equal(el('da3-history').value,jobB);
  assert.ok(el('da3-download').href.includes(jobB));
  historyImpl=undefined; historyItems=[];
  let resolveOld;
  fetchImpl=url=>url.includes('scan-a')?new Promise(resolve=>{resolveOld=resolve}):Promise.resolve(response(200,{status:'unavailable'}));
  ui.selectScan(scan);await tick();
  ui.selectScan({id:'scan-b',frameMetadataUrl:'/meta'});await tick();await tick();
  resolveOld(response(200,{status:'completed',jobId:job,pointCloudUrl:goodUrl}));await tick();await tick();
  assert.equal(el('view-da3').disabled,true);
  assert.equal(el('da3-download').hidden,true);
  console.log('DA3 UI: auto/manual selection, polling, conflicts, safe URLs and stale scans passed');
})().catch(error=>{console.error(error);process.exitCode=1});
