const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const handlers = {}, elements = new Map();
class Element {
  constructor() { this.children=[]; this.value=''; this.hidden=false; this.disabled=false; this.checked=false; this.style={}; }
  addEventListener(type,fn) { handlers[this.id+':'+type]=fn; }
  replaceChildren() { this.children=[]; this.value=''; }
  append(...children) { this.children.push(...children); if (!this.value && children[0]?.value) this.value=children[0].value; }
  removeAttribute(name) { delete this[name]; }
  setPointerCapture() {}
  getBoundingClientRect() { return {left:0,top:0,width:100,height:100}; }
  getContext() { return {drawImage(){},save(){},restore(){},fillRect(){},strokeRect(){}}; }
}
const document={querySelector(sel){if(!elements.has(sel)){const el=new Element();el.id=sel;elements.set(sel,el);}return elements.get(sel);},createElement(){return new Element();}};
const origin='http://localhost'; const jobId='11111111-1111-4111-8111-111111111111'; const objectId='22222222-2222-4222-8222-222222222222';
const calls=[]; let holdPreview, holdHistory, viewCalls=[], historyItems=[];
const response=data=>({ok:true,status:200,json:async()=>data,blob:async()=>({})});
class Image { constructor(){this.naturalWidth=100;this.naturalHeight=100;} async decode(){} }
class LocalURL extends URL {} LocalURL.createObjectURL=()=> 'blob:local'; LocalURL.revokeObjectURL=()=>{};
const context=vm.createContext({document,URL:LocalURL,Image,window:{location:{origin}},fetch:async(url,opts)=>{
 if(!opts?.method) { if (url.endsWith('/history')) { if (holdHistory) return new Promise(resolve=>holdHistory=resolve); return response({objects:historyItems}); } return response({}); }
 if(opts?.method==='DELETE') { calls.push({url,method:'DELETE'}); return response({}); }
 calls.push({url,body:JSON.parse(opts.body)});
 if(url.endsWith('/object-preview')) {
   if(holdPreview)return new Promise(resolve=>holdPreview=resolve);
   return response({previewId:objectId,frames:[1,2,3].map(frameIndex=>({frameIndex,overlayDataUrl:'data:image/png;base64,YQ=='}))});
 }
 return response({objectId,pointCloudUrl:`/api/scans/s/da3-reconstruction/${jobId}/object-reconstruction/${objectId}/point-cloud`,supportedPointCloudUrl:`/api/scans/s/da3-reconstruction/${jobId}/object-reconstruction/${objectId}/supported-point-cloud`,report:{totalPoints:99}});
}});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../m3l_backend/static/da3-object.js'),'utf8').replace('export function','function'),context);
context.hooks={onView:(...args)=>viewCalls.push(args)}; const ui=vm.runInContext('createDA3Object(hooks)',context);
const el=id=>elements.get('#'+id); const fire=(id,type,event={})=>handlers['#'+id+':'+type](event); const tick=()=>new Promise(r=>setImmediate(r));
async function frameBox(index) {
 el('object-frame').value=String(index); fire('object-frame','change'); await fire('object-load','click');
 fire('object-canvas','pointerdown',{button:0,pointerId:1,clientX:10,clientY:20,preventDefault(){}});
 fire('object-canvas','pointerup',{pointerId:1,clientX:70,clientY:90});
}
(async()=>{
 ui.selectScan({id:'s'});ui.selectJob({jobId,frameIndices:[1,2,3]});
 await frameBox(1); await frameBox(2); assert.equal(el('object-preview').disabled,true);
 await frameBox(3); assert.equal(el('object-preview').disabled,false); await fire('object-preview','click'); await tick();
 assert.equal(calls[0].body.regions.length,3); assert.ok(Math.abs(calls[0].body.regions[0].rect[0]-.1)<1e-8);
 assert.equal(el('object-confirm').disabled,false); assert.equal(el('object-generate').disabled,true);
 el('object-confirm').checked=true;fire('object-confirm','change');await fire('object-generate','click');await tick();
 assert.equal(calls[1].body.previewId,objectId);assert.equal(el('object-view').hidden,false); assert.equal(el('object-view-supported').hidden,false);
 fire('object-view-supported','click');assert.match(viewCalls[0][0],/supported-point-cloud$/);
 await frameBox(2); assert.equal(el('object-confirm').checked,false);assert.equal(el('object-generate').disabled,true);assert.equal(el('object-view').hidden,false);assert.ok(calls.some(c=>c.method==='DELETE' && c.url.endsWith('/object-preview/'+objectId)));
 historyItems=[{objectId,pointCloudUrl:`/api/scans/s/da3-reconstruction/${jobId}/object-reconstruction/${objectId}/point-cloud`,supportedPointCloudUrl:null,report:{totalPoints:50}}];
 ui.selectScan({id:'s'});ui.selectJob({jobId,frameIndices:[1,2,3]});await tick();await tick();assert.equal(el('object-history-controls').hidden,false);assert.equal(el('object-view').hidden,false);assert.equal(el('object-view-supported').hidden,true);
 await frameBox(1);await frameBox(2);await frameBox(3);
 holdPreview=true;const pending=fire('object-preview','click');await tick();ui.selectScan({id:'different'});holdPreview(response({previewId:objectId,frames:[]}));await pending;
 assert.equal(el('object-confirm').disabled,true); assert.match(el('object-status').textContent,/请选择/);
 holdPreview=null;holdHistory=true;ui.selectScan({id:'s'});ui.selectJob({jobId,frameIndices:[1,2,3]});await tick();ui.selectScan({id:'new'});holdHistory(response({objects:historyItems}));await tick();assert.equal(el('object-history-controls').hidden,true);assert.equal(el('object-view').hidden,true);
 console.log('DA3 object UI: all frame selection, explicit review, output URLs, invalidation and stale response passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
