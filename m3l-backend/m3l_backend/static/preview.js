import { captureFrames } from "./frames.js";
import { frameTimes, markStableFrames, samplesWithPosition } from "./pose.js";
import { PathScene } from "./scene.js";

const list = document.querySelector("#list");
const video = document.querySelector("#video");
const stats = document.querySelector("#stats");
const poseReadout = document.querySelector("#pose");
const follow = document.querySelector("#follow");
const showFrames = document.querySelector("#show-frames");
const viewer = document.querySelector("#viewer");

const scene = new PathScene(document.querySelector("#view"));
let selectedId = null;
let captureToken = 0;
let lastPosePaint = 0;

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

function degrees(radians) {
  return `${((radians * 180) / Math.PI).toFixed(1)}°`;
}

function describe(scan, extra) {
  const base = `时长 ${Number(scan.durationSec).toFixed(1)} 秒 · ${scan.sampleCount} 个样本`;
  return extra ? `${base} · ${extra}` : base;
}

function calibratedFrames(metadata, count = 12) {
  // Keep the final sample clear of video end so browser seeking cannot clamp it.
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
  for (const button of list.querySelectorAll(".scan")) {
    button.classList.toggle("selected", button.dataset.id === scan.id);
  }
  const token = ++captureToken;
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
      markStableFrames(metadata.frames);
      scene.setFrameMetadata(metadata);
      selectedFrames = calibratedFrames(metadata);
    } catch (_) {
      if (token !== captureToken) return;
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
  const scans = await fetch("/api/scans").then((response) => response.json());
  renderList(scans);
  if (scans.length > 0) await selectScan(scans[0]);
  else stats.textContent = "选择一次扫描。";
}

loadScans().catch(() => {
  stats.textContent = "扫描列表加载失败。";
});
