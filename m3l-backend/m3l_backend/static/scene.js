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

export class PathScene {
  constructor(canvas) {
    this.canvas = canvas;
    this.samples = [];
    this.aspect = 9 / 16;
    this.framesVisible = true;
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
    this.rig = new THREE.Group();
    this.phone = new THREE.Group();
    this.rig.add(this.phone);
    this.scene.add(this.pathGroup, this.framesGroup, this.rig);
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
    if (this.frustum) {
      this.rig.remove(this.frustum);
      disposeObject(this.frustum);
    }
    this.frustum = frustumLines(aspect, PROJECTION_DISTANCE, 0xffcc66);
    this.rig.add(this.frustum);
  }

  setMotion(motion) {
    this.samples = preparePoses(samplesWithPosition(motion));
    this.rebuildPath();
    this.clearFrames();
    this.rig.visible = this.samples.length > 0;
    if (this.samples.length > 0) this.setTime(this.samples[0].t);
    this.fit();
  }

  rebuildPath() {
    for (const child of [...this.pathGroup.children]) {
      this.pathGroup.remove(child);
      disposeObject(child);
    }
    const points = this.samples.map((sample) => sample.position);
    if (points.length >= 2) {
      const geometry = new THREE.BufferGeometry().setFromPoints(points);
      this.pathGroup.add(
        new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: 0x8fd3ff })),
      );
    }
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
      const { plane, aspect } = projectedPlane(frame.canvas, PROJECTION_DISTANCE);
      group.add(plane, frustumLines(aspect, PROJECTION_DISTANCE, 0x8fd3ff));
      this.framesGroup.add(group);
    }
    this.framesGroup.visible = this.framesVisible;
  }

  setFramesVisible(visible) {
    this.framesVisible = visible;
    this.framesGroup.visible = visible;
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
    this.rig.position.copy(this.scratchPosition);
    this.rig.quaternion.copy(this.scratchQuaternion);
    this.euler.setFromQuaternion(this.scratchQuaternion, "YXZ");
    this.angles.pitch = this.euler.x;
    this.angles.yaw = this.euler.y;
    this.angles.roll = this.euler.z;
    return this.angles;
  }

  fit() {
    const points = this.samples.map((sample) => sample.position);
    const box = new THREE.Box3();
    if (points.length > 0) box.setFromPoints(points);
    else box.setFromCenterAndSize(new THREE.Vector3(), new THREE.Vector3(1, 1, 1));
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
    if (this.following && this.timeSource && this.samples.length > 0) {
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
