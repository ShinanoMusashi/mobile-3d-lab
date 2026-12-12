/** User-reviewed object selection for a specific completed DA3 job. */
export function createDA3Object({onView}) {
  const frame = document.querySelector('#object-frame');
  const load = document.querySelector('#object-load');
  const canvas = document.querySelector('#object-canvas');
  const selection = document.querySelector('#object-selection');
  const preview = document.querySelector('#object-preview');
  const previews = document.querySelector('#object-previews');
  const confirm = document.querySelector('#object-confirm');
  const generate = document.querySelector('#object-generate');
  const status = document.querySelector('#object-status');
  const summary = document.querySelector('#object-summary');
  const view = document.querySelector('#object-view');
  const download = document.querySelector('#object-download');
  const viewSupported = document.querySelector('#object-view-supported');
  const downloadSupported = document.querySelector('#object-download-supported');
  const historySelect = document.querySelector('#object-history');
  const historyControls = document.querySelector('#object-history-controls');
  const historyStatus = document.querySelector('#object-history-status');
  const ctx = canvas.getContext('2d');
  let scan = null, job = null, regions = new Map(), image = null, loadedIndex = null;
  let drawing = null, token = 0, busy = false, previewId = null, resultUrl = null, supportedUrl = null;
  let history = [], historySequence = 0, selectedObjectId = null;
  const endpoint = () => `/api/scans/${encodeURIComponent(scan.id)}/da3-reconstruction/${encodeURIComponent(job.jobId)}`;
  function update() {
    const eligible = !!scan && !!job?.frameIndices?.length;
    frame.disabled = !eligible || busy; load.disabled = !eligible || busy; historySelect.disabled = busy;
    preview.disabled = !eligible || busy || regions.size !== job.frameIndices.length;
    confirm.disabled = busy || !previewId;
    generate.disabled = busy || !previewId || !confirm.checked;
    view.hidden = !resultUrl; download.hidden = !resultUrl;
    viewSupported.hidden = !supportedUrl; downloadSupported.hidden = !supportedUrl;
    selection.textContent = eligible ? `已框选 ${regions.size} / ${job.frameIndices.length} 帧。${loadedIndex === null ? '' : ` 当前帧 ${loadedIndex}${regions.has(loadedIndex) ? ' 已框选' : ' 尚未框选'}。`}` : '';
  }
  function invalidate() {
    // Release abandoned previews; the server refuses deletion after generation.
    if (previewId && scan && job) {
      const url = `${endpoint()}/object-preview/${encodeURIComponent(previewId)}`;
      void fetch(url,{method:'DELETE'}).catch(() => {});
    }
    previewId = null; confirm.checked = false; previews.replaceChildren(); update();
  }
  function reset() {
    token++; image = null; loadedIndex = null; drawing = null; busy = false; regions = new Map();
    invalidate(); historySequence++; history = []; selectedObjectId = null; resultUrl = supportedUrl = null;
    canvas.hidden = true; frame.replaceChildren(); historySelect.replaceChildren(); historyControls.hidden = true; historyStatus.textContent = '';
    summary.replaceChildren(); download.removeAttribute('href'); downloadSupported.removeAttribute('href'); update();
  }
  function selectScan(next) {
    reset(); scan = next; job = null;
    status.textContent = '请选择已完成的 DA3 版本。'; update();
  }
  function selectJob(entry) {
    const valid = entry && typeof entry.jobId === 'string' && Array.isArray(entry.frameIndices) && entry.frameIndices.length >= 3 && entry.frameIndices.length <= 5;
    if ((valid ? entry.jobId : null) === (job?.jobId || null)) return;
    reset(); job = valid ? entry : null;
    if (!job) { status.textContent = '此版本没有可用的帧信息，请选择其他 DA3 版本。'; update(); return; }
    for (const index of job.frameIndices) {
      const option = document.createElement('option'); option.value = String(index); option.textContent = `帧 ${index}`; frame.append(option);
    }
    status.textContent = '先加载每一帧，用鼠标或触摸框选目标。'; update(); void refreshHistory();
  }
  function paint(box = regions.get(loadedIndex)) {
    if (!image) return;
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    if (!box) return;
    const [x,y,w,h] = box; ctx.save(); ctx.fillStyle = 'rgba(50,190,240,.2)'; ctx.strokeStyle = '#46d4ff'; ctx.lineWidth = Math.max(2,canvas.width/600);
    ctx.fillRect(x*canvas.width,y*canvas.height,w*canvas.width,h*canvas.height);
    ctx.strokeRect(x*canvas.width,y*canvas.height,w*canvas.width,h*canvas.height); ctx.restore();
  }
  function point(event) {
    const rect = canvas.getBoundingClientRect(); if (!rect.width || !rect.height) return null;
    return [Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width)), Math.max(0,Math.min(1,(event.clientY-rect.top)/rect.height))];
  }
  function bounds(a,b) { return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.abs(a[0]-b[0]),Math.abs(a[1]-b[1])]; }
  canvas.addEventListener('pointerdown', event => {
    if (!image || busy || event.button !== 0) return;
    const p = point(event); if (!p) return;
    drawing = {id:event.pointerId,start:p}; canvas.setPointerCapture(event.pointerId); event.preventDefault();
  });
  canvas.addEventListener('pointermove', event => {
    if (!drawing || drawing.id !== event.pointerId) return;
    const p = point(event); if (p) paint(bounds(drawing.start,p));
  });
  canvas.addEventListener('pointerup', event => {
    if (!drawing || drawing.id !== event.pointerId) return;
    const p = point(event), start = drawing.start; drawing = null;
    if (!p) { paint(); return; }
    const box = bounds(start,p);
    if (box[2]*canvas.width < 5 || box[3]*canvas.height < 5) { status.textContent = '框选区域太小，请重新拖动。'; paint(); return; }
    regions.set(loadedIndex,box); invalidate(); paint(); status.textContent = '已保存当前帧选区。请继续检查其他帧。'; update();
  });
  canvas.addEventListener('pointercancel', () => { drawing = null; paint(); });
  frame.addEventListener('change', () => { image = null; loadedIndex = null; canvas.hidden = true; update(); });
  load.addEventListener('click', async () => {
    if (!scan || !job || busy) return;
    const thisToken = token, index = Number(frame.value), thisScan = scan.id;
    busy = true; loadedIndex = null; image = null; canvas.hidden = true; status.textContent = `正在加载帧 ${index}…`; update();
    try {
      const response = await fetch(`/api/scans/${encodeURIComponent(thisScan)}/trajectory-diagnostic/frame?index=${index}`,{cache:'no-store'});
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob(); if (token !== thisToken) return;
      const url = URL.createObjectURL(blob);
      try {
        const next = new Image(); next.src = url; await next.decode(); if (token !== thisToken) return;
        if (!next.naturalWidth || !next.naturalHeight) throw new Error('图像尺寸无效');
        canvas.width = next.naturalWidth; canvas.height = next.naturalHeight; image = next; loadedIndex = index; canvas.hidden = false; paint();
        status.textContent = '拖动框住目标，尽量包含完整轮廓。';
      } finally { URL.revokeObjectURL(url); }
    } catch (error) { if (token === thisToken) status.textContent = `帧加载失败：${error.message || '请重试'}`; }
    finally { if (token === thisToken) { busy = false; update(); } }
  });
  async function post(path,body) {
    const response = await fetch(`${endpoint()}/${path}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if (!response.ok) { let detail = ''; try { const data = await response.json(); if (typeof data.detail === 'string') detail = data.detail; } catch (_) {} throw new Error(detail || `HTTP ${response.status}`); }
    return response.json();
  }
  function parseResult(data) {
    if (!data || typeof data.objectId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.objectId)) return null;
    const base = `${endpoint()}/object-reconstruction/${encodeURIComponent(data.objectId)}`;
    function safeUrl(value, suffix) {
      if (typeof value !== 'string') return null;
      try { const parsed = new URL(value,window.location.origin);
        return parsed.origin === window.location.origin && !parsed.search && !parsed.hash && parsed.pathname === `${base}/${suffix}` ? parsed.href : null;
      } catch (_) { return null; }
    }
    const url = safeUrl(data.pointCloudUrl,'point-cloud'); if (!url) return null;
    return {objectId:data.objectId, url, supported:safeUrl(data.supportedPointCloudUrl,'supported-point-cloud'), report:data.report};
  }
  function applyResult(entry) {
    selectedObjectId = entry.objectId; historySelect.value = entry.objectId;
    resultUrl = entry.url; supportedUrl = entry.supported;
    download.href = resultUrl; download.download = `object-${entry.objectId}.ply`;
    if (supportedUrl) { downloadSupported.href = supportedUrl; downloadSupported.download = `object-${entry.objectId}-supported.ply`; }
    else downloadSupported.removeAttribute('href');
    summary.replaceChildren();
    const note = document.createElement('p'); note.textContent = '全部候选包含遮挡或无法判断的点；多视角支持的点较少，并不代表几何一定准确。'; summary.append(note);
    if (entry.report && typeof entry.report === 'object') { const detail = document.createElement('details'); const title = document.createElement('summary'); title.textContent = '查看一致性统计'; const pre = document.createElement('pre'); pre.style.whiteSpace = 'pre-wrap'; pre.textContent = JSON.stringify(entry.report,null,2); detail.append(title,pre); summary.append(detail); }
    update();
  }
  function renderHistory(preferred) {
    historySelect.replaceChildren();
    for (const entry of history) { const option = document.createElement('option'); option.value = entry.objectId; option.textContent = `目标点云 ${entry.objectId.slice(0,8)}`; historySelect.append(option); }
    historyControls.hidden = history.length === 0;
    const target = history.find(entry => entry.objectId === selectedObjectId) || history.find(entry => entry.objectId === preferred) || history[0];
    if (target) applyResult(target);
  }
  async function refreshHistory(preferred = null) {
    if (!scan || !job) return;
    const thisToken = token, sequence = ++historySequence;
    historyStatus.textContent = '正在读取目标点云历史…';
    try {
      const response = await fetch(`${endpoint()}/object-reconstruction/history`,{cache:'no-store'});
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (thisToken !== token || sequence !== historySequence) return;
      if (!Array.isArray(data.objects)) throw new Error('返回格式无效');
      const seen = new Set(); history = data.objects.map(parseResult).filter(entry => {
        if (!entry || seen.has(entry.objectId)) return false; seen.add(entry.objectId); return true;
      });
      renderHistory(preferred); historyStatus.textContent = history.length ? `共 ${history.length} 个目标点云版本。` : '尚无目标点云历史。';
    } catch (error) {
      if (thisToken === token && sequence === historySequence) historyStatus.textContent = `历史版本读取失败：${error.message || '网络错误'}`;
    }
  }
  historySelect.addEventListener('change', () => { const entry = history.find(item => item.objectId === historySelect.value); if (entry) applyResult(entry); });
  preview.addEventListener('click', async () => {
    if (!job || busy || regions.size !== job.frameIndices.length) return;
    const thisToken = token; invalidate(); busy = true; status.textContent = '正在生成逐帧候选掩码…'; update();
    try {
      const data = await post('object-preview',{regions:job.frameIndices.map(frameIndex => ({frameIndex,rect:regions.get(frameIndex)}))});
      if (token !== thisToken) return;
      if (typeof data.previewId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.previewId) || !Array.isArray(data.frames) || data.frames.length !== job.frameIndices.length) throw new Error('预览结果格式无效');
      const seen = new Set();
      for (const item of data.frames) {
        if (!job.frameIndices.includes(item.frameIndex) || seen.has(item.frameIndex) || typeof item.overlayDataUrl !== 'string' || !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(item.overlayDataUrl) || item.overlayDataUrl.length > 12000000) throw new Error('预览图格式无效');
        seen.add(item.frameIndex);
        const title = document.createElement('p'); title.textContent = `帧 ${item.frameIndex} 的候选掩码`;
        const img = document.createElement('img'); img.alt = `帧 ${item.frameIndex} 候选掩码叠加图`; img.src = item.overlayDataUrl;
        previews.append(title,img);
        const diagnostics = item.diagnostics;
        if (diagnostics && typeof diagnostics === 'object') {
          if (Number.isFinite(diagnostics.foregroundFractionOfBox)) {
            const info = document.createElement('p'); info.textContent = `候选区域占选框 ${(100*diagnostics.foregroundFractionOfBox).toFixed(1)}%。`; previews.append(info);
          }
          if (Array.isArray(diagnostics.warnings)) for (const warning of diagnostics.warnings.slice(0,8)) {
            if (typeof warning === 'string') { const message = document.createElement('p'); message.textContent = warning; previews.append(message); }
          }
        }
      }
      previewId = data.previewId; status.textContent = '请逐帧检查覆盖区域：漏掉的目标和误包含的背景都会影响结果。选区不合适可重新框选并生成预览。';
    } catch (error) { if (token === thisToken) { previews.replaceChildren(); status.textContent = `候选掩码生成失败：${error.message || '请重试'}`; } }
    finally { if (token === thisToken) { busy = false; update(); } }
  });
  confirm.addEventListener('change',update);
  generate.addEventListener('click', async () => {
    if (!previewId || !confirm.checked || busy) return;
    const thisToken = token; busy = true; status.textContent = '正在计算目标点云和多视角一致性…'; update();
    try {
      const data = await post('object-reconstruction',{previewId}); if (token !== thisToken) return;
      const entry = parseResult(data); if (!entry) throw new Error('结果格式或地址无效');
      history = [entry, ...history.filter(item => item.objectId !== entry.objectId)];
      renderHistory(entry.objectId); applyResult(entry); void refreshHistory(entry.objectId);
      status.textContent = '目标点云已生成。分割和多视角一致性结果均需人工检查，不能证明几何或实际尺度准确。';
    } catch (error) { if (token === thisToken) status.textContent = `目标点云生成失败：${error.message || '请重试'}`; }
    finally { if (token === thisToken) { busy = false; update(); } }
  });
  view.addEventListener('click', () => { if (resultUrl && scan) onView(resultUrl,scan); });
  viewSupported.addEventListener('click', () => { if (supportedUrl && scan) onView(supportedUrl,scan); });
  update(); return {selectScan,selectJob};
}
