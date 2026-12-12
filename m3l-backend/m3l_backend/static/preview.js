import { captureFrames } from "./frames.js";
import { frameTimes, markStableFrames, samplesWithPosition } from "./pose.js";
import { PathScene } from "./scene.js";
import { parsePointCloud, readPointCloud } from "./ply.js";
import { createDA3Object } from "./da3-object.js?v=da3-object-history-20261212";
import { createHeightDiagnostic } from "./height-diagnostic.js?v=height-diagnostic-20261212";
import { createTrajectoryDiagnostic } from "./trajectory-diagnostic.js";
import { createDA3Reconstruction } from "./da3-reconstruction.js?v=da3-object-history-20261212";

const list = document.querySelector("#list");
const video = document.querySelector("#video");
const stats = document.querySelector("#stats");
const poseReadout = document.querySelector("#pose");
const follow = document.querySelector("#follow");
const showFrames = document.querySelector("#show-frames");
const viewer = document.querySelector("#viewer");
const reconstructionStatus = document.querySelector("#reconstruction-status");
const reconstructionStart = document.querySelector("#reconstruction-start");
const reconstructionDownload = document.querySelector("#reconstruction-download");
const viewPath = document.querySelector("#view-path");
const viewCloud = document.querySelector("#view-cloud");
const viewDA3 = document.querySelector("#view-da3");
const cloudViewStatus = document.querySelector("#cloud-view-status");
const pathLegend = document.querySelector("#path-legend");
const cloudLegend = document.querySelector("#cloud-legend");
const followControl = document.querySelector("#follow-control");
const framesControl = document.querySelector("#frames-control");

const scene = new PathScene(document.querySelector("#view"));
const trajectoryDiagnostic = createTrajectoryDiagnostic();
const heightDiagnostic = createHeightDiagnostic();
let selectedId = null;
let captureToken = 0;
let lastPosePaint = 0;
let reconstructionToken = 0;
let reconstructionTimer = null;
let reconstructionScan = null;
let scansSignature = null;
let cloudController = null;
let cloudLoaded = false;
let cloudUrl = null;
let da3Url = null;
let cloudLoadedModel = null;
let cloudLoadedUrl = null;
let cloudLoadSequence = 0;
let selectedCloudIntent = null;
let cloudSummary = '';
let pendingCloudModel = null;
let pendingCloudUrl = null;
let userChosePath = false;

const objectReconstruction = createDA3Object({
  onView(url, scan) {
    userChosePath = false;
    selectedCloudIntent = 'object';
    void loadPointCloud(url, scan, reconstructionToken, 'object');
  },
});

const da3Reconstruction = createDA3Reconstruction({
  onSelection(entry) { objectReconstruction.selectJob(entry); heightDiagnostic.selectJob(entry); },
  onAvailable(url) {
    da3Url = url;
    if (pendingCloudModel === 'da3' && pendingCloudUrl !== url) cancelCloudLoading();
    viewDA3.textContent = url && cloudLoadedModel === 'da3' && cloudLoadedUrl !== url ? '查看所选 DA3' : 'DA3 点云';
  },
  onView(url, scan) {
    userChosePath = false;
    selectedCloudIntent = 'da3';
    if (cloudLoaded && cloudLoadedModel === 'da3' && cloudLoadedUrl === url) { cancelCloudLoading(); setViewMode('cloud'); }
    else void loadPointCloud(url, scan, reconstructionToken, 'da3');
  },
});

scene.timeSource = () => video.currentTime || 0;
scene.onPose = (pose) => {
  const now = performance.now();
  if (now - lastPosePaint < 100) return;
  lastPosePaint = now;
  poseReadout.textContent = `俯仰 ${degrees(pose.pitch)} · 偏航 ${degrees(pose.yaw)} · 滚转 ${degrees(pose.roll)}`;
};

new ResizeObserver(() => scene.resize()).observe(viewer);

