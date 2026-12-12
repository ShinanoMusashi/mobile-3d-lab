/** An independent, explicitly selected experimental DA3 reconstruction. */
export function createDA3Reconstruction({onAvailable, onView, onSelection = () => {}}) {
  const status = document.querySelector('#da3-status');
  const frames = document.querySelector('#da3-frame-indices');
  const submit = document.querySelector('#da3-start');
  const download = document.querySelector('#da3-download');
  const view = document.querySelector('#view-da3');
  const historySelect = document.querySelector('#da3-history');
  const historyLabel = document.querySelector('#da3-history-label');
  const historyStatus = document.querySelector('#da3-history-status');
  let scan = null, token = 0, timer = null, url = null, busy = false;
  let history = [], selectedJobId = null, pinnedSelection = false, historySequence = 0;

  function endpoint(id) { return `/api/scans/${encodeURIComponent(id)}/da3-reconstruction`; }
  function clearTimer() { if (timer !== null) clearTimeout(timer); timer = null; }
  function safeUrl(value, id, jobId) {
    if (typeof value !== 'string' || typeof jobId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(jobId)) return null;
    try {
      const u = new URL(value, window.location.origin);
      return u.origin === window.location.origin && u.pathname === `${endpoint(id)}/${encodeURIComponent(jobId)}/point-cloud` && !u.search && !u.hash ? u.href : null;
    } catch (_) { return null; }
  }
  function parseFrames() {
    const value = frames.value.trim();
    if (!value) return [];
    // Commas and whitespace separate indices; reject signs, decimals and empty items.
    const parts = value.split(/\s*[,，]\s*|\s+/);
    if (parts.length < 3 || parts.length > 5 || parts.some(x => !/^\d+$/.test(x))) return null;
    const indices = parts.map(Number);
    return indices.every((n, i) => Number.isSafeInteger(n) && (i === 0 || n > indices[i - 1])) ? indices : null;
  }
  function setControls() {
    const eligible = !!scan?.frameMetadataUrl;
    frames.disabled = !eligible || busy;
    submit.disabled = !eligible || busy || parseFrames() === null;
    view.disabled = !url;
  }
  function describeFrames(data) {
    return Array.isArray(data.frameIndices) && data.frameIndices.length && data.frameIndices.every(Number.isSafeInteger)
      ? ` 使用帧：${data.frameIndices.join('、')}。` : '';
  }
  function historyEntry(data, id) {
    if (!data || data.status !== 'completed') return null;
    const resultUrl = safeUrl(data.pointCloudUrl, id, data.jobId);
    if (!resultUrl) return null;
    const indices = Array.isArray(data.frameIndices) && data.frameIndices.length >= 3 && data.frameIndices.length <= 5 &&
      data.frameIndices.every((n, i, all) => Number.isSafeInteger(n) && n >= 0 && (i === 0 || n > all[i - 1]))
      ? data.frameIndices : null;
    return {jobId:data.jobId, url:resultUrl, frameIndices:indices};
  }
  function applySelection(entry) {
    selectedJobId = entry?.jobId || null; url = entry?.url || null;
    historySelect.value = selectedJobId || '';
    if (url) {
      download.href = url; download.download = `scan-${scan.id}-da3-${entry.jobId.slice(0,8)}.ply`; download.hidden = false;
    } else { download.hidden = true; download.removeAttribute('href'); }
    onAvailable(url); onSelection(entry); setControls();
  }
  function renderHistory(preferred) {
    const previous = selectedJobId;
    historySelect.replaceChildren();
    for (const item of history) {
      const option = document.createElement('option'); option.value = item.jobId;
      option.textContent = `${item.frameIndices ? '帧 ' + item.frameIndices.join('、') : '帧未记录'} · ${item.jobId.slice(0,8)}`;
      historySelect.append(option);
    }
    historyLabel.hidden = historySelect.hidden = history.length === 0;
    const target = (pinnedSelection && history.find(x => x.jobId === previous)) ||
      history.find(x => x.jobId === preferred) || history[0] || null;
    if (!target) pinnedSelection = false;
    applySelection(target);
  }
  async function refreshHistory(thisToken, thisId) {
    const sequence = ++historySequence;
    try {
      const response = await fetch(`${endpoint(thisId)}/history`, {cache:'no-store'});
      if (thisToken !== token || scan?.id !== thisId || sequence !== historySequence) return;
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (thisToken !== token || scan?.id !== thisId || sequence !== historySequence) return;
      if (!Array.isArray(data.jobs) || data.jobs.length > 20) throw new Error('返回格式无效');
      const seen = new Set();
      history = data.jobs.map(item => historyEntry(item, thisId)).filter(item => {
        if (!item || seen.has(item.jobId)) return false;
        seen.add(item.jobId); return true;
      });
      historyStatus.textContent = history.length ? '选择版本后，点击“DA3 点云”查看。' : '尚无已完成的 DA3 历史版本。';
      renderHistory();
    } catch (error) {
      if (thisToken !== token || scan?.id !== thisId || sequence !== historySequence) return;
      historyStatus.textContent = `历史版本读取失败：${error.message || '网络错误'}。`;
    }
  }
  function display(data) {
    const message = typeof data.message === 'string' ? data.message : '';
    if (data.status === 'queued' || data.status === 'running') {
      busy = true;
      status.textContent = (data.status === 'queued' ? 'DA3 点云已排队。' : '正在生成 DA3 点云，请稍候。') + (url ? '可继续查看上一份结果。' : '') + describeFrames(data);
    } else if (data.status === 'completed') {
      busy = false; const item = historyEntry(data, scan.id);
      if (item) {
        status.textContent = `DA3 实验点云已生成。尺度依赖手机位姿，尚未验证实际尺寸。${describeFrames(data)}`;
        // Latest status becomes the default unless the user chose/viewed a prior version.
        history = [item, ...history.filter(old => old.jobId !== item.jobId)].slice(0,20);
        renderHistory(item.jobId);
        submit.textContent = '重新生成 DA3'; submit.hidden = false;
      } else {
        // Preserve a separately verified selected history item if latest is malformed.
        status.textContent = 'DA3 点云已生成，但下载地址不可用。'; submit.hidden = true;
      }
    } else if (data.status === 'failed') {
      busy = false; status.textContent = message ? `DA3 点云生成失败：${message}` : 'DA3 点云生成失败，请重试。';
      submit.textContent = '重试生成 DA3'; submit.hidden = !scan.frameMetadataUrl;
    } else if (data.status === 'unavailable') {
      busy = false; status.textContent = message || (scan.frameMetadataUrl ? '尚未生成 DA3 点云。' : '此扫描没有逐帧相机数据。');
      submit.textContent = '生成 DA3 点云'; submit.hidden = !scan.frameMetadataUrl;
    } else { busy = false; status.textContent = '无法识别 DA3 点云状态。'; submit.hidden = true; }
    setControls();
  }
  async function poll(thisToken, thisId) {
    try {
      const response = await fetch(endpoint(thisId), {cache:'no-store'});
      if (thisToken !== token || scan?.id !== thisId) return;
      if (!response.ok) throw new Error(response.status === 404 ? '服务未提供 DA3 功能' : `HTTP ${response.status}`);
      const data = await response.json();
      if (thisToken !== token || scan?.id !== thisId) return;
      display(data);
      if (data.status === 'completed') void refreshHistory(thisToken, thisId);
      if (data.status === 'queued' || data.status === 'running') timer = setTimeout(() => void poll(thisToken, thisId), 2000);
    } catch (error) {
      if (thisToken !== token || scan?.id !== thisId) return;
      busy = false; submit.hidden = true; setControls();
      status.textContent = `DA3 状态查询失败：${error.message || '网络错误'}，正在重试。`;
      timer = setTimeout(() => void poll(thisToken, thisId), 5000);
    }
  }
  function selectScan(next) {
    token += 1; historySequence += 1; clearTimer(); scan = next; url = null; busy = false;
    history = []; selectedJobId = null; pinnedSelection = false;
    historySelect.replaceChildren(); historySelect.hidden = historyLabel.hidden = true; historyStatus.textContent = '';
    frames.value = ''; download.hidden = true; download.removeAttribute('href');
    submit.hidden = true; submit.textContent = '生成 DA3 点云'; view.disabled = true;
    status.textContent = next?.frameMetadataUrl ? '正在查询 DA3 点云状态…' : '此扫描没有逐帧相机数据。';
    setControls();
    if (next?.id) { void poll(token, next.id); void refreshHistory(token, next.id); }
  }
  frames.addEventListener('input', () => {
    if (parseFrames() === null) status.textContent = '帧号须为 3–5 个严格递增的非负整数，或留空自动选择。';
    setControls();
  });
  historySelect.addEventListener('change', () => {
    const item = history.find(x => x.jobId === historySelect.value);
    if (item) { pinnedSelection = true; applySelection(item); }
  });
  view.addEventListener('click', () => { if (url && scan) { pinnedSelection = true; onView(url, scan); } });
  submit.addEventListener('click', async () => {
    if (!scan?.frameMetadataUrl || busy) return;
    const indices = parseFrames();
    if (indices === null) { status.textContent = '帧号须为 3–5 个严格递增的非负整数，或留空自动选择。'; setControls(); return; }
    token += 1; clearTimer(); const thisToken = token, thisId = scan.id;
    busy = true; setControls(); status.textContent = '正在提交 DA3 点云任务…';
    try {
      const response = await fetch(endpoint(thisId), {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(indices.length ? {frameIndices:indices} : {})});
      if (thisToken !== token || scan?.id !== thisId) return;
      if (!response.ok) {
        let detail = ''; try { const body = await response.json(); if (typeof body.detail === 'string') detail = body.detail; } catch (_) {}
        throw new Error(detail || `HTTP ${response.status}`);
      }
      void poll(thisToken, thisId);
    } catch (error) {
      if (thisToken !== token || scan?.id !== thisId) return;
      busy = false; setControls(); status.textContent = `无法提交 DA3 任务：${error.message || '请重试'}`;
    }
  });
  return {selectScan};
}
