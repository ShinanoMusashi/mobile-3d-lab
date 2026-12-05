/** Parse the application's binary little-endian XYZ/RGB PLY point cloud.
 * This deliberately accepts the project's own vertex-only schema, not arbitrary PLY.
 */
export function parsePointCloud(buffer) {
  const bytes = new Uint8Array(buffer);
  const marker = new TextEncoder().encode("end_header\n");
  const endLimit = Math.min(bytes.length, 8192);
  let start = -1;
  for (let i = 0; i <= endLimit - marker.length; i++) {
    let match = true;
    for (let j = 0; j < marker.length; j++) {
      if (bytes[i + j] !== marker[j]) { match = false; break; }
    }
    if (match) { start = i + marker.length; break; }
  }
  if (start < 0) throw new Error("无效点云文件头");
  const header = new TextDecoder('ascii').decode(bytes.subarray(0, start)).split("\n");
  if (header[0] !== 'ply' || header[1] !== 'format binary_little_endian 1.0') throw new Error("不支持的点云格式");
  const countMatch = /^element vertex ([0-9]+)$/.exec(header[2] || '');
  if (!countMatch) throw new Error("无效点云数量");
  const count = Number(countMatch[1]);
  if (!Number.isSafeInteger(count) || count < 1 || count > 5000000) throw new Error("点云数量超出可显示范围");
  const schema = ['property float x', 'property float y', 'property float z', 'property uchar red', 'property uchar green', 'property uchar blue', 'end_header', ''];
  if (header.slice(3).join('\n') !== schema.join('\n') || start + count * 15 !== bytes.length) throw new Error("点云数据不完整或格式不支持");
  // Uniformly sample the entire file so all captured frames contribute.
  const step = Math.ceil(count / 500000);
  const displayed = Math.ceil(count / step);
  const positions = new Float32Array(displayed * 3);
  const colors = new Float32Array(displayed * 3);
  const view = new DataView(buffer);
  // Three.js vertex colors are linear while the PLY stores sRGB camera bytes.
  const linear = Array.from({length: 256}, (_, i) => {
    const v = i / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  for (let i = 0; i < displayed; i++) {
    const offset = start + i * step * 15;
    for (let k = 0; k < 3; k++) {
      const value = view.getFloat32(offset + k * 4, true);
      if (!Number.isFinite(value)) throw new Error("点云包含无效坐标");
      positions[i * 3 + k] = value;
      colors[i * 3 + k] = linear[view.getUint8(offset + 12 + k)];
    }
  }
  return {positions, colors, count, displayed};
}

/** Read at most 80 MB, including when Content-Length is unavailable. */
export async function readPointCloud(response) {
  const maxBytes = 80 * 1024 * 1024;
  const length = Number(response.headers.get("content-length"));
  if (Number.isFinite(length) && length > maxBytes) throw new Error("点云文件过大，无法在网页中显示");
  if (!response.body?.getReader) {
    const data = await response.arrayBuffer();
    if (data.byteLength > maxBytes) throw new Error("点云文件过大，无法在网页中显示");
    return data;
  }
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        throw new Error("点云文件过大，无法在网页中显示");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.byteLength; }
  return result.buffer;
}
