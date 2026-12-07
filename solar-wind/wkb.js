/**
 * 解析 PostGIS / ISO WKB hex, 供 select=geom 的点与面使用.
 * 不依赖 wkx / Buffer, 以适配本仓库的无构建静态页.
 */

function hexToView(hex) {
  const clean = String(hex).trim().replace(/^0x/i, "");
  if (!clean || clean.length % 2 !== 0 || /[^0-9a-f]/i.test(clean)) {
    throw new Error("invalid WKB hex");
  }
  const bytes = new Uint8Array(clean.length / 2);
  for (let i = 0; i < bytes.length; i += 1) {
    bytes[i] = Number.parseInt(clean.slice(i * 2, i * 2 + 2), 16);
  }
  return new DataView(bytes.buffer);
}

function classifyType(type) {
  let hasZ = false;
  let hasM = false;
  let hasSrid = false;
  let base = type;

  if (type & 0x20000000 || type & 0x40000000 || type & 0x80000000) {
    hasSrid = (type & 0x20000000) !== 0;
    hasZ = (type & 0x40000000) !== 0;
    hasM = (type & 0x80000000) !== 0;
    base = type & 0xff;
  } else if (type >= 3000 && type < 4000) {
    hasZ = true;
    hasM = true;
    base = type - 3000;
  } else if (type >= 2000 && type < 3000) {
    hasM = true;
    base = type - 2000;
  } else if (type >= 1000 && type < 2000) {
    hasZ = true;
    base = type - 1000;
  }

  return { base, hasZ, hasM, hasSrid };
}

function readGeometry(view, offset) {
  if (offset + 5 > view.byteLength) throw new Error("truncated WKB");
  const little = view.getUint8(offset) === 1;
  let cursor = offset + 1;
  const type = view.getUint32(cursor, little);
  cursor += 4;
  const { base, hasZ, hasM, hasSrid } = classifyType(type);
  if (hasSrid) cursor += 4;
  const stride = 2 + (hasZ ? 1 : 0) + (hasM ? 1 : 0);

  function readCoord() {
    if (cursor + stride * 8 > view.byteLength) throw new Error("truncated WKB coordinate");
    const x = view.getFloat64(cursor, little);
    const y = view.getFloat64(cursor + 8, little);
    cursor += stride * 8;
    return [x, y];
  }

  function readCoordList() {
    const count = view.getUint32(cursor, little);
    cursor += 4;
    const coords = new Array(count);
    for (let i = 0; i < count; i += 1) coords[i] = readCoord();
    return coords;
  }

  if (base === 1) {
    return { geometry: { type: "Point", coordinates: readCoord() }, offset: cursor };
  }
  if (base === 2) {
    return { geometry: { type: "LineString", coordinates: readCoordList() }, offset: cursor };
  }
  if (base === 3) {
    const rings = view.getUint32(cursor, little);
    cursor += 4;
    const coordinates = new Array(rings);
    for (let i = 0; i < rings; i += 1) coordinates[i] = readCoordList();
    return { geometry: { type: "Polygon", coordinates }, offset: cursor };
  }
  if (base === 4 || base === 5 || base === 6) {
    const count = view.getUint32(cursor, little);
    cursor += 4;
    const typeName = base === 4 ? "MultiPoint" : base === 5 ? "MultiLineString" : "MultiPolygon";
    const coordinates = new Array(count);
    for (let i = 0; i < count; i += 1) {
      const part = readGeometry(view, cursor);
      cursor = part.offset;
      coordinates[i] = part.geometry.coordinates;
    }
    return { geometry: { type: typeName, coordinates }, offset: cursor };
  }
  if (base === 7) {
    const count = view.getUint32(cursor, little);
    cursor += 4;
    const geometries = new Array(count);
    for (let i = 0; i < count; i += 1) {
      const part = readGeometry(view, cursor);
      cursor = part.offset;
      geometries[i] = part.geometry;
    }
    return { geometry: { type: "GeometryCollection", geometries }, offset: cursor };
  }
  throw new Error(`unsupported WKB type ${type}`);
}

/** @param {string} hex WKB hex, 返回 GeoJSON geometry */
export function parseWkb(hex) {
  return readGeometry(hexToView(hex), 0).geometry;
}