follow.addEventListener("change", () => {
  scene.following = follow.checked;
});
showFrames.addEventListener("change", () => {
  scene.setFramesVisible(showFrames.checked);
});
document.querySelector("#reset-view").addEventListener("click", () => scene.fit());
video.addEventListener("loadedmetadata", () => {
  if (video.videoWidth > 0) {
    scene.setProjectionAspect(video.videoWidth / video.videoHeight);
  }
});

function setViewMode(mode) {
  const cloud = mode === "cloud" && cloudLoaded;
  scene.setMode(cloud ? "cloud" : "path");
  viewPath.setAttribute("aria-pressed", String(!cloud));
  viewCloud.setAttribute("aria-pressed", String(cloud && cloudLoadedModel === 'da2'));
  viewDA3.setAttribute("aria-pressed", String(cloud && cloudLoadedModel === 'da3'));
  pathLegend.hidden = cloud;
  cloudLegend.hidden = !cloud;
  followControl.hidden = cloud;
  framesControl.hidden = cloud;
  poseReadout.hidden = cloud;
}

viewPath.addEventListener("click", () => {
  userChosePath = true;
  setViewMode("path");
});
viewCloud.addEventListener("click", () => {
  userChosePath = false;
  selectedCloudIntent = 'da2';
  if (cloudLoaded && cloudLoadedModel === 'da2' && cloudLoadedUrl === cloudUrl) { cancelCloudLoading(); setViewMode("cloud"); }
  else if (cloudUrl && reconstructionScan) void loadPointCloud(cloudUrl, reconstructionScan, reconstructionToken, 'da2');
});

function cancelCloudLoading() {
  if (!cloudController) return;
  cloudLoadSequence += 1;
  cloudController.abort();
  cloudController = null;
  pendingCloudModel = pendingCloudUrl = null;
  viewCloud.disabled = !cloudUrl;
  viewDA3.disabled = !da3Url;
  cloudViewStatus.textContent = cloudSummary;
}

async function loadPointCloud(url, scan, token, model = 'da2') {
  cloudController?.abort();
  const controller = new AbortController();
  cloudController = controller;
  pendingCloudModel = model;
  pendingCloudUrl = url;
  const sequence = ++cloudLoadSequence;
  if (model === 'da2') cloudUrl = url;
  viewCloud.disabled = !cloudUrl;
  viewDA3.disabled = !da3Url;
  const button = model === 'da3' ? viewDA3 : model === 'da2' ? viewCloud : null;
  if (button) button.disabled = true;
  cloudViewStatus.textContent = `正在加载 ${model.toUpperCase()} 点云…`;
  try {
    const response = await fetch(url, {signal: controller.signal, cache: "no-store"});
    if (!response.ok) throw new Error("无法下载点云");
    const buffer = await readPointCloud(response);
    if (token !== reconstructionToken || sequence !== cloudLoadSequence || controller.signal.aborted || selectedId !== scan.id) return;
    const data = parsePointCloud(buffer);
    if (token !== reconstructionToken || sequence !== cloudLoadSequence || controller.signal.aborted || selectedId !== scan.id) return;
    scene.setPointCloud(data);
    cloudLoaded = true;
    cloudLoadedModel = model;
    cloudLoadedUrl = url;
    if (button) { button.textContent = `${model.toUpperCase()} 点云`; button.disabled = false; }
    cloudLegend.textContent = model === 'object' ? '目标候选点云：分割和多视角一致性均待验证，尺度不保证准确。' : model === 'da3' ? 'DA3 实验点云：尺度依赖手机位姿，尚未验证实际尺寸或完成精确配准。' : 'DA2 实验点云：多帧直接叠加，尚未完成精确配准或降噪。';
    cloudSummary = data.displayed === data.count
      ? `显示 ${data.count.toLocaleString()} 个点`
      : `显示 ${data.displayed.toLocaleString()} / ${data.count.toLocaleString()} 个点（均匀抽样）`;
    cloudViewStatus.textContent = cloudSummary;
    if (!userChosePath && (!selectedCloudIntent || selectedCloudIntent === model)) setViewMode("cloud");
  } catch (error) {
    if (token !== reconstructionToken || sequence !== cloudLoadSequence || controller.signal.aborted || selectedId !== scan.id) return;
    cloudViewStatus.textContent = `点云加载失败：${error.message || "请重试"}`;
    if (button) { button.textContent = model === 'da3' ? '重试载入 DA3' : '重试载入点云'; button.disabled = false; }
  } finally {
    if (cloudController === controller) { cloudController = null; pendingCloudModel = pendingCloudUrl = null; }
  }
}

