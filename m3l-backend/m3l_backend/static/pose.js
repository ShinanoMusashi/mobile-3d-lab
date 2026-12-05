import * as THREE from "three";

// Stored pitch, yaw, and roll are the YXZ Euler angles of the camera pose.
// That matches the Android quaternion conversion and ARKit's eulerAngles.
export function quaternionFromOrientation(orientation) {
  const euler = new THREE.Euler(0, 0, 0, "YXZ");
  if (orientation) {
    euler.set(orientation.pitch, orientation.yaw, orientation.roll, "YXZ");
  }
  return new THREE.Quaternion().setFromEuler(euler);
}

export function samplesWithPosition(motion) {
  return motion.samples
    .filter((sample) => sample.position)
    .slice()
    .sort((a, b) => a.t - b.t);
}

/** Positions and quaternions computed once, with flips removed so slerp stays continuous. */
export function preparePoses(samples) {
  const prepared = [];
  for (const sample of samples) {
    const quaternion = quaternionFromOrientation(sample.orientation);
    const previous = prepared[prepared.length - 1];
    if (previous && previous.quaternion.dot(quaternion) < 0) {
      quaternion.x = -quaternion.x;
      quaternion.y = -quaternion.y;
      quaternion.z = -quaternion.z;
      quaternion.w = -quaternion.w;
    }
    prepared.push({
      t: sample.t,
      position: vector(sample.position),
      quaternion,
    });
  }
  return prepared;
}

function vector(position) {
  return new THREE.Vector3(position.x, position.y, position.z);
}

export function poseAt(samples, time, outPosition, outQuaternion) {
  if (samples.length === 0) return false;
  const first = samples[0];
  const last = samples[samples.length - 1];
  if (time <= first.t) {
    outPosition.copy(first.position);
    outQuaternion.copy(first.quaternion);
    return true;
  }
  if (time >= last.t) {
    outPosition.copy(last.position);
    outQuaternion.copy(last.quaternion);
    return true;
  }
  let low = 0;
  let high = samples.length - 1;
  while (low + 1 < high) {
    const mid = (low + high) >> 1;
    if (samples[mid].t <= time) low = mid;
    else high = mid;
  }
  const previous = samples[low];
  const next = samples[high];
  const span = next.t - previous.t;
  const alpha = span <= 0 ? 0 : (time - previous.t) / span;
  outPosition.lerpVectors(previous.position, next.position, alpha);
  outQuaternion.copy(previous.quaternion).slerp(next.quaternion, alpha);
  return true;
}

export function frameTimes(samples, count = 12) {
  const usable = samples.filter((sample) => sample.position && sample.orientation);
  if (usable.length === 0) return [];
  const start = usable[0].t;
  const end = usable[usable.length - 1].t;
  if (end <= start) return [start];
  const steps = Math.min(count, usable.length);
  const times = [];
  for (let index = 0; index < steps; index += 1) {
    const target = start + ((end - start) * index) / Math.max(steps - 1, 1);
    let best = usable[0];
    let bestDelta = Infinity;
    for (const sample of usable) {
      const delta = Math.abs(sample.t - target);
      if (delta < bestDelta) {
        best = sample;
        bestDelta = delta;
      }
    }
    if (times.length === 0 || times[times.length - 1] !== best.t) {
      times.push(best.t);
    }
  }
  return times;
}

/** Keep only continuous normal tracking runs lasting at least one second. */
export function markStableFrames(frames) {
  const maxGap = 0.1;
  let run = [];
  let runId = 0;
  const flush = () => {
    if (run.length > 1 && run.at(-1).videoTime - run[0].videoTime >= 1) {
      for (const frame of run) {
        frame._stableTracking = true;
        frame._stableRun = runId;
      }
      runId += 1;
    }
    run = [];
  };
  for (const frame of frames) {
    frame._stableTracking = false;
    frame._stableRun = null;
    if (frame.trackingState !== 'normal') {
      flush();
      continue;
    }
    if (run.length && frame.videoTime - run.at(-1).videoTime > maxGap) flush();
    run.push(frame);
  }
  flush();
}
