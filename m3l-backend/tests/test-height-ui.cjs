const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path'), vm=require('node:vm');
const handlers={}, elements=new Map();
class Element {
  constructor(){this.children=[];this.value='';this.disabled=false;this.hidden=false;this.style={};}
  addEventListener(type,fn){handlers[this.id+':'+type]=fn;}
  replaceChildren(){this.children=[];this.value='';}
  append(...children){this.children.push(...children);if(!this.value && children[0]?.value)this.value=children[0].value;}
  setPointerCapture(){}
  getBoundingClientRect(){return {left:0,top:0,width:100,height:100};}
  getContext(){return {drawImage(){},save(){},restore(){},fillRect(){},strokeRect(){}};}
}
const document={querySelector(s){if(!elements.has(s)){const el=new Element();el.id=s;elements.set(s,el);}return elements.get(s);},createElement(){return new Element();}};
class Image{constructor(){this.naturalWidth=100;this.naturalHeight=100;}async decode(){}}
class LocalURL extends URL{} LocalURL.createObjectURL=()=> 'blob:local';LocalURL.revokeObjectURL=()=>{};
const calls=[], response=data=>({ok:true,json:async()=>data,blob:async()=>({})}); let wait;
const ctx=vm.createContext({document,URL:LocalURL,Image,fetch:async(url,opts)=>{
 if(opts?.method==='POST'){calls.push({url,body:JSON.parse(opts.body)});if(wait)return new Promise(resolve=>{wait=resolve;});return response({report:{frameMedianMeters:.2,frameMinimumMeters:-.01,frameMaximumMeters:.21,referenceComparison:{differenceCm:-1},frames:[{frameIndex:1,heightProxyMeters:-.01,warning:'顶部低于支撑面，请检查选区和坐标。'}]},frames:calls.at(-1).body.regions.map(x=>({frameIndex:x.frameIndex,overlayDataUrl:'data:image/png;base64,YQ=='}))});}
 return response({});
}});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../m3l_backend/static/height-diagnostic.js'),'utf8').replace('export function','function'),ctx);
const ui=vm.runInContext('createHeightDiagnostic()',ctx), el=id=>elements.get('#'+id), fire=(id,type,event={})=>handlers['#'+id+':'+type](event);
async function load(index){el('height-frame').value=String(index);fire('height-frame','change');await fire('height-load','click');}
function draw(mode,x,y,w,h){el('height-region').value=mode;fire('height-canvas','pointerdown',{button:0,pointerId:1,clientX:x,clientY:y,preventDefault(){}});fire('height-canvas','pointerup',{pointerId:1,clientX:x+w,clientY:y+h});}
(async()=>{
 ui.selectScan({id:'scan'});ui.selectJob({jobId:'job',frameIndices:[1,2,3]});
 await load(1);draw('top',20,20,20,20);assert.equal(el('height-run').disabled,true);
 draw('support',50,50,15,15);assert.equal(el('height-run').disabled,false);
 await load(2);draw('top',20,20,20,20);assert.equal(el('height-run').disabled,true);fire('height-clear','click');assert.equal(el('height-run').disabled,false);
 el('height-reference').value='21';await fire('height-run','click');
 assert.equal(calls[0].url,'/api/scans/scan/da3-reconstruction/job/height-diagnostic');assert.equal(calls[0].body.referenceHeightCm,21);assert.equal(calls[0].body.regions.length,1);assert.equal(calls[0].body.regions[0].frameIndex,1);
 assert.equal(el('height-summary').children[1].textContent.includes('20.00 cm'),true);assert.equal(el('height-overlays').children.length,2);
 assert.ok(el('height-summary').children.some(x=>x.textContent.includes('帧 1：-1.00 cm；警告')));
 assert.ok(el('height-summary').children.some(x=>x.textContent.includes('彼此相关')));
 const download=el('height-summary').children.at(-1);assert.equal(download.download,'height-diagnostic.json');assert.ok(download.href.startsWith('data:application/json;'));
 el('height-reference').value='-1';await fire('height-run','click');assert.equal(calls.length,1);assert.match(el('height-status').textContent,/大于零/);
 el('height-reference').value='';wait=true;const pending=fire('height-run','click');await new Promise(r=>setImmediate(r));ui.selectScan({id:'other'});wait(response({report:{frameMedianMeters:1},frames:[]}));await pending;assert.equal(el('height-summary').children.length,0);assert.match(el('height-status').textContent,/请选择/);
 console.log('Height UI: per-frame annotations, optional reference, output, invalid and stale responses passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