function reconstructionUrl(id) {
  return `/api/scans/${encodeURIComponent(id)}/reconstruction`;
}

function resetReconstruction() {
  reconstructionToken += 1;
  clearTimeout(reconstructionTimer);
  reconstructionTimer = null;
  reconstructionScan = null;
  cloudController?.abort();
  cloudController = null;
  pendingCloudModel = pendingCloudUrl = null;
  cloudLoadSequence += 1;
  cloudLoaded = false;
  cloudLoadedModel = null;
  cloudLoadedUrl = null;
  cloudSummary = '';
  cloudUrl = null;
  da3Url = null;
  selectedCloudIntent = null;
  userChosePath = false;
  viewCloud.disabled = true;
  viewCloud.textContent = "DA2 点云";
  viewDA3.textContent = "DA3 点云";
  viewDA3.disabled = true;
  cloudViewStatus.textContent = "";
  scene.clearPointCloud();
  setViewMode("path");
  reconstructionStart.hidden = true;
  reconstructionStart.disabled = false;
  reconstructionDownload.hidden = true;
  reconstructionDownload.removeAttribute("href");
}

function safePointCloudUrl(value, id) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value, window.location.origin);
    const expected = `${reconstructionUrl(id)}/point-cloud`;
    if (url.origin !== window.location.origin || url.pathname !== expected || url.search || url.hash) return null;
    return url.href;
  } catch (_) {
    return null;
  }
}

function displayReconstruction(data, scan) {
  reconstructionStart.hidden = true;
  reconstructionDownload.hidden = true;
  reconstructionDownload.removeAttribute("href");
  const message = typeof data.message === "string" ? data.message : "";
  if (data.status === "queued") {
    reconstructionStatus.textContent = "点云正在排队，扫描视频仍可查看。";
  } else if (data.status === "running") {
    reconstructionStatus.textContent = "正在生成实验点云，可能需要一些时间。";
  } else if (data.status === "completed") {
    const url = safePointCloudUrl(data.pointCloudUrl, scan.id);
    if (url) {
      reconstructionStatus.textContent = "DA2 实验点云已生成；它尚未完成多帧精确对齐。";
      reconstructionDownload.href = url;
      reconstructionDownload.download = `scan-${scan.id}.ply`;
      reconstructionDownload.hidden = false;
      cloudUrl = url;
      viewCloud.disabled = false;
      if (!cloudLoaded && !cloudController && !selectedCloudIntent) void loadPointCloud(url, scan, reconstructionToken);
    } else {
      reconstructionStatus.textContent = "点云已生成，但下载地址不可用。";
    }
  } else if (data.status === "failed") {
    reconstructionStatus.textContent = message ? `点云生成失败：${message}` : "点云生成失败。";
    if (scan.frameMetadataUrl) {
      reconstructionStart.textContent = "重试生成";
      reconstructionStart.hidden = false;
    }
  } else if (data.status === "unavailable") {
    reconstructionStatus.textContent = message || (scan.frameMetadataUrl
      ? "这次扫描尚未生成点云。"
      : "该扫描没有逐帧相机数据，无法生成点云。");
    if (scan.frameMetadataUrl) {
      reconstructionStart.textContent = "生成点云";
      reconstructionStart.hidden = false;
    }
  } else {
    reconstructionStatus.textContent = "无法识别点云处理状态。";
  }
}

