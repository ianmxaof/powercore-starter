// Minimal ZIP writer (STORE method only — no compression) so this extension
// has no third-party dependency and no build step. Written fresh for Hub.
//
// Usage: const blob = pcHubBuildZip([{ name: "a.png", data: Uint8Array }, ...]);

const PC_ZIP_CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function pcHubCrc32(bytes) {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) {
    crc = PC_ZIP_CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function pcHubDosDateTime(date) {
  const time = ((date.getHours() << 11) | (date.getMinutes() << 5) | (date.getSeconds() >> 1)) & 0xffff;
  const dos = (((date.getFullYear() - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate()) & 0xffff;
  return { time, dos };
}

function pcHubWriteUint32LE(view, offset, value) {
  view.setUint32(offset, value, true);
}
function pcHubWriteUint16LE(view, offset, value) {
  view.setUint16(offset, value, true);
}

function pcHubBuildZip(entries) {
  const encoder = new TextEncoder();
  const now = pcHubDosDateTime(new Date());
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  entries.forEach(({ name, data }) => {
    const nameBytes = encoder.encode(name);
    const crc = pcHubCrc32(data);
    const size = data.length;

    const local = new DataView(new ArrayBuffer(30));
    pcHubWriteUint32LE(local, 0, 0x04034b50);
    pcHubWriteUint16LE(local, 4, 20);
    pcHubWriteUint16LE(local, 6, 0x0800); // general-purpose flag bit 11: filename is UTF-8
    pcHubWriteUint16LE(local, 8, 0); // STORE (no compression)
    pcHubWriteUint16LE(local, 10, now.time);
    pcHubWriteUint16LE(local, 12, now.dos);
    pcHubWriteUint32LE(local, 14, crc);
    pcHubWriteUint32LE(local, 18, size);
    pcHubWriteUint32LE(local, 22, size);
    pcHubWriteUint16LE(local, 26, nameBytes.length);
    pcHubWriteUint16LE(local, 28, 0);

    localParts.push(new Uint8Array(local.buffer), nameBytes, data);

    const central = new DataView(new ArrayBuffer(46));
    pcHubWriteUint32LE(central, 0, 0x02014b50);
    pcHubWriteUint16LE(central, 4, 20);
    pcHubWriteUint16LE(central, 6, 20);
    pcHubWriteUint16LE(central, 8, 0x0800); // general-purpose flag bit 11: filename is UTF-8
    pcHubWriteUint16LE(central, 10, 0);
    pcHubWriteUint16LE(central, 12, now.time);
    pcHubWriteUint16LE(central, 14, now.dos);
    pcHubWriteUint32LE(central, 16, crc);
    pcHubWriteUint32LE(central, 20, size);
    pcHubWriteUint32LE(central, 24, size);
    pcHubWriteUint16LE(central, 28, nameBytes.length);
    pcHubWriteUint16LE(central, 30, 0);
    pcHubWriteUint16LE(central, 32, 0);
    pcHubWriteUint16LE(central, 34, 0);
    pcHubWriteUint16LE(central, 36, 0);
    pcHubWriteUint32LE(central, 38, 0);
    pcHubWriteUint32LE(central, 42, offset);

    centralParts.push(new Uint8Array(central.buffer), nameBytes);

    const entrySize = local.byteLength + nameBytes.length + data.length;
    offset += entrySize;
  });

  const centralSize = centralParts.reduce((sum, part) => sum + part.length, 0);
  const centralOffset = offset;

  const end = new DataView(new ArrayBuffer(22));
  pcHubWriteUint32LE(end, 0, 0x06054b50);
  pcHubWriteUint16LE(end, 4, 0);
  pcHubWriteUint16LE(end, 6, 0);
  pcHubWriteUint16LE(end, 8, entries.length);
  pcHubWriteUint16LE(end, 10, entries.length);
  pcHubWriteUint32LE(end, 12, centralSize);
  pcHubWriteUint32LE(end, 16, centralOffset);
  pcHubWriteUint16LE(end, 20, 0);

  const allParts = [...localParts, ...centralParts, new Uint8Array(end.buffer)];
  return new Blob(allParts, { type: "application/zip" });
}
