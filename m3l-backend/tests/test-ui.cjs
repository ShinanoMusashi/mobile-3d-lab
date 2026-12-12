const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const handlers = {};
class Element {
  constructor(id) { this.id=id; this.hidden=false; this.disabled=false; this.dataset={}; this.classList={toggle(){}}; this.attributes={}; }
  addEventListener(type, fn) { handlers[this.id+':'+type]=fn; }
  removeAttribute(name) { delete this[name]; delete this.attributes[name]; }
  setAttribute(name, value) { this.attributes[name]=value; }
  querySelectorAll() { return []; }
}
const elements = new Map();
const document = { querySelector(sel) { if (!elements.has(sel)) elements.set(sel,new Element(sel)); return elements.get(sel); } };
const calls=[]; let fetchImpl, da3Hooks;
const timers=[];
const context=vm.createContext({
 document, URL, AbortController, window:{location:{origin:'http://127.0.0.1:8000'}},
 setTimeout(fn,ms){let x={fn,ms};timers.push(x);return x;}, clearTimeout(){},
 fetch(...args){return fetchImpl(...args)}, performance:{now:()=>0}, ResizeObserver:class {observe(){}},
 PathScene:class { resize(){} setMode(mode){calls.push('mode:'+mode)} clearPointCloud(){calls.push('clear')} setPointCloud(data){calls.push('cloud:'+data.count)} },
 createTrajectoryDiagnostic(){return {selectScan(){},setFrameMetadata(){},metadataError(){}}},
 createDA3Object(){return {selectScan(){},selectJob(){}}},
 createHeightDiagnostic(){return {selectScan(){},selectJob(){}}},
 createDA3Reconstruction(hooks){da3Hooks=hooks;return {selectScan(){}}},
 captureFrames(){}, frameTimes(){return []}, markStableFrames(){}, samplesWithPosition(){return []},
 parsePointCloud(buffer){if (buffer==='bad') throw Error('损坏');return buffer==='da3'?{count:42,displayed:42}:{count:864000,displayed:432000}},
 async readPointCloud(response){return response.payload}, console
});
let source=fs.readFileSync(process.argv[2] || path.join(__dirname,'../m3l_backend/static/preview.js'),'utf8').replace(/^import .*;\n/gm,'').replace('void refreshScans();','');
vm.runInContext(source,context);
const exec=(s)=>vm.runInContext(s,context); const el=id=>elements.get('#'+id); const tick=()=>new Promise(r=>setImmediate(r));
const response=(status,data)=>({status,ok:status>=200&&status<300,json:async()=>data,payload:data});
(async()=>{
 exec("selectedId='a'");
 fetchImpl=async url=>url.endsWith('/point-cloud')? response(200,'good') : response(200,{status:'completed',pointCloudUrl:'/api/scans/a/reconstruction/point-cloud'});
 exec("beginReconstructionUpdates({id:'a',frameMetadataUrl:'/meta'})");
 await tick();await tick();
 assert.equal(el('reconstruction-download').hidden,false);
 assert.equal(el('view-cloud').disabled,false);
 assert.equal(el('view-cloud').attributes['aria-pressed'],'true');
 assert.match(el('cloud-view-status').textContent,/432,000.*864,000/);
 assert.ok(calls.includes('cloud:864000'));
 handlers['#view-path:click']();
 assert.equal(el('view-path').attributes['aria-pressed'],'true');
 handlers['#view-cloud:click']();
 assert.equal(el('view-cloud').attributes['aria-pressed'],'true');
 let resolveDeferred;
 fetchImpl=(url)=>url.endsWith('/point-cloud') ? new Promise(r=>resolveDeferred=r) : Promise.resolve(response(200,{status:'completed',pointCloudUrl:'/api/scans/choice/reconstruction/point-cloud'}));
 exec("selectedId='choice'; beginReconstructionUpdates({id:'choice',frameMetadataUrl:'/meta'})");
 await tick();await tick();
 handlers['#view-path:click']();
 resolveDeferred(response(200,'good')); await tick();await tick();
 assert.equal(el('view-path').attributes['aria-pressed'],'true');
 assert.equal(el('view-cloud').disabled,false);
 let resolveOld;
 fetchImpl=(url)=>url.includes('/old/')&&url.endsWith('/point-cloud') ? new Promise(r=>resolveOld=r) : url.includes('/old/') ? Promise.resolve(response(200,{status:'completed',pointCloudUrl:'/api/scans/old/reconstruction/point-cloud'})) : Promise.resolve(response(200,{status:'running'}));
 exec("selectedId='old'; beginReconstructionUpdates({id:'old',frameMetadataUrl:'/meta'})");
 await tick();await tick();
 exec("selectedId='new'; beginReconstructionUpdates({id:'new',frameMetadataUrl:'/meta'})");
 await tick();await tick();
 const before=calls.filter(x=>x==='cloud:864000').length;
 resolveOld(response(200,'good')); await tick();await tick();
 assert.equal(calls.filter(x=>x==='cloud:864000').length,before);
 assert.match(el('reconstruction-status').textContent,/正在生成/);
 assert.equal(el('view-cloud').disabled,true);
 exec("selectedId='bad'");
 fetchImpl=async url=>url.endsWith('/point-cloud') ? response(200,'bad') : response(200,{status:'completed',pointCloudUrl:'/api/scans/bad/reconstruction/point-cloud'});
 exec("beginReconstructionUpdates({id:'bad',frameMetadataUrl:'/meta'})"); await tick();await tick();
 assert.match(el('cloud-view-status').textContent,/加载失败/);
 assert.equal(el('view-cloud').textContent,'重试载入点云');
 assert.equal(el('reconstruction-download').hidden,false);
 fetchImpl=async url=>url.endsWith('/point-cloud') ? response(200,'good') : response(200,{status:'completed',pointCloudUrl:'/api/scans/bad/reconstruction/point-cloud'});
 handlers['#view-cloud:click'](); await tick();await tick();
 assert.equal(el('view-cloud').attributes['aria-pressed'],'true');
 // Reselecting the already visible DA2 cloud must cancel a pending DA3 load.
 let resolvePendingDA3;
 const currentlySelected={id:'bad',frameMetadataUrl:'/meta'};
 const pendingUrl='http://127.0.0.1:8000/api/scans/bad/da3-reconstruction/11111111-1111-4111-8111-111111111111/point-cloud';
 da3Hooks.onAvailable(pendingUrl);
 fetchImpl=()=>new Promise(r=>resolvePendingDA3=r);
 da3Hooks.onView(pendingUrl,currentlySelected);await tick();
 handlers['#view-cloud:click']();
 const da3BeforeCancel=calls.filter(x=>x==='cloud:42').length;
 resolvePendingDA3(response(200,'da3'));await tick();await tick();
 assert.equal(calls.filter(x=>x==='cloud:42').length,da3BeforeCancel);
 assert.equal(el('view-cloud').attributes['aria-pressed'],'true');
 assert.match(el('cloud-view-status').textContent,/864,000/);
 // A DA3 selection must cancel a slower DA2 load; completion must not overwrite it.
 let resolveSlowDA2;
 fetchImpl=(url)=>url.includes('/reconstruction/point-cloud') ? new Promise(r=>resolveSlowDA2=r) : Promise.resolve(response(200,{status:'completed',pointCloudUrl:'/api/scans/switch/reconstruction/point-cloud'}));
 exec("selectedId='switch'; beginReconstructionUpdates({id:'switch',frameMetadataUrl:'/meta'})");
 await tick();await tick();
 const da3Url='http://127.0.0.1:8000/api/scans/switch/da3-reconstruction/11111111-1111-4111-8111-111111111111/point-cloud';
 da3Hooks.onAvailable(da3Url);
 fetchImpl=async()=>response(200,'da3');
 da3Hooks.onView(da3Url,{id:'switch'}); await tick();await tick();
 assert.equal(el('view-da3').attributes['aria-pressed'],'true');
 assert.equal(el('view-cloud').attributes['aria-pressed'],'false');
 resolveSlowDA2(response(200,'good')); await tick();await tick();
 assert.equal(el('view-da3').attributes['aria-pressed'],'true');
 assert.equal(calls.at(-1),'mode:cloud');
 assert.ok(calls.includes('cloud:42'));
 // Changing selected history while its old cloud loads cancels that stale load.
 let resolveOldVersion;
 const thirdUrl=da3Url.replace('111111111111','333333333333');
 const fourthUrl=da3Url.replace('111111111111','444444444444');
 fetchImpl=()=>new Promise(r=>resolveOldVersion=r);
 da3Hooks.onAvailable(thirdUrl); da3Hooks.onView(thirdUrl,{id:'switch'});await tick();
 da3Hooks.onAvailable(fourthUrl);
 const beforeOldVersion=calls.filter(x=>x==='cloud:42').length;
 resolveOldVersion(response(200,'da3'));await tick();await tick();
 assert.equal(calls.filter(x=>x==='cloud:42').length,beforeOldVersion);
 assert.equal(el('view-da3').disabled,false);
 assert.match(el('view-da3').textContent,/所选/);
 // Switching scan while DA3 loads must discard the stale result.
 let resolveOldDA3;
 fetchImpl=()=>new Promise(r=>resolveOldDA3=r);
 da3Hooks.onView(da3Url,{id:'switch'}); // already loaded; select another URL to force a reload
 const otherUrl=da3Url.replace('111111111111','222222222222');
 da3Hooks.onAvailable(otherUrl); da3Hooks.onView(otherUrl,{id:'switch'}); await tick();
 const staleDA3=resolveOldDA3;
 fetchImpl=async()=>response(200,{status:'running'});
 exec("selectedId='newer'; beginReconstructionUpdates({id:'newer',frameMetadataUrl:'/meta'})");
 const countBefore=calls.filter(x=>x==='cloud:42').length;
 staleDA3(response(200,'da3')); await tick();await tick();
 assert.equal(calls.filter(x=>x==='cloud:42').length,countBefore);
 console.log('UI: auto-load, mode switching, stale load cancellation, failure and retry passed');
})().catch(error=>{console.error(error);process.exitCode=1});