function beginReconstructionUpdates(scan, preserveViewer = false) {
  if (preserveViewer) { clearTimeout(reconstructionTimer); reconstructionTimer = null; reconstructionStart.disabled = false; }
  else resetReconstruction();
  reconstructionScan = scan;
  reconstructionStatus.textContent = "正在查询点云处理状态…";
  const token = reconstructionToken;
  const update = async () => {
    try {
      const response = await fetch(reconstructionUrl(scan.id), { cache: "no-store" });
      if (token !== reconstructionToken) return;
      if (response.status === 404) {
        reconstructionStatus.textContent = "当前服务不提供点云状态。";
        return;
      }
      if (!response.ok) throw new Error("status unavailable");
      const data = await response.json();
      if (token !== reconstructionToken) return;
      displayReconstruction(data, scan);
      if (data.status === "queued" || data.status === "running") {
        reconstructionTimer = setTimeout(update, 2000);
      }
    } catch (_) {
      if (token !== reconstructionToken) return;
      reconstructionStatus.textContent = "点云状态暂时无法查询，正在重试。";
      reconstructionTimer = setTimeout(update, 5000);
    }
  };
  void update();
}

reconstructionStart.addEventListener("click", async () => {
  const scan = reconstructionScan;
  if (!scan) return;
  const token = reconstructionToken;
  reconstructionStart.disabled = true;
  reconstructionStatus.textContent = "正在提交点云任务…";
  try {
    const response = await fetch(reconstructionUrl(scan.id), { method: "POST" });
    if (token !== reconstructionToken) return;
    if (!response.ok && response.status !== 409) throw new Error("request failed");
    beginReconstructionUpdates(scan, true);
  } catch (_) {
    if (token !== reconstructionToken) return;
    reconstructionStatus.textContent = "无法提交点云任务，请稍后重试。";
    reconstructionStart.disabled = false;
  }
});

function degrees(radians) {
  return `${((radians * 180) / Math.PI).toFixed(1)}°`;
}

function describe(scan, extra) {
  const base = `时长 ${Number(scan.durationSec).toFixed(1)} 秒 · ${scan.sampleCount} 个样本`;
  return extra ? `${base} · ${extra}` : base;
}

function calibratedFrames(metadata, count = 12) {
  // 最后一帧离开视频结尾一点，避免浏览器寻址时被钳到末尾。
  const maxTime = metadata.frames.at(-1).videoTime - 0.1;
  const usable = metadata.frames.filter((f) => f._stableTracking && f.videoTime <= maxTime);
  if (!usable.length) return [];
  const first = usable[0].videoTime, last = usable.at(-1).videoTime;
  const selected = [];
  for (let i = 0; i < count; i++) {
    const target = first + (last-first) * i / Math.max(count-1, 1);
    const closest = usable.reduce((best, f) => Math.abs(f.videoTime-target) < Math.abs(best.videoTime-target) ? f : best);
    if (selected.at(-1) !== closest) selected.push(closest);
  }
  return selected;
}

