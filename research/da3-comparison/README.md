# DA3 vs DA2 local evidence (offline experiment)

This is a research comparison, not a production reconstruction, validated metric geometry, model upgrade, or complete 3D model. It reads an existing scan, a manually chosen trajectory diagnostic, and an existing DA2 axial-depth NPY for the diagnostic start frame. It runs the official DA3 Small on 3–5 original sensor-oriented frames and the recorded camera intrinsics and poses. It reports held-out spatial-block reprojection errors on extra tracked views. It never changes the input or point cloud, and must write into a new output directory outside the scan.

Research inputs and outputs may contain private imagery. Do not commit or publish scan data, trajectories, depth maps, or model weights.

## 77b9 exploratory result

Using DA3 input frames 678, 718 and 758 (280x210 network input), ARKit poses, and ROI tracks 758–818; extra tracked views 748 and 828 were not passed to DA3. DA2 is the previously generated 758 depth. Separate manual rectangles, informed by earlier tracks in this same recording, approximate the cap and label; they are not object masks. A 2x2 spatial split leaves two blocks out. `rawReprojectionPx` compares raw predicted depth against extra-view tracked coordinates on the held-out blocks, pooled over both views:

| Region | Held-out tracks | DA2 median / P90 px | DA3 median / P90 px |
|---|---:|---:|---:|
| Cap | 26 | 71.87 / 125.62 | 23.37 / 44.68 |
| Label | 35 | 49.65 / 97.20 | 4.06 / 16.18 |

The DA3 result uses pose-based alignment; its output scale is inferred, not verified metric truth. Pose estimates, tracks and candidate selection share the same video and may be correlated or incorrect. The rectangles may include background; reflections, occlusion and rotational symmetry remain unresolved. Differences in model, inputs, and resolution prevent attributing the effect to any one factor. Depth NPY provenance and optical-axis conventions cannot be proved from NPY bytes. Do not apply the fitted region scale to a whole image. Real measured dimensions or independent ground truth are still needed.

## Reproduce

The test used upstream ByteDance-Seed/Depth-Anything-3 commit `3d835ec1a5802d64a8b8b15f817a1ab54809bfe4`, model `depth-anything/DA3-SMALL` revision `e08cab65ca0ec38e7826075418411ab90cab4da3`, CPU-only PyTorch 2.15.0 and NumPy 1.26.4. Install the upstream runtime and model into an isolated environment, not the production web environment. Review the official project and model license before use. The official dependency list contains GPU/optional export packages; this specific CPU inference was tested with a minimal separately installed environment. All model files were downloaded before inference and inference was offline.

Example after setting `PYTHONPATH` to the official source `src` and this repository's `m3l-backend`, with the DA3 Python environment activated:

```sh
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 python research/da3-comparison/compare.py \
  --scan-dir /path/to/scan --summary /path/to/diagnostic/summary.json \
  --da2-depth /path/to/start-frame-axial-depth.npy --weights /path/to/DA3-SMALL \
  --indices 678 718 758 --resolution 280 --output-dir /path/to/new/output
```

Inputs must be from the same scan and frame, with video PTS matching metadata. The script checks pose convention, video/metadata times, image size, and input/extra-view separation. Its intrinsics check refuses unhandled cropping, but does not establish that the camera calibration, pose, or NPY origin are correct. When reproducing on another scan, obtain a matching DA2 depth and a new trajectory diagnostic with extra views outside the DA3 inputs; this example's frame indices are scene-specific.

Test spatial split and geometry: `cd research/local-depth-evidence && python -m unittest -q test_trajectory_calibration`.

## Same-frame point-cloud comparison

`pointcloud_comparison.py` reads the DA3 output NPZ from `compare.py`, three matching DA2 raw-sensor depth arrays, and the scan. It exports separate RGB PLYs and fixed-world-axis X/Y and X/Z plots, with the same input frames, camera poses, 280×210 sampled pixels, world axes and crop. It validates output intrinsics and extrinsics against metadata. Neither cloud applies point registration, learned masks, smoothing, or scale fitting by this script. DA3 uses its pose-aligned output; DA2 uses its original metric predictions. View plots are orthographic projections with overdraw, not surface reconstructions. Color-by-frame plots use red/green/blue for input order.

For 77b9 we used DA2 frames 678, 718, 758 and DA3 NPZ containing those same frames, common crop center `(0.52, -0.40, 0.06)` in ARKit world meters, and 2.7 m / 0.8 m cubes. Both clouds contain 176,400 valid sampled points before plotting. The overview cube shows 161,187 DA2 and 176,400 DA3 points. The 0.8 m cube contains no DA2 points, so an empty DA2 panel is expected and reflects this fixed world crop, not an absence of DA2 output. The crop center was chosen using existing cap/label tracks; it is not independent ground truth. Individual scene detail, physical dimensions, and accuracy remain unvalidated. Input depth arrays must be manually matched to the correct video frame; the script cannot establish their provenance.

```sh
PYTHONPATH=/path/to/repo/m3l-backend python research/da3-comparison/pointcloud_comparison.py \
  --scan-dir /path/to/scan --da3-npz /path/to/new/da3-depth.npz \
  --da2-depth /path/to/frame-678.npy /path/to/frame-718.npy /path/to/frame-758.npy \
  --center 0.52 -0.40 0.06 --out /path/to/new/point-cloud-output
```

`center` is scene-specific. Tests: `cd research/da3-comparison && PYTHONPATH=/path/to/repo/m3l-backend python -m unittest -q test_pointcloud_comparison`.
