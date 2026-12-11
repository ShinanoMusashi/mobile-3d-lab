# Offline DA3 resolution comparison

This optional research workflow runs `compare.py` twice on identical scan, model and ROI inputs: once at requested resolution 280 and once at 504. It retains each run's unmodified output NPZ, comparison report, stdout/stderr log, requested resolution, actual output shape, model inference wall time, and process wall time. Each input file including weights, video and metadata is hashed before and checked after both runs. Input timestamps, ARKit intrinsics and pose conventions are validated by `compare.py`; the wrapper additionally requires the same ordered input frame IDs and excludes all declared held-out extra views from those inputs. It never modifies inputs and requires a new output directory outside the scan and weights directory. No result is automatically deployed.

`commonObservations` gives median and P90 **unscaled** reprojection errors in input-image pixels on identical `(trackIndex, extraFrameIndex)` pairs surviving both runs. It is separate from the legacy `rawReprojectionPx`, which only includes observations where both raw and locally scaled predictions project in frame. It does not evaluate physical object height and does not establish 3D ground truth. Additional views use the same video, camera poses and tracks, and incorrect correspondences or reflective surfaces can cause shared errors. Compare coverage and actual sample counts before interpreting numbers. Image-space errors and track coverage do not guarantee bottle shape or size.

After preparing the same upstream DA3 CPU environment described in `README.md`, for a matching dataset use:

```sh
PYTHONPATH=/path/to/da3/src:/path/to/repo/m3l-backend python research/da3-comparison/run_resolution_evaluation.py \
  --scan-dir /path/to/scan --summary /path/to/roi/summary.json \
  --da2-depth /path/to/start-frame-axial-depth.npy --weights /path/to/DA3-SMALL \
  --indices 678 718 758 --output-dir /path/to/new/result
```

Frame indices are examples for 77b9, not general-purpose defaults. The DA2 depth file must correspond to the diagnostic start frame and use unrotated sensor coordinates. Its provenance cannot be proven from its bytes. A failure retains any partial output and logs for inspection and does not overwrite existing output. The earlier `compare.py` and calibration reports gain additive metadata fields (`modelOutputShape` and `unscaledExtraViewErrors`); existing metrics and scale-calibration logic remain unchanged.

Tests without private data: `cd research/da3-comparison && python -m unittest -q test_run_resolution_evaluation`, and `cd research/local-depth-evidence && python -m unittest -q test_trajectory_calibration`.

## Original 77b9 exploratory result

The inputs were 678/718/758. Frames 748 and 828 were held out from DA3 input. The 280 and 504 runs produced 210×280 and 378×504 depth maps; model inference took about 8.2 s and 29.7 s respectively on the CPU with two threads, excluding setup. Track regions were hand-selected using this same video. These are unscaled errors over identical held-out track/view observations:

| Region | Tracks / observations | 280 median / P90 px | 504 median / P90 px |
| --- | --- | --- | --- |
| Cap | 26 / 52 | 23.37 / 44.68 | 2.72 / 7.92 |
| Label | 35 / 70 | 4.06 / 16.18 | 4.99 / 27.02 |

The high-resolution run improves this cap consistency but worsens the label measurement. It does not demonstrate improved absolute dimensions or guarantee matching correctness. Approximate camera elevations at the sampled frames range from 50° to 84° above the horizontal, computed from camera positions to an approximate object center; they are not direct measurements of camera pitch or target visibility. No true horizontal side view was established in these samples.

To evaluate a second ROI without repeating inference:

```sh
python research/da3-comparison/evaluate_existing_region.py \
  --runs-dir /path/to/new/result --metadata /path/to/scan/frame_metadata.json \
  --summary /path/to/second-roi/summary.json --output /path/to/new/report.json
```

To generate PLY files and fixed-world-axis RGB and frame-color plots, with the DA3 environment and `PYTHONPATH` set as above:

```sh
python research/da3-comparison/compare_resolutions.py \
  --scan-dir /path/to/scan --first-npz /path/to/new/result/280/da3-depth.npz \
  --second-npz /path/to/new/result/504/da3-depth.npz --labels DA3-280 DA3-504 \
  --center 0.52 -0.40 0.06 --out /path/to/new/plots
```

The example center is specific to 77b9. Different output sampling densities produce different point counts and can make plots look denser; density is not an accuracy measure. Both views use the same cubic crop, axes and camera poses; overlapping points are overdrawn. `cd research/da3-comparison && PYTHONPATH=/path/to/repo/m3l-backend python -m unittest -q test_compare_resolutions` tests core camera geometry.