async function selectScan(scan) {
  selectedId = scan.id;
  trajectoryDiagnostic.selectScan(scan);
  objectReconstruction.selectScan(scan);
  heightDiagnostic.selectScan(scan);
  scene.clearScan();
  for (const button of list.querySelectorAll(".scan")) {
    button.classList.toggle("selected", button.dataset.id === scan.id);
  }
  const token = ++captureToken;
  beginReconstructionUpdates(scan);
  da3Reconstruction.selectScan(scan);
  video.src = scan.videoUrl;
  poseReadout.textContent = "";
  const motion = await fetch(scan.motionUrl).then((response) => response.json());
  if (token !== captureToken) return;
  scene.setMotion(motion);
  let selectedFrames = null;
  let metadataWarning = "";
  if (scan.frameMetadataUrl) {
    try {
      const response = await fetch(scan.frameMetadataUrl);
      if (!response.ok) throw new Error("元数据不可用");
      const metadata = await response.json();
      if (token !== captureToken) return;
      if (metadata.schemaVersion !== 1 || !metadata.frames?.length || metadata.videoTrackTransform?.length !== 6) throw new Error("不支持的元数据");
      trajectoryDiagnostic.setFrameMetadata(metadata);
      markStableFrames(metadata.frames);
      scene.setFrameMetadata(metadata);
      selectedFrames = calibratedFrames(metadata);
    } catch (_) {
      if (token !== captureToken) return;
      trajectoryDiagnostic.metadataError();
      scene.setMotion(motion);
      metadataWarning = "帧数据读取失败，回退旧版估计 · ";
    }
  }
  const times = selectedFrames ? selectedFrames.map((frame) => frame.videoTime) : frameTimes(samplesWithPosition(motion));
  if (times.length === 0) {
    stats.textContent = describe(scan, "没有可投射的姿态");
    return;
  }
  stats.textContent = describe(scan, `正在采样视频帧 0/${times.length}`);
  try {
    const frames = await captureFrames(scan.videoUrl, times, {
      cancelled: () => token !== captureToken,
      onProgress: (done, total) => {
        if (token !== captureToken) return;
        stats.textContent = describe(scan, `正在采样视频帧 ${done}/${total}`);
      },
    });
    if (token !== captureToken) return;
    if (selectedFrames) frames.forEach((frame, index) => { frame.metadata = selectedFrames[index]; });
    scene.setFrames(frames);
    stats.textContent = describe(scan, selectedFrames ? `相机内参及位姿 · ${frames.length} 近似采样帧（固定预览距离）` : `${metadataWarning}旧版估计视场 · ${frames.length} 帧`);
  } catch (_) {
    if (token !== captureToken) return;
    stats.textContent = describe(scan, "视频帧未能投射");
  }
}

function renderList(scans) {
  list.replaceChildren();
  if (scans.length === 0) {
    const empty = document.createElement("div");
    empty.id = "empty";
    empty.textContent = "还没有扫描。";
    list.append(empty);
    return;
  }
  for (const scan of scans) {
    const button = document.createElement("button");
    button.className = "scan";
    button.dataset.id = scan.id;
    if (scan.id === selectedId) button.classList.add("selected");
    const title = document.createElement("strong");
    title.textContent = new Date(scan.createdAt).toLocaleString();
    const detail = document.createElement("span");
    detail.textContent = `${Number(scan.durationSec).toFixed(1)} 秒 · ${scan.sampleCount} 个样本`;
    button.append(title, detail);
    button.addEventListener("click", () => selectScan(scan));
    list.append(button);
  }
}

async function loadScans() {
  const response = await fetch("/api/scans", { cache: "no-store" });
  if (!response.ok) throw new Error("scan list unavailable");
  const scans = await response.json();
  const signature = JSON.stringify(scans.map((scan) => [scan.id, scan.createdAt, scan.durationSec, scan.sampleCount]));
  if (signature !== scansSignature) {
    scansSignature = signature;
    renderList(scans);
  }
  if (!selectedId && scans.length > 0) {
    // selectScan 异步开始加载画面；状态轮询独立进行。
    void selectScan(scans[0]).catch(() => { stats.textContent = "扫描数据加载失败。"; });
  } else if (scans.length === 0) {
    stats.textContent = "选择一次扫描。";
  }
}

async function refreshScans() {
  try {
    await loadScans();
  } catch (_) {
    if (!selectedId) stats.textContent = "扫描列表加载失败。";
  } finally {
    setTimeout(refreshScans, 10000);
  }
}

void refreshScans();
