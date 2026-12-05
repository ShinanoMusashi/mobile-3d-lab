import json

from fastapi.testclient import TestClient

from m3l_backend.main import create_app


def _clip(samples=None) -> str:
    body = {
        "startedAt": "2026-12-05T03:00:00Z",
        "endedAt": "2026-12-05T03:00:01.500Z",
        "coordinateSystem": "arkit-world-y-up-meters",
        "samples": samples
        if samples is not None
        else [
            {
                "t": 0.0,
                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                "orientation": {"pitch": 0.0, "yaw": 0.1, "roll": 0.0},
                "rotationRate": {"x": 0.0, "y": 0.0, "z": 0.0},
                "acceleration": {"x": 0.0, "y": 9.8, "z": 0.0},
                "linearAcceleration": {"x": 0.0, "y": 0.0, "z": 0.0},
                "tracking": "normal",
            },
            {
                "t": 1.5,
                "position": {"x": 0.2, "y": 0.0, "z": -0.4},
                "orientation": {"pitch": 0.0, "yaw": 0.4, "roll": 0.0},
                "rotationRate": {"x": 0.0, "y": 0.2, "z": 0.0},
                "acceleration": {"x": 0.1, "y": 9.7, "z": 0.0},
                "linearAcceleration": {"x": 0.1, "y": -0.1, "z": 0.0},
                "tracking": "normal",
            },
        ],
    }
    return json.dumps(body)


def test_upload_and_read_back(tmp_path):
    client = TestClient(create_app(tmp_path))
    video = b"fake-video-bytes"

    created = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", video, "video/mp4")},
        data={"motion": _clip()},
    )
    assert created.status_code == 200
    body = created.json()
    assert body["durationSec"] == 1.5
    assert body["sampleCount"] == 2

    listed = client.get("/api/scans")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [body["id"]]

    detail = client.get(f"/api/scans/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["videoUrl"] == f"/api/scans/{body['id']}/video"

    saved_video = client.get(body["videoUrl"])
    assert saved_video.status_code == 200
    assert saved_video.content == video
    assert saved_video.headers["content-type"].startswith("video/mp4")

    saved_motion = client.get(body["motionUrl"])
    assert saved_motion.status_code == 200
    motion = saved_motion.json()
    assert motion["coordinateSystem"] == "arkit-world-y-up-meters"
    assert motion["samples"][1]["position"] == {"x": 0.2, "y": 0.0, "z": -0.4}


def test_missing_video_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    response = client.post("/api/scans", data={"motion": _clip()})
    assert response.status_code == 422


def test_invalid_motion_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    broken = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": "{not-json"},
    )
    assert broken.status_code == 422

    empty_samples = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": _clip(samples=[])},
    )
    assert empty_samples.status_code == 422
    assert client.get("/api/scans").json() == []


def test_arcore_coordinate_system_is_stored(tmp_path):
    client = TestClient(create_app(tmp_path))
    motion = json.loads(_clip())
    motion["coordinateSystem"] = "arcore-world-y-up-meters"
    created = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4")},
        data={"motion": json.dumps(motion)},
    )
    assert created.status_code == 200
    saved = client.get(created.json()["motionUrl"])
    assert saved.json()["coordinateSystem"] == "arcore-world-y-up-meters"


def test_empty_video_is_rejected(tmp_path):
    client = TestClient(create_app(tmp_path))
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"", "video/mp4")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422


def test_preview_page_opens(tmp_path):
    client = TestClient(create_app(tmp_path))
    page = client.get("/")
    assert page.status_code == 200
    assert 'id="video"' in page.text
    assert 'id="view"' in page.text
    assert "/static/preview.js" in page.text

    script = client.get("/static/preview.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    scene = client.get("/static/scene.js")
    assert scene.status_code == 200
    vendor = client.get("/static/vendor/three.module.js")
    assert vendor.status_code == 200
    assert "javascript" in vendor.headers["content-type"]
    controls = client.get("/static/vendor/addons/controls/OrbitControls.js")
    assert controls.status_code == 200

    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    assert "/api/scans" in spec.json()["paths"]


def _frame_metadata():
    return {
        "schemaVersion": 1,
        "coordinateSystem": "arkit-world-y-up-meters",
        "imageCoordinates": "captured-image-pixels",
        "matrixLayout": "row-major",
        "videoTrackTransform": [1, 0, 0, 1, 0, 0],
        "frames": [
            {
                "timestamp": 123.0,
                "videoTime": 0.0,
                "imageWidth": 1920,
                "imageHeight": 1440,
                "intrinsics": [[1000, 0, 960], [0, 1000, 720], [0, 0, 1]],
                "cameraToWorld": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                "trackingState": "normal",
                "trackingReason": None,
            }
        ],
    }


def test_frame_metadata_upload_and_old_scan_compatibility(tmp_path):
    client = TestClient(create_app(tmp_path))
    video = ("scan.mp4", b"video", "video/mp4")
    old = client.post("/api/scans", files={"video": video}, data={"motion": _clip()})
    assert old.status_code == 200
    assert old.json()["frameMetadataUrl"] is None
    assert client.get(f"/api/scans/{old.json()['id']}/frame-metadata").status_code == 404

    # Old persisted meta.json files predate the optional URL field.
    meta_path = tmp_path / old.json()["id"] / "meta.json"
    old_meta = json.loads(meta_path.read_text())
    old_meta.pop("frameMetadataUrl")
    meta_path.write_text(json.dumps(old_meta))
    assert client.get(f"/api/scans/{old.json()['id']}").json()["frameMetadataUrl"] is None

    metadata = _frame_metadata()
    created = client.post(
        "/api/scans",
        files={"video": video, "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert created.status_code == 200
    url = created.json()["frameMetadataUrl"]
    assert url == f"/api/scans/{created.json()['id']}/frame-metadata"
    assert client.get(url).json() == metadata
    assert client.get(f"/api/scans/{created.json()['id']}").json()["frameMetadataUrl"] == url


def test_bad_frame_metadata_rejected_without_creating_scan(tmp_path):
    client = TestClient(create_app(tmp_path))
    metadata = _frame_metadata()
    metadata["frames"][0]["cameraToWorld"] = [[1]]
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4"),
               "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422
    assert client.get("/api/scans").json() == []

    metadata = _frame_metadata()
    metadata["frames"].append(metadata["frames"][0].copy())
    response = client.post(
        "/api/scans",
        files={"video": ("scan.mp4", b"video", "video/mp4"),
               "frame_metadata": ("frame_metadata.json", json.dumps(metadata), "application/json")},
        data={"motion": _clip()},
    )
    assert response.status_code == 422
    assert client.get("/api/scans").json() == []
