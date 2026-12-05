import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import { poseAt, preparePoses, samplesWithPosition } from "./pose.js";

const VERTICAL_FOV_DEG = 55;
const PROJECTION_DISTANCE = 0.28;

function disposeObject(object) {
  object.traverse((node) => {
    node.geometry?.dispose();
    const materials = node.material ? [].concat(node.material) : [];
    for (const material of materials) {
      material.map?.dispose();
      material.dispose();
    }
  });
}

function frustumLines(aspect, distance, color) {
  const halfH = Math.tan(THREE.MathUtils.degToRad(VERTICAL_FOV_DEG) / 2) * distance;
  const halfW = halfH * aspect;
  const z = -distance;
  const corners = [
    [-halfW, -halfH, z],
    [halfW, -halfH, z],
    [halfW, halfH, z],
    [-halfW, halfH, z],
  ];
  const positions = [];
  for (const corner of corners) positions.push(0, 0, 0, ...corner);
  for (let index = 0; index < corners.length; index += 1) {
    positions.push(...corners[index], ...corners[(index + 1) % corners.length]);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  return new THREE.LineSegments(
    geometry,
    new THREE.LineBasicMaterial({ color }),
  );
}

function projectedPlane(canvas, distance) {
  const aspect = canvas.width / Math.max(canvas.height, 1);
  const halfH = Math.tan(THREE.MathUtils.degToRad(VERTICAL_FOV_DEG) / 2) * distance;
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(halfH * 2 * aspect, halfH * 2),
    new THREE.MeshBasicMaterial({
      map: texture,
      transparent: true,
      opacity: 0.9,
      side: THREE.DoubleSide,
      depthWrite: false,
    }),
  );
  plane.position.z = -distance;
  return { plane, aspect };
}

// Back-project raw sensor pixels into ARKit's camera frame, whose viewing axis is -Z.
function calibratedCorners(frame, distance) {
  const [[fx, , cx], [, fy, cy]] = frame.intrinsics;
  const { imageWidth: w, imageHeight: h } = frame;
  if (!(fx > 0 && fy > 0 && w > 0 && h > 0)) throw new Error("无效相机内参");
  return [[0, 0], [w, 0], [w, h], [0, h]].map(([x, y]) => [
    (x - cx) * distance / fx,
    -(y - cy) * distance / fy,
    -distance,
  ]);
}

function calibratedFrustum(corners, color) {
  const positions = [];
  for (const corner of corners) positions.push(0, 0, 0, ...corner);
  for (let i = 0; i < corners.length; i++) positions.push(...corners[i], ...corners[(i + 1) % corners.length]);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  return new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ color }));
}

function calibratedPlane(canvas, frame, trackTransform, distance) {
  const corners = calibratedCorners(frame, distance);
  const [a, b, c, d, tx, ty] = trackTransform;
  const pixels = [[0, 0], [frame.imageWidth, 0], [frame.imageWidth, frame.imageHeight], [0, frame.imageHeight]];
  let displayPixels = pixels.map(([x, y]) => [a*x + c*y + tx, b*x + d*y + ty]);
  const predictedWidth = Math.max(...displayPixels.map((p) => p[0])) - Math.min(...displayPixels.map((p) => p[0]));
  const predictedHeight = Math.max(...displayPixels.map((p) => p[1])) - Math.min(...displayPixels.map((p) => p[1]));
  const aspect = canvas.width / canvas.height;
  const aspectError = (x) => Math.abs(Math.log(aspect / x));
  if (aspectError(frame.imageWidth / frame.imageHeight) + 0.03 < aspectError(predictedWidth / predictedHeight)) {
    // Some decoders expose unrotated raw pixels; preserve their mapping.
    displayPixels = pixels;
  }
  const xs = displayPixels.map((p) => p[0]);
  const ys = displayPixels.map((p) => p[1]);
  const minX = Math.min(...xs), minY = Math.min(...ys);
  const width = Math.max(...xs) - minX, height = Math.max(...ys) - minY;
  if (!(width > 0 && height > 0)) throw new Error("无效视频变换");
  // drawImage(video) uses the browser's displayed (track-rotated) video orientation.
  const uvs = displayPixels.flatMap(([x, y]) => [(x-minX)/width, 1-(y-minY)/height]);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(corners.flat(), 3));
  geometry.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex([0, 3, 1, 1, 3, 2]);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const plane = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({
    map: texture, transparent: true, opacity: 0.9, side: THREE.DoubleSide, depthWrite: false,
  }));
  return { plane, corners };
}

