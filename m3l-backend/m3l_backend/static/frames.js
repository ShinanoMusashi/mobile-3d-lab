function once(target, eventName) {
  return new Promise((resolve, reject) => {
    const fail = () => {
      cleanup();
      reject(new Error("视频无法解码"));
    };
    const succeed = () => {
      cleanup();
      resolve();
    };
    const cleanup = () => {
      target.removeEventListener(eventName, succeed);
      target.removeEventListener("error", fail);
    };
    target.addEventListener(eventName, succeed);
    target.addEventListener("error", fail);
  });
}

function seek(video, time) {
  const clamped = Math.min(Math.max(time, 0), Math.max(video.duration - 0.04, 0));
  if (Math.abs(video.currentTime - clamped) < 0.001 && video.readyState >= 2) {
    return Promise.resolve();
  }
  const pending = once(video, "seeked");
  video.currentTime = clamped;
  return pending;
}

function paint(video) {
  const width = 192;
  const height = Math.max(1, Math.round((width * video.videoHeight) / video.videoWidth));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  canvas.getContext("2d").drawImage(video, 0, 0, width, height);
  return canvas;
}

/** Seek a hidden copy of the scan video and copy frames onto canvases. */
export async function captureFrames(url, times, { onProgress, cancelled } = {}) {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  video.crossOrigin = "anonymous";
  video.style.display = "none";
  document.body.append(video);
  video.src = url;
  const frames = [];
  try {
    await once(video, "loadeddata");
    if (!video.videoWidth) throw new Error("视频没有画面");
    for (let index = 0; index < times.length; index += 1) {
      if (cancelled?.()) return frames;
      await seek(video, times[index]);
      if (cancelled?.()) return frames;
      frames.push({ time: times[index], canvas: paint(video) });
      onProgress?.(index + 1, times.length);
    }
    return frames;
  } finally {
    video.removeAttribute("src");
    video.load();
    video.remove();
  }
}
