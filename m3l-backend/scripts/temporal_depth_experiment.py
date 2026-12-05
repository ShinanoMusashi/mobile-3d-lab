#!/usr/bin/env python3
"""Offline anchored temporal depth-scale experiment; no backend integration.

Uses existing normal-tracking frame/depth files. First scale must come from an
external reference. SIFT + ratio/RANSAC + ARKit geometry produce static
correspondences. A reserved per-frame ROI is NEVER used to estimate scales.
This is an exploratory uniform-scale hypothesis, not accuracy or a measurement.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
import cv2
import numpy as np
import calibrate_depth as cal


def estimate_scale(
    v1,
    v2,
    camera_delta,
    previous,
    minimum=12,
    smoothing=0.8,
    max_step=0.4,
    max_relative_mad=0.15,
):
    """Estimate next positive scale using 3D residuals and prior scale.

    For each point, minimize ||delta + s2*v2 - previous*v1|| in s2; use a
    robust median, reject inconsistent observations and limit relative changes.
    Inputs are unscaled world-frame ray vectors, camera translation in metres.
    """
    if not (
        np.isfinite(previous)
        and previous > 0
        and (0 < smoothing <= 1)
        and (0 < max_step < 1)
    ):
        raise ValueError("Invalid scale, smoothing or step")
    if v1.shape != v2.shape or v1.ndim != 2 or v1.shape[1] != 3:
        raise ValueError("Expected matched N x 3 vectors")
    den = np.sum(v2 * v2, axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        candidates = np.sum(v2 * (previous * v1 - camera_delta), axis=1) / den
    candidates = candidates[np.isfinite(candidates) & (candidates > 0) & (den > 1e-08)]
    if len(candidates) < minimum:
        raise ValueError(
            f"Only {len(candidates)} valid scale candidates; need {minimum}"
        )
    median = float(np.median(candidates))
    mad = float(np.median(np.abs(candidates - median)))
    if mad / median > max_relative_mad:
        raise ValueError(
            f"Scale candidates inconsistent: relative MAD {mad / median:.3f}"
        )
    proposed = float(
        np.clip(median, previous * (1 - max_step), previous * (1 + max_step))
    )
    # Interpolate in log space to keep multiplicative scales positive.
    updated = float(
        np.exp((1 - smoothing) * np.log(previous) + smoothing * np.log(proposed))
    )
    return (
        updated,
        {
            "candidates": len(candidates),
            "median": median,
            "relativeMad": mad / median,
            "limited": not np.isclose(proposed, median),
            "proposed": proposed,
        },
    )


def inside(xy, box, size):
    """Box [xmin,ymin,xmax,ymax] normalized in raw, unrotated image coordinates."""
    x = xy[:, 0] / size[0]
    y = xy[:, 1] / size[1]
    return (x >= box[0]) & (x <= box[2]) & (y >= box[1]) & (y <= box[3])


def vectors(pair, frames, roots, shape):
    result = []
    for xy, K, T, frame in (
        (pair["xy1"], pair["K1"], pair["T1"], frames[0]),
        (pair["xy2"], pair["K2"], pair["T2"], frames[1]),
    ):
        zmap = np.load(
            roots / f"depth_{frame['videoTime']:.6f}.npy", allow_pickle=False
        )
        if zmap.shape != shape:
            raise ValueError("Invalid depth shape")
        u = np.rint(xy[:, 0] / pair["scaleX"]).astype(int)
        v = np.rint(xy[:, 1] / pair["scaleY"]).astype(int)
        valid = (u >= 0) & (u < shape[1]) & (v >= 0) & (v < shape[0])
        z = np.full(len(u), np.nan)
        z[valid] = zmap[v[valid], u[valid]]
        rays = np.linalg.solve(K, np.c_[xy, np.ones(len(xy))].T)
        result.append((T[:3, :3] @ np.diag([1.0, -1.0, -1.0]) @ rays * z).T)
    return result


def residual(v1, v2, delta, s1, s2, mask):
    x = np.linalg.norm(delta + s2 * v2[mask] - s1 * v1[mask], axis=1)
    return [float(x) for x in np.quantile(x, [0.5, 0.9])]


def run(scan, result, anchor, out, boxes, smoothing):
    if not np.isfinite(anchor) or not 0.05 <= anchor <= 3:
        raise ValueError("Anchor must be positive and within [0.05, 3]")
    meta = json.loads((scan / "frame_metadata.json").read_text())
    manifest = json.loads((result / "manifest.json").read_text())
    recorded = meta["frames"]
    picked = manifest["frameResults"]
    if tuple(
        (
            meta.get(k)
            for k in (
                "schemaVersion",
                "coordinateSystem",
                "imageCoordinates",
                "matrixLayout",
            )
        )
    ) != (1, "arkit-world-y-up-meters", "captured-image-pixels", "row-major"):
        raise ValueError("Unsupported metadata convention")
    if not 2 <= len(picked) <= 20:
        raise ValueError("Expected 2–20 selected frames")
    times = [float(x["videoTime"]) for x in picked]
    if any((not np.isfinite(t) for t in times)) or any(
        (a >= b for (a, b) in zip(times, times[1:]))
    ):
        raise ValueError("Frames must be time ordered")
    if not recorded or any(not np.isfinite(f["videoTime"]) for f in recorded):
        raise ValueError("Invalid recorded frame timestamps")
    indices = [
        min(range(len(recorded)), key=lambda i: abs(recorded[i]["videoTime"] - t))
        for t in times
    ]
    frames = [recorded[i] for i in indices]
    if len(set(indices)) != len(indices) or any(
        (
            abs(f["videoTime"] - t) > 1e-05 or f["trackingState"] != "normal"
            for (f, t) in zip(frames, times)
        )
    ):
        raise ValueError("Frames must match distinct normal-tracking metadata")
    if boxes is not None:
        if len(boxes) != len(frames) or any(
            (
                len(b) != 4 or not (0 <= b[0] < b[2] <= 1 and 0 <= b[1] < b[3] <= 1)
                for b in boxes
            )
        ):
            raise ValueError("One valid normalized ROI per frame is required")
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height:frame=best_effort_timestamp_time",
                "-of",
                "json",
                str(scan / "video.mp4"),
            ]
        )
    )
    w, h = (probe["streams"][0]["width"], probe["streams"][0]["height"])
    pts = [float(x["best_effort_timestamp_time"]) for x in probe["frames"]]
    if len(pts) != len(recorded) or any(
        (
            not np.isfinite(pts[i])
            or abs(pts[i] - f["videoTime"]) > 0.002
            or (f["imageWidth"], f["imageHeight"]) != (w, h)
            for (i, f) in zip(indices, frames)
        )
    ):
        raise ValueError("PTS or image size mismatch")
    roots = []
    for item in picked:
        p = (result / item["depthFile"]).resolve()
        if (
            not p.is_relative_to(result.resolve())
            or not p.is_file()
            or p.name != f"depth_{item['videoTime']:.6f}.npy"
        ):
            raise ValueError("Invalid depth path or name")
        roots.append(p.parent)
    if len(set(roots)) != 1:
        raise ValueError("Depths must share a directory")
    nw = min(w, 1280)
    nh = round(h * nw / w)
    expr = (
        "select="
        + "+".join((f"eq(n\\,{i})" for i in indices))
        + f",scale={nw}:{nh},format=gray"
    )
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-noautorotate",
            "-i",
            str(scan / "video.mp4"),
            "-vf",
            expr,
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ]
    )
    if len(raw) != len(indices) * nw * nh:
        raise ValueError("Unexpected decoded frame count")
    images = np.frombuffer(raw, np.uint8).reshape(len(indices), nh, nw)
    sift = cv2.SIFT_create(nfeatures=5000)
    cv2.setRNGSeed(0)
    feats = [sift.detectAndCompute(im, None) for im in images]
    scales = [anchor]
    pairs = []
    # Explicit reserved ROIs, not the legacy left/right split, define the fit.
    cal.TRAIN_X_MAX = 1.1
    for i in range(len(frames) - 1):
        entry = {"times": times[i : i + 2]}
        try:
            pair = cal.match_pair(
                feats[i], feats[i + 1], frames[i], frames[i + 1], (nw, nh), (h, w)
            )
            pair = cal.data_pair(
                pair, frames[i], frames[i + 1], roots[:1], (h, w), "left"
            )
            v1, v2 = vectors(pair, frames[i : i + 2], roots[0], (h, w))
            valid = (
                pair["mask"] & np.isfinite(v1).all(axis=1) & np.isfinite(v2).all(axis=1)
            )
            if boxes is None:
                evaluation = np.zeros_like(valid)
                train = valid
            else:
                r1 = inside(pair["xy1"], boxes[i], (nw, nh))
                r2 = inside(pair["xy2"], boxes[i + 1], (nw, nh))
                train = valid & ~r1 & ~r2
                evaluation = valid & r1 & r2
            entry.update(
                {
                    "validMatches": int(valid.sum()),
                    "fitCount": int(train.sum()),
                    "reservedCount": int(evaluation.sum()),
                    "baselineMetersARKit": pair["baseline"],
                }
            )
            if scales[-1] is None:
                raise ValueError("Previous update unavailable; no automatic recovery")
            tiles = set(
                zip(
                    (pair["xy1"][train, 0] / nw * 4).astype(int),
                    (pair["xy1"][train, 1] / nh * 4).astype(int),
                )
            )
            entry["fitGridTiles"] = len(tiles)
            if len(tiles) < 2:
                raise ValueError("Fit matches occupy fewer than two image tiles")
            scale, quality = estimate_scale(
                v1[train],
                v2[train],
                pair["T2"][:3, 3] - pair["T1"][:3, 3],
                scales[-1],
                smoothing=smoothing,
            )
            scales.append(scale)
            entry["update"] = quality
            for name, mask in [("fit", train), ("reserved", evaluation)]:
                if mask.sum() < 3:
                    entry[name] = {
                        "count": int(mask.sum()),
                        "reason": "fewer than 3 points; no statistics",
                    }
                    continue
                delta = pair["T2"][:3, 3] - pair["T1"][:3, 3]
                entry[name] = {
                    "count": int(mask.sum()),
                    "originalMedianP90M": residual(v1, v2, delta, 1, 1, mask),
                    "fixedAnchorMedianP90M": residual(
                        v1, v2, delta, anchor, anchor, mask
                    ),
                    "adaptiveMedianP90M": residual(
                        v1, v2, delta, scales[-2], scales[-1], mask
                    ),
                    "coverageP10P90": np.quantile(
                        pair["xy1"][mask] / [nw, nh], [0.1, 0.9], axis=0
                    ).tolist(),
                }
        except (ValueError, cv2.error, np.linalg.LinAlgError) as e:
            # A failed update is unknown, never an implicitly accepted fixed scale.
            if len(scales) == i + 1:
                scales.append(None)
            else:
                scales[-1] = None
            entry["failure"] = str(e)
        pairs.append(entry)
    report = {
        "method": "experimental sequential robust per-frame scale from matched static features and ARKit pose",
        "frameSeconds": times,
        "firstAnchor": anchor,
        "smoothing": smoothing,
        "adaptiveScales": scales,
        "pairs": pairs,
        "roiMeaning": "Raw-sensor-normalized evaluation boxes; excluded from fit in both frames. Overlapping 3D surface/feature tracks may still leak.",
        "limitations": [
            "Per-frame global multiplicative scale is an unverified model hypothesis.",
            "Fixed scale is externally supplied; absolute accuracy depends on anchor and pose; there is no ground truth.",
            "Samples may be correlated and same planar surface; ROI separation does not establish independence.",
            "SIFT gating depends on ARKit poses and static matching; insufficient baseline, occlusion, repeated texture and reflections can fail.",
            "Held-out ROI might contain no reliable features; no missing metrics are fabricated.",
            "Raw coordinates/PTS must correspond to depth maps; matching filenames cannot prove provenance.",
            "This script does not modify source or automatically enable corrections.",
        ],
    }
    with out.open("x", encoding="utf-8") as output_file:
        json.dump(report, output_file, indent=2, ensure_ascii=False, allow_nan=False)
        output_file.write("\n")
    print(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scan", type=Path)
    p.add_argument("result", type=Path)
    p.add_argument(
        "--anchor",
        type=float,
        required=True,
        help="first-frame depth scale from independently supplied reference",
    )
    p.add_argument("--output", type=Path, required=True, help="new report file")
    p.add_argument(
        "--reserve-boxes",
        type=Path,
        help="JSON array with per-frame raw image normalized heldout boxes",
    )
    p.add_argument("--smoothing", type=float, default=0.8)
    args = p.parse_args()
    try:
        if args.output.exists() or not args.output.parent.is_dir():
            raise ValueError("Output must be a new file in an existing directory")
        boxes = (
            json.loads(args.reserve_boxes.read_text()) if args.reserve_boxes else None
        )
        run(args.scan, args.result, args.anchor, args.output, boxes, args.smoothing)
    except (
        ValueError,
        KeyError,
        IndexError,
        OSError,
        subprocess.CalledProcessError,
        cv2.error,
        np.linalg.LinAlgError,
    ) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
