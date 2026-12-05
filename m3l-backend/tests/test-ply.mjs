import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
const defaultPath = fileURLToPath(new URL('../m3l_backend/static/ply.js', import.meta.url));
const source = readFileSync(process.argv[2] || defaultPath, 'utf8');
const { parsePointCloud, readPointCloud } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
function makePly(count=2) {
  const header = Buffer.from(`ply\nformat binary_little_endian 1.0\nelement vertex ${count}\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n`, 'ascii');
  const buf = Buffer.alloc(header.length + count * 15); header.copy(buf);
  for (let i=0; i<count; i++) {
    const p=header.length+i*15;
    buf.writeFloatLE(i+0.5,p); buf.writeFloatLE(-2,p+4); buf.writeFloatLE(3,p+8);
    buf[p+12]=255; buf[p+13]=128; buf[p+14]=0;
  }
  return buf;
}
function arrayBuffer(b){return b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength)}
const raw=makePly(); const parsed=parsePointCloud(arrayBuffer(raw));
assert.equal(parsed.count,2); assert.equal(parsed.displayed,2);
assert.deepEqual(Array.from(parsed.positions),[0.5,-2,3,1.5,-2,3]);
assert.equal(parsed.colors[0],1); assert.ok(Math.abs(parsed.colors[1]-0.21586)<0.001); assert.equal(parsed.colors[2],0);
assert.throws(()=>parsePointCloud(arrayBuffer(raw.subarray(0,raw.length-1))),/不完整/);
const invalid=makePly(); invalid.writeFloatLE(NaN,invalid.length-15); assert.throws(()=>parsePointCloud(arrayBuffer(invalid)),/无效坐标/);
const changed=Buffer.from(raw); changed.write('char ',changed.indexOf('float')); assert.throws(()=>parsePointCloud(arrayBuffer(changed)),/格式不支持/);
const large=parsePointCloud(arrayBuffer(makePly(500001))); assert.equal(large.displayed,250001); assert.equal(large.positions[3],2.5);
const stream=new Response(new Uint8Array([1,2,3])); assert.deepEqual(Array.from(new Uint8Array(await readPointCloud(stream))),[1,2,3]);
await assert.rejects(()=>readPointCloud(new Response(null,{headers:{'content-length':String(81*1024*1024)}})),/过大/);
console.log('PLY format, XYZ/RGB, sampling, malformed input and bounded read passed');
