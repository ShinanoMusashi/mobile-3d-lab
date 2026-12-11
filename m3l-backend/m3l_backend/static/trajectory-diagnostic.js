/** Manual-ROI, raw-sensor-pixel trajectory diagnostic; no reconstruction changes. */
export function createTrajectoryDiagnostic() {
  const start = document.querySelector('#trajectory-start-frame');
  const end = document.querySelector('#trajectory-end-frame');
  const load = document.querySelector('#trajectory-load-frame');
  const run = document.querySelector('#trajectory-run');
  const canvas = document.querySelector('#trajectory-roi-canvas');
  const fields = document.querySelector('#trajectory-roi-fields');
  const help = document.querySelector('#trajectory-frame-help');
  const status = document.querySelector('#trajectory-status');
  const summary = document.querySelector('#trajectory-summary');
  const result = document.querySelector('#trajectory-result');
  const imageLink = document.querySelector('#trajectory-download-image');
  const dataLink = document.querySelector('#trajectory-download-summary');
  const values = ['x', 'y', 'width', 'height'].map(name => document.querySelector(`#trajectory-roi-${name}`));
  const ctx = canvas.getContext('2d');
  let scan = null, frames = null, image = null, loadedIndex = null, token = 0, timer = null, drawing = null;
  let loadingFrame = false, running = false;

  const base = () => `/api/scans/${encodeURIComponent(scan.id)}/trajectory-diagnostic`;
  const storageKey = id => `m3l.trajectory-diagnostic.${id}`;
  function rememberJob(scanId, jobId) { try { sessionStorage.setItem(storageKey(scanId), jobId); } catch (_) {} }
  function savedJob(scanId) {
    try {
      const value = sessionStorage.getItem(storageKey(scanId));
      return typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value) ? value : null;
    } catch (_) { return null; }
  }
  function forgetJob(scanId) { try { sessionStorage.removeItem(storageKey(scanId)); } catch (_) {} }
  function clearTimer() { if (timer !== null) clearTimeout(timer); timer = null; }
  function clearResult() {
    result.hidden = true; result.removeAttribute('src');
    for (const a of [imageLink, dataLink]) { a.hidden = true; a.removeAttribute('href'); }
    summary.replaceChildren();
  }
  function integer(input) {
    if (!input.value.trim()) return null;
    const n = Number(input.value);
    return Number.isSafeInteger(n) ? n : null;
  }
  function indices() {
    const a = integer(start), b = integer(end);
    if (!frames || a === null || b === null || a < 0 || b >= frames.length || b - a < 2 || b - a > 120) return null;
    if (frames[a]?.trackingState !== 'normal' || frames[b]?.trackingState !== 'normal') return null;
    return [a, b];
  }
  function roi() {
    const nums = values.map(integer);
    if (!image || nums.some(n => n === null)) return null;
    const [x, y, w, h] = nums;
    if (x < 0 || y < 0 || w < 1 || h < 1 || w * h < 16 || x + w >= canvas.width || y + h >= canvas.height) return null;
    return {x, y, w, h};
  }
  function updateControls() {
    const enabled = !!scan && !!frames;
    start.disabled = end.disabled = !enabled || running;
    load.disabled = !enabled || running || loadingFrame || integer(start) === null || integer(start) < 0 || integer(start) >= (frames?.length || 0);
    run.disabled = !enabled || running || loadingFrame || !indices() || loadedIndex !== integer(start) || !roi();
    for (const field of values) field.disabled = running || loadingFrame;
  }
  function paint(box = roi()) {
    if (!image) return;
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    if (box) {
      ctx.save();
      ctx.fillStyle = 'rgba(50, 190, 240, 0.2)'; ctx.strokeStyle = '#46d4ff';
      ctx.lineWidth = Math.max(2, canvas.width / 600);
      ctx.fillRect(box.x, box.y, box.w, box.h); ctx.strokeRect(box.x, box.y, box.w, box.h);
      ctx.restore();
    }
  }
  function putRoi(x, y, w, h) {
    [x, y, w, h].forEach((v, i) => { values[i].value = String(v); });
    paint(); updateControls();
  }
  function point(event) {
    const r = canvas.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    return {
      x: Math.max(0, Math.min(canvas.width - 1, Math.round((event.clientX - r.left) * canvas.width / r.width))),
      y: Math.max(0, Math.min(canvas.height - 1, Math.round((event.clientY - r.top) * canvas.height / r.height))),
    };
  }
  function boxFromPoints(a, b) {
    return {x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y)};
  }
  canvas.addEventListener('pointerdown', event => {
    if (!image || running || event.button !== 0) return;
    const p = point(event); if (!p) return;
    drawing = {pointerId: event.pointerId, start: p};
    canvas.setPointerCapture(event.pointerId); event.preventDefault();
  });
  canvas.addEventListener('pointermove', event => {
    if (!drawing || drawing.pointerId !== event.pointerId) return;
    const p = point(event); if (p) paint(boxFromPoints(drawing.start, p));
  });
  canvas.addEventListener('pointerup', event => {
    if (!drawing || drawing.pointerId !== event.pointerId) return;
    const p = point(event); const first = drawing.start; drawing = null;
    if (p) { const b = boxFromPoints(first, p); putRoi(b.x, b.y, b.w, b.h); }
  });
  canvas.addEventListener('pointercancel', () => { drawing = null; paint(); });
  for (const field of values) field.addEventListener('input', () => { paint(); updateControls(); });
  start.addEventListener('input', () => { if (integer(start) !== loadedIndex) status.textContent = '起始帧已更改，请重新加载画面并框选区域。'; updateControls(); });
  end.addEventListener('input', updateControls);

  async function loadFrame() {
    if (!scan || !frames) return;
    const index = integer(start);
    if (index === null || index < 0 || index >= frames.length) return;
    const thisToken = token, thisScan = scan.id;
    loadingFrame = true; loadedIndex = null; image = null; canvas.hidden = true; fields.hidden = true;
    values.forEach(input => { input.value = ''; }); clearResult(); updateControls();
    status.textContent = '正在加载原始方向的起始帧…';
    try {
      const response = await fetch(`${base()}/frame?index=${index}`, {cache: 'no-store'});
      if (!response.ok) throw new Error(response.status === 429 ? '服务器正忙，请稍后重试' : response.status === 404 ? '服务未提供此帧' : `HTTP ${response.status}`);
      const blob = await response.blob();
      if (thisToken !== token || scan?.id !== thisScan || integer(start) !== index) return;
      const objectUrl = URL.createObjectURL(blob);
      try {
        const loaded = new Image();
        loaded.src = objectUrl;
        await loaded.decode();
        if (thisToken !== token || scan?.id !== thisScan || integer(start) !== index) return;
        if (!loaded.naturalWidth || !loaded.naturalHeight) throw new Error('图像尺寸无效');
        const meta = frames[index];
        if (meta && (loaded.naturalWidth !== meta.imageWidth || loaded.naturalHeight !== meta.imageHeight)) throw new Error('帧尺寸与相机元数据不一致');
        canvas.width = loaded.naturalWidth; canvas.height = loaded.naturalHeight;
        image = loaded; loadedIndex = index; canvas.hidden = false; fields.hidden = false; paint();
        status.textContent = '请在画面中拖动框选静止区域，也可以填写像素坐标。';
      } finally { URL.revokeObjectURL(objectUrl); }
    } catch (error) {
      if (thisToken === token && scan?.id === thisScan) status.textContent = `起始帧加载失败：${error.message || '请重试'}`;
    } finally {
      if (thisToken === token && scan?.id === thisScan) { loadingFrame = false; updateControls(); }
    }
  }
  load.addEventListener('click', () => void loadFrame());

  function safeArtifact(value, id, filename) {
    if (typeof value !== 'string' || typeof id !== 'string') return null;
    try {
      const parsed = new URL(value, window.location.origin);
      const expected = `${base()}/${encodeURIComponent(id)}/artifacts/${filename}`;
      return parsed.origin === window.location.origin && parsed.pathname === expected && !parsed.search && !parsed.hash ? parsed.href : null;
    } catch (_) { return null; }
  }
  function renderSummary(value) {
    summary.replaceChildren();
    if (!value || typeof value !== 'object' || Array.isArray(value)) return;
    const labels = {seedCount: '起始特征点', survivedCount: '成功追踪', geometryCandidateCount: '几何候选', baselineMeters: '相机位移（米）'};
    const parts = Object.entries(labels).filter(([key]) => Number.isFinite(value[key])).map(([key, label]) => `${label} ${Number(value[key]).toLocaleString(undefined, {maximumFractionDigits: 3})}`);
    if (parts.length) { const p = document.createElement('p'); p.textContent = parts.join(' · '); summary.append(p); }
    const note = document.createElement('p');
    note.textContent = '所有轨迹状态均为未知；通过几何门槛的点也未验证物理对应。';
    summary.append(note);
    if (Array.isArray(value.limitations)) {
      const info = document.createElement('details');
      const heading = document.createElement('summary'); heading.textContent = '查看诊断范围和限制'; info.append(heading);
      const list = document.createElement('ul');
      for (const line of value.limitations.slice(0, 12)) if (typeof line === 'string') { const li = document.createElement('li'); li.textContent = line; list.append(li); }
      info.append(list); summary.append(info);
    }
    if (Array.isArray(value.tracks)) {
      const details = document.createElement('details');
      const heading = document.createElement('summary'); heading.textContent = `逐点数据（${value.tracks.length} 条）`; details.append(heading);
      const wrap = document.createElement('div'); wrap.className = 'trajectory-table';
      const table = document.createElement('table');
      const head = document.createElement('thead'); const hr = document.createElement('tr');
      for (const label of ['编号', '起点 x,y', '终点 x,y', '前后向误差 px', '对极误差 px', '端点重投影 px', '额外视角重投影（原图 px）', '几何候选', '状态']) { const th = document.createElement('th'); th.textContent = label; hr.append(th); }
      head.append(hr); table.append(head); const body = document.createElement('tbody');
      const fmt = v => Number.isFinite(v) ? Number(v).toFixed(2) : '未知';
      const xy = p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite) ? p.map(fmt).join(', ') : '未知';
      const extraViews = views => {
        if (!Array.isArray(views) || !views.length) return '未知';
        return views.map(view => {
          const frame = Number.isInteger(view?.frameIndex) && view.frameIndex >= 0 ? `帧 ${view.frameIndex}` : '未知帧';
          const error = view?.valid === true && Number.isFinite(view.reprojectionErrorPx) && view.reprojectionErrorPx >= 0 ? `${fmt(view.reprojectionErrorPx)} px` : '未知';
          return `${frame}: ${error}`;
        }).join('；');
      };
      for (const track of value.tracks.slice(0, 200)) {
        if (!track || typeof track !== 'object') continue;
        const row = document.createElement('tr');
        for (const text of [Number.isInteger(track.id) ? String(track.id) : '—', xy(track.sourcePixel), xy(track.targetPixel), fmt(track.maxForwardBackwardPx), fmt(track.geometry?.epipolarPx), fmt(track.geometry?.endpointReprojectionPx), extraViews(track.additionalViews), track.geometricCandidate === true ? '是（待验证）' : '未通过/未知', '未知']) { const td = document.createElement('td'); td.textContent = text; row.append(td); }
        body.append(row);
      }
      table.append(body); wrap.append(table); details.append(wrap); summary.append(details);
    }
  }
  async function poll(id, thisToken, thisScan) {
    try {
      const response = await fetch(`${base()}/${encodeURIComponent(id)}`, {cache: 'no-store'});
      if (thisToken !== token || scan?.id !== thisScan) return;
      if (response.status === 404) {
        forgetJob(thisScan); running = false; updateControls();
        status.textContent = '之前的诊断任务不可用，请重新生成。'; return;
      }
      if (!response.ok) throw new Error(response.status === 429 ? '服务器正忙，请稍后重试' : `HTTP ${response.status}`);
      const data = await response.json();
      if (thisToken !== token || scan?.id !== thisScan) return;
      if (data.status === 'queued' || data.status === 'running') {
        status.textContent = data.status === 'queued' ? '轨迹诊断正在排队。' : '正在计算轨迹诊断…';
        timer = setTimeout(() => void poll(id, thisToken, thisScan), 2000); return;
      }
      running = false; updateControls();
      if (data.status === 'failed') { status.textContent = `轨迹诊断失败：${typeof data.message === 'string' ? data.message : '请重试'}`; return; }
      if (data.status !== 'completed') { status.textContent = '无法识别轨迹诊断状态。'; return; }
      const imgUrl = safeArtifact(data.artifacts?.['tracks.png'], id, 'tracks.png');
      const jsonUrl = safeArtifact(data.artifacts?.['summary.json'], id, 'summary.json');
      if (!imgUrl || !jsonUrl) { status.textContent = '轨迹计算完成，但结果地址不可用。'; return; }
      status.textContent = '轨迹诊断已完成。结果仅为实验性几何候选，不代表真实匹配或深度精度。';
      renderSummary(data.summary);
      result.src = imgUrl; result.hidden = false;
      imageLink.href = imgUrl; imageLink.download = `trajectory-${thisScan}.png`; imageLink.hidden = false;
      dataLink.href = jsonUrl; dataLink.download = `trajectory-${thisScan}.json`; dataLink.hidden = false;
    } catch (error) {
      if (thisToken !== token || scan?.id !== thisScan) return;
      status.textContent = `查询轨迹状态失败（${error.message || '网络错误'}），正在重试。`;
      timer = setTimeout(() => void poll(id, thisToken, thisScan), 5000);
    }
  }
  run.addEventListener('click', async () => {
    const pair = indices(), box = roi();
    if (!scan || !pair || !box || loadedIndex !== pair[0]) { status.textContent = '请确认起止帧有效并在当前起始帧选区。'; return; }
    const [a, b] = pair, {x, y, w, h} = box;
    const thisToken = token, thisScan = scan.id;
    clearTimer(); clearResult(); running = true; updateControls(); status.textContent = '正在提交轨迹诊断…';
    try {
      const response = await fetch(base(), {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({startFrame: a, endFrame: b, polygon: [[x,y],[x+w,y],[x+w,y+h],[x,y+h]]})});
      if (!response.ok) {
        if (response.status === 429) throw new Error('服务器正忙，请稍后重试');
        let detail = ''; try { const body = await response.json(); if (typeof body.detail === 'string') detail = body.detail; } catch (_) {}
        throw new Error(detail || `HTTP ${response.status}`);
      }
      const data = await response.json();
      if (thisToken !== token || scan?.id !== thisScan) return;
      if (typeof data.jobId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.jobId)) throw new Error('服务器没有返回有效的任务编号');
      rememberJob(thisScan, data.jobId);
      void poll(data.jobId, thisToken, thisScan);
    } catch (error) {
      if (thisToken !== token || scan?.id !== thisScan) return;
      running = false; updateControls(); status.textContent = `无法提交轨迹诊断：${error.message || '请重试'}`;
    }
  });
  function selectScan(next) {
    token += 1; clearTimer(); scan = next; frames = null; image = null; loadedIndex = null; running = false; loadingFrame = false; drawing = null;
    canvas.hidden = true; fields.hidden = true; values.forEach(input => { input.value = ''; });
    start.value = end.value = ''; clearResult();
    help.textContent = next?.frameMetadataUrl ? '正在读取逐帧数据。选区使用未旋转的相机原始方向，可能与播放器方向不同。' : '该扫描没有逐帧相机数据，无法运行轨迹诊断。';
    status.textContent = '尚未生成轨迹诊断。'; updateControls();
    const previous = next?.id ? savedJob(next.id) : null;
    if (previous) {
      running = true; updateControls(); status.textContent = '正在恢复上次轨迹诊断…';
      void poll(previous, token, next.id);
    }
  }
  function setFrameMetadata(metadata) {
    if (!scan || !Array.isArray(metadata?.frames) || !metadata.frames.length) return;
    frames = metadata.frames; const max = frames.length - 1; start.max = end.max = String(max);
    // Prefer a span with useful motion and normal tracking at every sampled index.
    let a = -1, b = -1;
    for (let i = 0; i < frames.length && a < 0; i++) {
      if (frames[i].trackingState !== 'normal') continue;
      for (const span of [60, 40, 20, 10, 2]) {
        if (i + span > max) continue;
        const sampled = span === 2 ? [i, i + span] : Array.from({length: span / 10 + 1}, (_, j) => i + j * 10);
        if (sampled.every(j => frames[j].trackingState === 'normal')) { a = i; b = i + span; break; }
      }
    }
    if (a >= 0) start.value = String(a); if (b >= 0) end.value = String(b);
    help.textContent = `共 ${frames.length} 帧，索引 0–${max}。起止帧须为正常追踪，相差 2–120 帧；采样的中间帧也须正常。起始图采用未旋转的原始方向，可能与播放器不同。`;
    if (a < 0 || b < 0) status.textContent = '没有找到符合条件的正常追踪帧，请检查扫描数据。';
    updateControls();
  }
  function metadataError() { frames = null; help.textContent = '逐帧相机数据读取失败，无法运行轨迹诊断。'; updateControls(); }
  return {selectScan, setFrameMetadata, metadataError};
}
