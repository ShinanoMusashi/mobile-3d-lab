import assert from 'node:assert/strict';
import fs from 'node:fs';
class E {
 constructor(id='') {this.id=id;this.listeners={};this.value='';this.hidden=false;this.disabled=false;this.width=0;this.height=0;this.children=[];this.attrs={};this.textContent='';}
 addEventListener(n,f){this.listeners[n]=f}
 emit(n,e={}){return this.listeners[n]?.({button:0,preventDefault(){},...e})}
 append(...v){this.children.push(...v)}
 replaceChildren(...v){this.children=v}
 removeAttribute(n){delete this[n]}
 setPointerCapture(){}
 getBoundingClientRect(){return {left:100,top:50,width:960,height:720}}
 getContext(){return {drawImage(){},save(){},restore(){},fillRect(){},strokeRect(){}}}
}
const ids=['trajectory-start-frame','trajectory-end-frame','trajectory-load-frame','trajectory-run','trajectory-roi-canvas','trajectory-roi-fields','trajectory-frame-help','trajectory-status','trajectory-summary','trajectory-result','trajectory-download-image','trajectory-download-summary',...['x','y','width','height'].map(x=>'trajectory-roi-'+x)];
const elements=Object.fromEntries(ids.map(x=>[x,new E(x)]));
globalThis.document={querySelector(s){return elements[s.slice(1)]},createElement(n){return new E(n)}};
globalThis.window={location:{origin:'https://example.test'}};
const sessions = new Map(); globalThis.sessionStorage={setItem(k,v){sessions.set(k,v)},getItem(k){return sessions.get(k)??null},removeItem(k){sessions.delete(k)}};
globalThis.Image=class {naturalWidth=1920;naturalHeight=1440;async decode(){}};
let requestBody=null;let posted=0;let fetchLog=[];
globalThis.fetch=async (url,options={})=>{fetchLog.push(String(url));if(String(url).includes('/frame?'))return {ok:true,blob:async()=>new Blob(['fake'])};if(options.method==='POST'){posted++;requestBody=JSON.parse(options.body);return {ok:true,json:async()=>({jobId:'11111111-1111-1111-1111-111111111111',status:'queued'})}};return {ok:true,json:async()=>({status:'completed',summary:{seedCount:4,survivedCount:3,geometryCandidateCount:2,baselineMeters:.05,tracks:[{id:1,sourcePixel:[200,100],targetPixel:[300,200],maxForwardBackwardPx:.2,geometry:{epipolarPx:1,endpointReprojectionPx:1},geometricCandidate:true,additionalViews:[{frameIndex:668,valid:true,reprojectionErrorPx:1.234},{frameIndex:768,valid:false,reprojectionErrorPx:5}]},{id:2}],limitations:['test limit']},artifacts:{'tracks.png':'/api/scans/test/trajectory-diagnostic/11111111-1111-1111-1111-111111111111/artifacts/tracks.png','summary.json':'/api/scans/test/trajectory-diagnostic/11111111-1111-1111-1111-111111111111/artifacts/summary.json'}})}};
const source = fs.readFileSync(new URL('../m3l_backend/static/trajectory-diagnostic.js', import.meta.url), 'utf8');
const {createTrajectoryDiagnostic} = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
const ui=createTrajectoryDiagnostic();
ui.selectScan({id:'test',frameMetadataUrl:'/m'});
const frames=Array.from({length:151},()=>({trackingState:'normal',imageWidth:1920,imageHeight:1440}));
ui.setFrameMetadata({frames});
assert.equal(elements['trajectory-start-frame'].value,'0');assert.equal(elements['trajectory-end-frame'].value,'60');
elements['trajectory-load-frame'].emit('click');await new Promise(r=>setTimeout(r,10));
assert.equal(elements['trajectory-roi-canvas'].width,1920);
const canvas=elements['trajectory-roi-canvas'];
canvas.emit('pointerdown',{clientX:200,clientY:100,pointerId:4,pointerType:'touch'});canvas.emit('pointermove',{clientX:350,clientY:200,pointerId:4,pointerType:'touch'});canvas.emit('pointerup',{clientX:350,clientY:200,pointerId:4,pointerType:'touch'});
assert.equal(elements['trajectory-run'].disabled,false);
elements['trajectory-end-frame'].value='1'; elements['trajectory-end-frame'].emit('input'); assert.equal(elements['trajectory-run'].disabled,true);
elements['trajectory-end-frame'].value='60'; elements['trajectory-end-frame'].emit('input'); assert.equal(elements['trajectory-run'].disabled,false);
elements['trajectory-roi-width'].value='2'; elements['trajectory-roi-height'].value='2'; elements['trajectory-roi-width'].emit('input'); assert.equal(elements['trajectory-run'].disabled,true);
elements['trajectory-roi-width'].value='300'; elements['trajectory-roi-height'].value='200'; elements['trajectory-roi-width'].emit('input'); assert.equal(elements['trajectory-run'].disabled,false);
elements['trajectory-start-frame'].value='1'; elements['trajectory-start-frame'].emit('input'); assert.equal(elements['trajectory-run'].disabled,true);
elements['trajectory-start-frame'].value='0'; elements['trajectory-start-frame'].emit('input'); assert.equal(elements['trajectory-run'].disabled,false);
elements['trajectory-run'].emit('click');await new Promise(r=>setTimeout(r,10));
assert.deepEqual(requestBody,{startFrame:0,endFrame:60,polygon:[[200,100],[500,100],[500,300],[200,300]]});
assert.equal(posted,1);assert.equal(elements['trajectory-result'].hidden,false);assert.equal(elements['trajectory-download-summary'].hidden,false);
assert.ok(elements['trajectory-status'].textContent.includes('已完成'));
const descendants = e => [e, ...e.children.flatMap(descendants)];
const tableNodes = descendants(elements['trajectory-summary']);
assert.ok(tableNodes.some(e => e.textContent === '额外视角重投影（原图 px）'));
const row1 = tableNodes.find(e => e.id === 'tr' && e.children[0]?.textContent === '1');
const row2 = tableNodes.find(e => e.id === 'tr' && e.children[0]?.textContent === '2');
assert.equal(row1.children[6].textContent, '帧 668: 1.23 px；帧 768: 未知');
assert.equal(row2.children[6].textContent, '未知');
ui.selectScan({id:'next',frameMetadataUrl:'/m'});
assert.equal(elements['trajectory-result'].hidden,true);assert.equal(elements['trajectory-run'].disabled,true);
ui.selectScan({id:'test',frameMetadataUrl:'/m'}); await new Promise(r=>setTimeout(r,10));
assert.equal(elements['trajectory-result'].hidden,false); assert.ok(elements['trajectory-status'].textContent.includes('已完成'));
ui.selectScan({id:'next',frameMetadataUrl:'/m'});
globalThis.fetch=async()=>({ok:false,status:404});
ui.selectScan({id:'test',frameMetadataUrl:'/m'}); await new Promise(r=>setTimeout(r,10));
assert.ok(elements['trajectory-status'].textContent.includes('不可用')); assert.equal(sessions.has('m3l.trajectory-diagnostic.test'),false);
ui.selectScan({id:'busy',frameMetadataUrl:'/m'}); ui.setFrameMetadata({frames});
globalThis.fetch=async()=>({ok:false,status:429}); elements['trajectory-load-frame'].emit('click'); await new Promise(r=>setTimeout(r,10));
assert.ok(elements['trajectory-status'].textContent.includes('服务器正忙，请稍后重试'));
console.log('UI test passed: scaled touch ROI, invalid inputs, request, status, results, scan reset, saved-job restoration, expired-job recovery, busy server');
