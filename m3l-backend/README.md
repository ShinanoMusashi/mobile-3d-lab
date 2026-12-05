# m3l-backend

接收手机上传的扫描视频和一份 motion 数据，并在浏览器里预览视频和空间路径。

OpenAPI 由 FastAPI 生成：`/openapi.json` 和 `/docs`。

## 运行

`uv sync` 会按 `.python-version` 准备 Python 3.11。

```bash
cd m3l-backend
uv sync
uv run uvicorn m3l_backend.main:app --host 0.0.0.0 --port 8000
```

浏览器打开 http://127.0.0.1:8000 。

手机和电脑在同一局域网时，App 使用电脑的局域网地址：

```bash
flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000
```

把地址换成这台电脑的实际 IP。扫描文件写在 `m3l-backend/data/scans/`，不进入 Git。

## 测试

```bash
uv run pytest
```
