#!/usr/bin/env python3
"""Back-project selected RGB/depth frames using recorded ARKit or ARCore camera poses.

Inputs are experimental: each .npy must be a 2-D, original-sensor-orientation,
full-resolution array of *axial Z depth* in metres. Estimated metric scale and
the model's depth convention are assumptions, not validated measurements. The
combined PLY is an overlay of points, not a registered or fused reconstruction.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np


def validate_frame(frame, width, height):
    if frame.get("trackingState") != "normal":
        raise ValueError(f"frame {frame['videoTime']} does not have normal tracking")
    if (frame["imageWidth"], frame["imageHeight"]) != (width, height):
        raise ValueError("raw video dimensions do not match captured image dimensions")
    k = np.asarray(frame["intrinsics"], dtype=np.float64)
    pose = np.asarray(frame["cameraToWorld"], dtype=np.float64)
    if k.shape != (3, 3) or pose.shape != (4, 4) or not np.isfinite(k).all() or not np.isfinite(pose).all():
        raise ValueError("invalid camera matrix or transform")
    if k[0, 0] <= 0 or k[1, 1] <= 0 or not np.allclose(k[2], [0, 0, 1], atol=1e-5):
        raise ValueError("unsupported camera intrinsics")
    r = pose[:3, :3]
    if (not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-5)
            or not np.allclose(r.T @ r, np.eye(3), atol=1e-3)
            or not np.isclose(np.linalg.det(r), 1, atol=1e-3)):
        raise ValueError("cameraToWorld is not a rigid transform")
    return k, pose


def project(rgb, depth, k, pose, stride, min_depth, max_depth):
    """Apply inverse K, CV-to-AR axes (x,-y,-z), then cameraToWorld."""
    height, width = rgb.shape[:2]
    if rgb.shape != (height, width, 3) or depth.shape != (height, width):
        raise ValueError("depth must match raw RGB dimensions exactly")
    v, u = np.mgrid[0:height:stride, 0:width:stride]
    z = depth[::stride, ::stride]
    valid = np.isfinite(z) & (z >= min_depth) & (z <= max_depth)
    if not valid.any():
        raise ValueError("no finite depth values remain after filtering")
    pixels = np.vstack((u[valid], v[valid], np.ones(valid.sum())))
    rays = np.linalg.solve(k, pixels)
    if not np.allclose(rays[2], 1, atol=1e-5):
        raise ValueError("unsupported intrinsics: rays do not have unit optical depth")
    camera_points = rays * z[valid]
    camera_points[1:] *= -1
    world = pose[:3, :3] @ camera_points + pose[:3, 3:4]
    colors = rgb[::stride, ::stride][valid]
    return world.T.astype(np.float32), colors.astype(np.uint8), z[valid]


def write_ply(path, points, colors):
    vertices = np.empty(len(points), dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                           ("red", "u1"), ("green", "u1"), ("blue", "u1")])
    vertices["x"], vertices["y"], vertices["z"] = points.T
    vertices["red"], vertices["green"], vertices["blue"] = colors.T
    header = ("ply\nformat binary_little_endian 1.0\n"
              f"element vertex {len(vertices)}\n"
              "property float x\nproperty float y\nproperty float z\n"
              "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
    with path.open("wb") as file:
        file.write(header.encode("ascii"))
        vertices.tofile(file)


def write_diagnostic(path, point_sets):
    """Produce a two-view diagram in frame colors; requires optional OpenCV."""
    try:
        import cv2
    except ImportError:
        return False
    palette = [(220, 80, 50), (70, 160, 255), (75, 200, 115), (220, 120, 210),
               (200, 200, 75), (105, 135, 255)]  # BGR
    canvas = np.full((540, 1100, 3), 22, dtype=np.uint8)
    data = np.concatenate(point_sets)
    for panel, (horizontal, vertical, title) in enumerate(((0, 2, "TOP: X / Z"), (0, 1, "SIDE: X / Y"))):
        left = panel * 550
        xlo, xhi = np.percentile(data[:, horizontal], [1, 99])
        ylo, yhi = np.percentile(data[:, vertical], [1, 99])
        span = max(float(xhi - xlo), float(yhi - ylo), 1e-6)
        xmid, ymid = (xlo + xhi) / 2, (ylo + yhi) / 2
        scale = 440 / span
        for frame_no, points in enumerate(point_sets):
            px = np.rint((points[:, horizontal] - xmid) * scale + left + 275).astype(int)
            py = np.rint(275 - (points[:, vertical] - ymid) * scale).astype(int)
            visible = (px >= left + 35) & (px < left + 515) & (py >= 40) & (py < 510)
            canvas[py[visible], px[visible]] = palette[frame_no % len(palette)]
        cv2.rectangle(canvas, (left + 35, 40), (left + 515, 510), (100, 100, 100), 1)
        cv2.putText(canvas, title, (left + 40, 27), cv2.FONT_HERSHEY_SIMPLEX, .55, (235, 235, 235), 1, cv2.LINE_AA)
    cv2.putText(canvas, "colors = frame index; 1-99 percentile view; not RGB", (35, 533),
                cv2.FONT_HERSHEY_SIMPLEX, .4, (200, 200, 200), 1, cv2.LINE_AA)
    for i in range(len(point_sets)):
        x = 550 + i * 70
        cv2.putText(canvas, f"F{i:02d}", (x, 533), cv2.FONT_HERSHEY_SIMPLEX, .4, palette[i % len(palette)], 1, cv2.LINE_AA)
    if not cv2.imwrite(str(path), canvas):
        raise OSError("failed to write diagnostic image")
    return True


def run(scan_dir, output_dir, requested, stride, min_depth, max_depth):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise ValueError("ffmpeg and ffprobe must be installed and on PATH")
    if stride < 1 or not 0 < min_depth < max_depth:
        raise ValueError("stride must be positive and 0 < min-depth < max-depth")
    metadata = json.loads((scan_dir / "frame_metadata.json").read_text())
    if tuple(metadata.get(k) for k in ("schemaVersion", "imageCoordinates", "matrixLayout")) != (
            1, "captured-image-pixels", "row-major") or metadata.get("coordinateSystem") not in (
            "arkit-world-y-up-meters", "arcore-world-y-up-meters"):
        raise ValueError("unsupported frame metadata format")
    frames = metadata["frames"]
    if not frames:
        raise ValueError("no captured frames")
    video = scan_dir / "video.mp4"
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:frame=best_effort_timestamp_time", "-of", "json", str(video)],
                           check=True, text=True, capture_output=True)
    info = json.loads(probe.stdout)
    width, height = info["streams"][0]["width"], info["streams"][0]["height"]
    pts = np.asarray([float(f["best_effort_timestamp_time"]) for f in info["frames"]])
    if len(pts) != len(frames):
        raise ValueError("video and metadata frame counts differ")
    selected = []
    for requested_time, depth_path in requested:
        if not np.isfinite(requested_time) or not 0 <= requested_time <= frames[-1]["videoTime"]:
            raise ValueError("requested time must be within the metadata video time range")
        index = min(range(len(frames)), key=lambda i: abs(frames[i]["videoTime"] - requested_time))
        frame = frames[index]
        if abs(frame["videoTime"] - requested_time) > 0.05:
            raise ValueError(f"no metadata frame within 50 ms of {requested_time}s")
        if abs(pts[index] - frame["videoTime"]) > 0.002:
            raise ValueError(f"video PTS and frame metadata mismatch at index {index}")
        if index in [item[0] for item in selected]:
            raise ValueError("two requested times refer to the same frame")
        k, pose = validate_frame(frame, width, height)
        depth = np.load(depth_path, allow_pickle=False)
        if depth.shape != (height, width) or not np.issubdtype(depth.dtype, np.number):
            raise ValueError(f"{depth_path}: expected numeric depth array with shape {(height, width)}")
        selected.append((index, requested_time, Path(depth_path), frame, k, pose, depth))
    selected.sort(key=lambda item: item[0])
    expression = "select=" + "+".join(f"eq(n\\,{item[0]})" for item in selected)
    result = subprocess.run(["ffmpeg", "-v", "error", "-noautorotate", "-i", str(video), "-vf", expression,
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            check=True, capture_output=True)
    pixels = np.frombuffer(result.stdout, np.uint8)
    if pixels.size != len(selected) * width * height * 3:
        raise ValueError("decoded RGB frame count or dimensions do not match")
    images = pixels.reshape((len(selected), height, width, 3))
    # Prepare all results before creating output, so invalid inputs leave no partial files.
    point_sets, color_sets, report_frames = [], [], []
    for image, (index, requested_time, depth_path, frame, k, pose, depth) in zip(images, selected):
        points, colors, valid_depth = project(image, depth, k, pose, stride, min_depth, max_depth)
        point_sets.append(points)
        color_sets.append(colors)
        report_frames.append({"videoTime": frame["videoTime"], "requestedTime": requested_time,
                              "frameIndex": index, "trackingState": frame["trackingState"],
                              "depthFile": str(depth_path), "pointCount": len(points),
                              "depthMedianMeters": float(np.median(valid_depth)),
                              "depthP05P95Meters": [float(x) for x in np.percentile(valid_depth, [5, 95])]})
    output_dir.mkdir(parents=True, exist_ok=False)
    for number, (points, colors) in enumerate(zip(point_sets, color_sets)):
        file_name = f"frame_{number:03d}.ply"
        write_ply(output_dir / file_name, points, colors)
        report_frames[number]["ply"] = file_name
    write_ply(output_dir / "combined.ply", np.concatenate(point_sets), np.concatenate(color_sets))
    preview_written = write_diagnostic(output_dir / "frame_overlay.png", point_sets)
    report = {"scan": str(scan_dir), "depthConvention": "assumed optical-axis Z depth, meters",
              "imageCoordinates": "unrotated captured image pixels",
              "worldCoordinates": metadata.get("coordinateSystem"),
              "depthValidityRangeMeters": [min_depth, max_depth], "pixelStride": stride,
              "frameResults": report_frames, "diagnosticImage": "frame_overlay.png" if preview_written else None,
              "note": "Raw overlay of unregistered point clouds; estimated scale and model depth convention are unverified."}
    (output_dir / "manifest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan_dir", type=Path)
    parser.add_argument("output_dir", type=Path, help="new output directory; must not already exist")
    parser.add_argument("--frame", nargs=2, action="append", required=True,
                        metavar=("VIDEO_TIME_SECONDS", "DEPTH_NPY"), help="repeat for each selected frame")
    parser.add_argument("--stride", type=int, default=4, help="sample every Nth pixel (default: 4)")
    parser.add_argument("--min-depth", type=float, default=0.05, help="discard nearer values (m)")
    parser.add_argument("--max-depth", type=float, default=20.0, help="discard farther values (m)")
    args = parser.parse_args()
    run(args.scan_dir, args.output_dir, [(float(time), path) for time, path in args.frame],
        args.stride, args.min_depth, args.max_depth)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError, json.JSONDecodeError,
            subprocess.CalledProcessError, np.linalg.LinAlgError) as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
