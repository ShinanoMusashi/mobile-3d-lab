/** Reviewable height proxy from annotated cap and supporting surface regions. */
export function createHeightDiagnostic() {
  const frame = document.querySelector('#height-frame');
  const load = document.querySelector('#height-load');
  const region = document.querySelector('#height-region');
  const clear = document.querySelector('#height-clear');
  const reference = document.querySelector('#height-reference');
  const run = document.querySelector('#height-run');
  const canvas = document.querySelector('#height-canvas');
  const selection = document.querySelector('#height-selection');
  const status = document.querySelector('#height-status');
  const summary = document.querySelector('#height-summary');
  const overlays = document.querySelector('#height-overlays');
  const ctx = canvas.getContext('2d');
  let scan = null, job = null, image = null, loaded = null, drawing = null, regions = new Map(), token = 0, busy = false;
  const complete = () => [...regions.values()].filter(x => x.topRect && x.supportRect).length;
  const partial = () => [...regions.values()].some(x => !x.topRect || !x.supportRect);
  function update() {
    const eligible = !!scan && !!job;
    frame.disabled = load.disabled = reference.disabled = !eligible || busy;
    region.disabled = !image || busy; clear.disabled = loaded === null || busy || !regions.has(loaded);
    run.disabled = !eligible || busy || !complete() || partial();
    const selected = loaded === null ? null : regions.get(loaded);
    selection.textContent = eligible ? `已完成 ${complete()} 帧；${partial() ? '还有帧只标注了一个区域，请补全或清除。' : ''}${loaded === null ? '' : ` 当前帧 ${loaded}：顶部${selected?.topRect ? '已选' : '未选'}，支撑面${selected?.supportRect ? '已选' : '未选'}。`} 顶部框为蓝色，支撑面框为橙色。` : '';
  }
  function invalidate() { summary.replaceChildren(); overlays.replaceChildren(); }
  function reset() {
    token++; busy = false; image = null; loaded = null; drawing = null; regions = new Map();
    frame.replaceChildren(); reference.value = ''; canvas.hidden = true; invalidate(); update();
  }
  function selectScan(next) { reset(); scan = next; job = null; status.textContent = '请选择已完成的 DA3 版本。'; update(); }
  function selectJob(entry) {
    const valid = entry && typeof entry.jobId === 'string' && Array.isArray(entry.frameIndices) && entry.frameIndices.length >= 3 && entry.frameIndices.length <= 5;
    if ((valid ? entry.jobId : null) === (job?.jobId || null)) return;
    reset(); job = valid ? entry : null;
    if (!job) { status.textContent = '此 DA3 版本没有可用帧。'; update(); return; }
    for (const index of job.frameIndices) { const option = document.createElement('option'); option.value = String(index); option.textContent = `帧 ${index}`; frame.append(option); }
    status.textContent = '请选择一帧并分别框选瓶盖顶部和瓶底旁的支撑面。'; update();
  }
  function paint(active) {
    if (!image) return;
    ctx.drawImage(image,0,0,canvas.width,canvas.height);
    const values = {...regions.get(loaded), ...(active || {})};
    for (const [key,color,fill] of [['topRect','#4bd5ff','rgba(75,213,255,.23)'], ['supportRect','#ffb04a','rgba(255,176,74,.23)']]) {
      const box = values[key]; if (!box) continue;
      const [x,y,w,h] = box; ctx.save(); ctx.lineWidth = Math.max(2,canvas.width/600); ctx.strokeStyle = color; ctx.fillStyle = fill;
      ctx.fillRect(x*canvas.width,y*canvas.height,w*canvas.width,h*canvas.height);
      ctx.strokeRect(x*canvas.width,y*canvas.height,w*canvas.width,h*canvas.height); ctx.restore();
    }
  }
  function point(event) { const r=canvas.getBoundingClientRect(); if (!r.width || !r.height) return null; return [Math.max(0,Math.min(1,(event.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(event.clientY-r.top)/r.height))]; }
  function bounds(a,b) { return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.abs(a[0]-b[0]),Math.abs(a[1]-b[1])]; }
  const key = () => region.value === 'support' ? 'supportRect' : 'topRect';
  canvas.addEventListener('pointerdown',event=>{ if (!image || busy || event.button !== 0) return; const p=point(event); if (!p) return; drawing={id:event.pointerId,start:p,key:key()}; canvas.setPointerCapture(event.pointerId); event.preventDefault(); });
  canvas.addEventListener('pointermove',event=>{ if (!drawing || drawing.id !== event.pointerId) return; const p=point(event); if(p) paint({[drawing.key]:bounds(drawing.start,p)}); });
  canvas.addEventListener('pointerup',event=>{
    if (!drawing || drawing.id !== event.pointerId) return;
    const p=point(event), current=drawing; drawing=null; if(!p) { paint(); return; }
    const box=bounds(current.start,p);
    if (box[2]*canvas.width < 5 || box[3]*canvas.height < 5) { status.textContent='区域太小，请重新框选。'; paint(); return; }
    regions.set(loaded,{...regions.get(loaded),[current.key]:box}); invalidate(); paint();
    status.textContent='区域已保存；请检查两个框是否分别落在瓶盖顶部和瓶底旁的支撑面。'; update();
  });
  canvas.addEventListener('pointercancel',()=>{drawing=null;paint();});
  frame.addEventListener('change',()=>{image=null;loaded=null;canvas.hidden=true;update();});
  clear.addEventListener('click',()=>{if(loaded!==null){regions.delete(loaded);invalidate();paint();status.textContent='当前帧的两个区域已清除。';update();}});
  reference.addEventListener('input',()=>{ invalidate(); });
  load.addEventListener('click',async()=>{
    if (!scan || !job || busy) return;
    const current=token, index=Number(frame.value), id=scan.id; busy=true; image=null; loaded=null; canvas.hidden=true; status.textContent=`正在加载帧 ${index}…`; update();
    try {
      const response=await fetch(`/api/scans/${encodeURIComponent(id)}/trajectory-diagnostic/frame?index=${index}`,{cache:'no-store'});
      if(!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob=await response.blob(); if(token!==current)return;
      const url=URL.createObjectURL(blob);
      try { const next=new Image();next.src=url;await next.decode();if(token!==current)return;
        if(!next.naturalWidth || !next.naturalHeight)throw new Error('图像尺寸无效');
        image=next;loaded=index;canvas.width=next.naturalWidth;canvas.height=next.naturalHeight;canvas.hidden=false;paint();status.textContent='选择区域类型后，在画面上拖动框选。';
      } finally { URL.revokeObjectURL(url); }
    } catch(error) { if(token===current)status.textContent=`帧加载失败：${error.message || '请重试'}`; }
    finally { if(token===current){busy=false;update();} }
  });
  run.addEventListener('click',async()=>{
    if(!scan || !job || busy || !complete() || partial())return;
    const raw=reference.value.trim(), referenceHeightCm=raw ? Number(raw) : null;
    if(raw && (!Number.isFinite(referenceHeightCm) || referenceHeightCm<=0)) { status.textContent='请输入大于零的实测高度，或留空。';return; }
    const current=token, endpoint=`/api/scans/${encodeURIComponent(scan.id)}/da3-reconstruction/${encodeURIComponent(job.jobId)}/height-diagnostic`;
    const input=job.frameIndices.filter(i=>regions.get(i)?.topRect && regions.get(i)?.supportRect).map(frameIndex=>({frameIndex,...regions.get(frameIndex)}));
    busy=true;invalidate();status.textContent='正在计算高度对照…';update();
    try {
      const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({regions:input,referenceHeightCm})});
      if(!response.ok){let detail='';try{const data=await response.json();if(typeof data.detail==='string')detail=data.detail;}catch(_){} throw new Error(detail || `HTTP ${response.status}`);}
      const data=await response.json(); if(token!==current)return;
      if(!data || typeof data.report!=='object' || !Array.isArray(data.frames))throw new Error('结果格式无效');
      const note=document.createElement('p'); note.textContent='以下高度是顶部区域到支撑面的估计，不等同瓶子真实高度；参考高度不参与拟合。各区域 10–90% 区间表示该选区内部点值的分布，并非误差范围。';summary.append(note);
      const median=data.report.frameMedianMeters;
      const title=document.createElement('p');
      title.textContent=Number.isFinite(median) ? `顶部相对支撑面的有符号高度中位数：${(median*100).toFixed(2)} cm。` : '没有可用的高度中位数。';summary.append(title);
      if(Number.isFinite(median) && median<=0){const warning=document.createElement('p');warning.textContent='警告：估计高度不为正，请检查顶部、支撑面选区及相机坐标。';summary.append(warning);}
      const metrics=document.createElement('pre');metrics.style.whiteSpace='pre-wrap';metrics.textContent=JSON.stringify({frameMinimumMeters:data.report.frameMinimumMeters,frameMaximumMeters:data.report.frameMaximumMeters,referenceComparison:data.report.referenceComparison},null,2);summary.append(metrics);
      const dependence=document.createElement('p');dependence.textContent='各帧来自同一次 DA3 预测和同一段扫描，彼此相关；帧间一致性不等于独立精度验证。';summary.append(dependence);
      if(Array.isArray(data.report.frames)) for(const item of data.report.frames) {
        const line=document.createElement('p');
        const value=Number.isFinite(item.heightProxyMeters) ? `${(item.heightProxyMeters*100).toFixed(2)} cm` : '无有效高度';
        const nonpositive=Number.isFinite(item.heightProxyMeters) && item.heightProxyMeters<=0;
        const warning=typeof item.warning==='string' && item.warning ? item.warning : (nonpositive ? '高度不为正，请检查选区和坐标。' : '');
        line.textContent=`帧 ${item.frameIndex}：${value}${warning ? `；警告：${warning}` : ''}`;
        summary.append(line);
      }
      const details=document.createElement('details'), heading=document.createElement('summary'), text=document.createElement('pre'); heading.textContent='查看逐帧测量数据';text.style.whiteSpace='pre-wrap';text.textContent=JSON.stringify(data.report,null,2);details.append(heading,text);summary.append(details);
      const download=document.createElement('a');download.textContent='下载高度对照 JSON';download.download='height-diagnostic.json';download.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify({regions:input,referenceHeightCm,report:data.report},null,2));summary.append(download);
      const seen=new Set();
      for(const item of data.frames){
        if(!input.some(v=>v.frameIndex===item.frameIndex)||seen.has(item.frameIndex)||typeof item.overlayDataUrl!=='string'||!/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(item.overlayDataUrl)||item.overlayDataUrl.length>12000000)throw new Error('选区叠图格式无效');
        seen.add(item.frameIndex);const label=document.createElement('p');label.textContent=`帧 ${item.frameIndex}：顶部和支撑面选区`;const img=document.createElement('img');img.alt=label.textContent;img.src=item.overlayDataUrl;overlays.append(label,img);
      }
      if(seen.size!==input.length)throw new Error('选区叠图数量不匹配');
      status.textContent='高度对照已完成，请结合选区和逐帧结果检查。';
    } catch(error){if(token===current){invalidate();status.textContent=`高度对照失败：${error.message || '请重试'}`;}}
    finally{if(token===current){busy=false;update();}}
  });
  update();return {selectScan,selectJob};
}