export class PathScene {
  constructor(canvas) {
    this.canvas = canvas;
    this.samples = [];
    this.frameMetadata = null;
    this.lastFrustumTime = -Infinity;
    this.aspect = 9 / 16;
    this.framesVisible = true;
    this.mode = "path";
    this.fitTarget = new THREE.Vector3();
    this.fitDistance = 2;
    this.disposed = false;
    this.following = true;
    this.timeSource = null;
    this.onPose = null;
    this.scratchPosition = new THREE.Vector3();
    this.scratchQuaternion = new THREE.Quaternion();
    this.euler = new THREE.Euler(0, 0, 0, "YXZ");
    this.angles = { pitch: 0, yaw: 0, roll: 0 };

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x10151b);
    this.camera = new THREE.PerspectiveCamera(50, 1, 0.02, 200);
    this.camera.position.set(1.4, 1.1, 1.4);
    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      powerPreference: "high-performance",
    });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25));

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.target.set(0, 0, 0);

    this.scene.add(new THREE.HemisphereLight(0xd7e6f5, 0x1b242e, 1.4));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(2, 4, 1.5);
    this.scene.add(sun);
    this.scene.add(new THREE.AmbientLight(0xffffff, 0.35));

    this.pathGroup = new THREE.Group();
    this.framesGroup = new THREE.Group();
    this.cloudGroup = new THREE.Group();
    this.cloudGroup.visible = false;
    this.rig = new THREE.Group();
    this.phone = new THREE.Group();
    this.rig.add(this.phone);
    this.scene.add(this.pathGroup, this.framesGroup, this.cloudGroup, this.rig);
    this.buildPhone();
    this.setProjectionAspect(this.aspect);

    this.resize();
    this.tick();
  }

  buildPhone() {
    const body = new THREE.Mesh(
      new THREE.BoxGeometry(0.09, 0.18, 0.012),
      new THREE.MeshStandardMaterial({
        color: 0x2c333c,
        metalness: 0.3,
        roughness: 0.55,
      }),
    );
    const screen = new THREE.Mesh(
      new THREE.PlaneGeometry(0.074, 0.15),
      new THREE.MeshStandardMaterial({
        color: 0xd5e8f6,
        emissive: 0x16384f,
        roughness: 0.35,
      }),
    );
    screen.position.z = 0.0062;
    const lens = new THREE.Mesh(
      new THREE.CircleGeometry(0.008, 24),
      new THREE.MeshStandardMaterial({ color: 0x0d1014, metalness: 0.7, roughness: 0.25 }),
    );
    lens.position.set(0.022, 0.068, -0.0062);
    lens.rotation.y = Math.PI;
    const look = new THREE.ArrowHelper(
      new THREE.Vector3(0, 0, -1),
      new THREE.Vector3(0, 0, 0),
      0.28,
      0xffcc66,
      0.06,
      0.035,
    );
    this.phone.add(body, screen, lens, look);
  }

  setProjectionAspect(aspect) {
    if (!aspect || !Number.isFinite(aspect)) return;
    this.aspect = aspect;
    if (this.frameMetadata) return;
    if (this.frustum) {
      this.rig.remove(this.frustum);
      disposeObject(this.frustum);
    }
    this.frustum = frustumLines(aspect, PROJECTION_DISTANCE, 0xffcc66);
    this.rig.add(this.frustum);
  }

  clearScan() {
    this.samples = [];
    this.frameMetadata = null;
    this.rig.visible = false;
    this.clearFrames();
    this.clearPointCloud();
    for (const child of [...this.pathGroup.children]) {
      this.pathGroup.remove(child);
      disposeObject(child);
    }
  }

  setMotion(motion) {
    this.frameMetadata = null;
    this.setProjectionAspect(this.aspect);
    this.samples = preparePoses(samplesWithPosition(motion));
    this.rebuildPath();
    this.clearFrames();
    this.rig.visible = this.mode === "path" && this.samples.length > 0;
    if (this.samples.length > 0 && this.mode === "path") this.setTime(this.samples[0].t);
    if (this.mode === "path") this.fit();
  }

  setFrameMetadata(metadata) {
    this.frameMetadata = metadata;
    this.lastFrustumTime = -Infinity;
    this.samples = metadata.frames.map((frame) => {
      const m = new THREE.Matrix4().set(...frame.cameraToWorld.flat());
      const position = new THREE.Vector3();
      const quaternion = new THREE.Quaternion();
      m.decompose(position, quaternion, new THREE.Vector3());
      return { t: frame.videoTime, position, quaternion, stable: frame._stableTracking, stableRun: frame._stableRun };
    });
    this.rebuildPath();
    this.clearFrames();
    this.rig.visible = this.mode === "path" && this.samples.length > 0;
    if (this.samples.length > 0 && this.mode === "path") this.setTime(this.samples[0].t);
    if (this.mode === "path") this.fit();
  }

  rebuildPath() {
    for (const child of [...this.pathGroup.children]) {
      this.pathGroup.remove(child);
      disposeObject(child);
    }
    const points = this.samples.filter((sample) => sample.stable !== false).map((sample) => sample.position);
    // Break the path at gaps or limited tracking, rather than drawing invented segments.
    let run = [];
    const addRun = () => {
      if (run.length >= 2) {
        const geometry = new THREE.BufferGeometry().setFromPoints(run);
        this.pathGroup.add(new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: 0x8fd3ff })));
      }
      run = [];
    };
    let previousRun = null;
    for (const sample of this.samples) {
      if (sample.stable === false) {
        addRun();
        previousRun = null;
      } else {
        if (previousRun !== null && sample.stableRun !== previousRun) addRun();
        run.push(sample.position);
        previousRun = sample.stableRun ?? null;
      }
    }
    addRun();
    if (points.length > 0) {
      const box = new THREE.Box3().setFromPoints(points);
      const center = box.getCenter(new THREE.Vector3());
      const span = Math.max(box.getSize(new THREE.Vector3()).length(), 0.4);
      const radius = THREE.MathUtils.clamp(span * 0.012, 0.015, 0.06);
      this.pathGroup.add(marker(points[0], 0x3ddc84, radius));
      this.pathGroup.add(marker(points[points.length - 1], 0xff6b6b, radius));
      const gridSize = Math.max(2, Math.ceil(span * 2));
      const grid = new THREE.GridHelper(gridSize, Math.min(gridSize * 2, 40), 0x3d4d60, 0x24303c);
      grid.position.set(center.x, box.min.y, center.z);
      this.pathGroup.add(grid);
      const axes = new THREE.AxesHelper(span * 0.18);
      axes.position.copy(grid.position);
      this.pathGroup.add(axes);
      const phoneHeight = THREE.MathUtils.clamp(span * 0.16, 0.16, 0.55);
      this.phone.scale.setScalar(phoneHeight / 0.18);
    }
  }

  setFrames(frames) {
    this.clearFrames();
    for (const frame of frames) {
      if (
        !poseAt(
          this.samples,
          frame.time,
          this.scratchPosition,
          this.scratchQuaternion,
        )
      ) {
        continue;
      }
      const group = new THREE.Group();
      group.position.copy(this.scratchPosition);
      group.quaternion.copy(this.scratchQuaternion);
      if (frame.metadata && this.frameMetadata) {
        const { plane, corners } = calibratedPlane(frame.canvas, frame.metadata, this.frameMetadata.videoTrackTransform, PROJECTION_DISTANCE);
        group.add(plane, calibratedFrustum(corners, 0x8fd3ff));
      } else {
        const { plane, aspect } = projectedPlane(frame.canvas, PROJECTION_DISTANCE);
        group.add(plane, frustumLines(aspect, PROJECTION_DISTANCE, 0x8fd3ff));
      }
      this.framesGroup.add(group);
    }
    this.framesGroup.visible = this.mode === "path" && this.framesVisible;
  }

  setPointCloud(data) {
    this.clearPointCloud();
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(data.positions, 3));
    geometry.setAttribute("color", new THREE.BufferAttribute(data.colors, 3));
    geometry.computeBoundingBox();
    const span = geometry.boundingBox.getSize(new THREE.Vector3()).length();
    const material = new THREE.PointsMaterial({
      size: THREE.MathUtils.clamp(span * 0.0025, 0.003, 0.025),
      vertexColors: true, sizeAttenuation: true,
    });
    this.cloudGroup.add(new THREE.Points(geometry, material));
    if (this.mode === "cloud") this.fit();
  }

  clearPointCloud() {
    for (const child of [...this.cloudGroup.children]) {
      this.cloudGroup.remove(child);
      disposeObject(child);
    }
  }

  setMode(mode) {
    this.mode = mode === "cloud" ? "cloud" : "path";
    this.pathGroup.visible = this.mode === "path";
    this.framesGroup.visible = this.mode === "path" && this.framesVisible;
    this.cloudGroup.visible = this.mode === "cloud";
    this.rig.visible = this.mode === "path" && this.samples.length > 0;
    this.fit();
  }

  setFramesVisible(visible) {
    this.framesVisible = visible;
    this.framesGroup.visible = this.mode === "path" && visible;
  }

  clearFrames() {
    for (const child of [...this.framesGroup.children]) {
      this.framesGroup.remove(child);
      disposeObject(child);
    }
  }

  setTime(time) {
    if (
      !poseAt(this.samples, time, this.scratchPosition, this.scratchQuaternion)
    ) {
      return null;
    }
    if (this.frameMetadata) {
      const frames = this.frameMetadata.frames;
      let lo = 0, hi = frames.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (frames[mid].videoTime <= time) lo = mid; else hi = mid - 1;
      }
      const frame = frames[lo];
      const next = frames[lo + 1];
      const betweenRuns = next && time > frame.videoTime && next._stableRun !== frame._stableRun;
      if (!frame._stableTracking || betweenRuns || time - frame.videoTime > 0.1) {
        this.rig.visible = false;
        return null;
      }
      this.rig.visible = true;
    }
    this.rig.position.copy(this.scratchPosition);
    this.rig.quaternion.copy(this.scratchQuaternion);
    if (this.frameMetadata && Math.abs(time - this.lastFrustumTime) >= 0.25) {
      const frames = this.frameMetadata.frames;
      let lo = 0, hi = frames.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (frames[mid].videoTime <= time) lo = mid; else hi = mid - 1;
      }
      if (this.frustum) {
        this.rig.remove(this.frustum);
        disposeObject(this.frustum);
      }
      this.frustum = calibratedFrustum(calibratedCorners(frames[lo], PROJECTION_DISTANCE), 0xffcc66);
      this.rig.add(this.frustum);
      this.lastFrustumTime = time;
    }
    this.euler.setFromQuaternion(this.scratchQuaternion, "YXZ");
    this.angles.pitch = this.euler.x;
    this.angles.yaw = this.euler.y;
    this.angles.roll = this.euler.z;
    return this.angles;
  }

  fit() {
    const box = new THREE.Box3();
    const cloud = this.cloudGroup.children[0];
    if (this.mode === "cloud" && cloud?.geometry.boundingBox) {
      box.copy(cloud.geometry.boundingBox);
    } else {
      const points = this.samples.filter((sample) => sample.stable !== false).map((sample) => sample.position);
      if (points.length > 0) box.setFromPoints(points);
      else box.setFromCenterAndSize(new THREE.Vector3(), new THREE.Vector3(1, 1, 1));
    }
    const center = box.getCenter(this.fitTarget);
    const span = Math.max(box.getSize(new THREE.Vector3()).length(), 0.6);
    this.fitDistance = span * 1.35;
    this.controls.target.copy(center);
    this.camera.position.copy(center).add(
      new THREE.Vector3(this.fitDistance * 0.85, this.fitDistance * 0.62, this.fitDistance),
    );
    this.camera.near = Math.max(span / 500, 0.01);
    this.camera.far = Math.max(span * 40, 20);
    this.camera.updateProjectionMatrix();
    this.controls.maxDistance = span * 12;
    this.controls.update();
  }

  resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const width = Math.max(parent.clientWidth, 1);
    const height = Math.max(parent.clientHeight, 1);
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
  }

  tick() {
    if (this.disposed) return;
    if (this.mode === "path" && this.following && this.timeSource && this.samples.length > 0) {
      const angles = this.setTime(this.timeSource());
      if (angles) this.onPose?.(angles);
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    requestAnimationFrame(() => this.tick());
  }

  dispose() {
    this.disposed = true;
    this.controls.dispose();
    this.clearFrames();
    this.clearPointCloud();
    disposeObject(this.pathGroup);
    disposeObject(this.phone);
    this.renderer.dispose();
  }
}

function marker(position, color, radius) {
  const mesh = new THREE.Mesh(
    new THREE.SphereGeometry(radius, 18, 12),
    new THREE.MeshStandardMaterial({ color, roughness: 0.45 }),
  );
  mesh.position.copy(position);
  return mesh;
}
