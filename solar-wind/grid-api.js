/**
 * 全球输电查询的纯函数.
 *
 * 线的保底契约来自接入说明: GET /v1/segments, 用视口而不是一次拉全国.
 * 点的路径不猜测. 能读到 OpenAPI 时, 只选用带空间参数的点类 GET.
 * 这个文件不发请求, 也不读取密钥.
 */

export const GRID_ORIGIN = "https://power-grid-api.prod.starintell-insight.com";
export const OPENAPI_CANDIDATES = ["/openapi.json", "/api/openapi.json"];
export const MAX_GRID_LIMIT = 10000;
export const MAX_VIEW_DEGREES = 8;

const LINE_WORDS = ["segment", "segments", "line", "lines", "cable", "cables", "edge", "edges"];
const POINT_WORDS = ["point", "points", "tower", "towers", "pole", "poles", "substation", "substations", "node", "nodes", "pylon", "pylons"];

export const LINE_FALLBACK = {
  kind: "line",
  path: "/v1/segments",
  params: [
    "country",
    "power_value",
    "format",
    "limit",
    "start_min_lon",
    "start_min_lat",
    "start_max_lon",
    "start_max_lat",
    "min_v",
  ],
  limitMax: MAX_GRID_LIMIT,
  source: "spec",
};

const ID_KEYS = ["id", "segment_id", "line_id", "point_id", "tower_id", "node_id", "substation_id", "osm_id", "fid"];
const SHOW_KEYS = [
  "id",
  "segment_id",
  "line_id",
  "point_id",
  "tower_id",
  "node_id",
  "substation_id",
  "osm_id",
  "fid",
  "name",
  "country",
  "voltage",
  "voltage_v",
  "voltage_min_v",
  "power_value",
  "operator",
  "status",
  "type",
];

export function viewTooWide(bbox, maxDegrees = MAX_VIEW_DEGREES) {
  if (!bbox) return true;
  const parts = String(bbox).split(",").map(Number);
  if (parts.length !== 4 || parts.some((value) => !Number.isFinite(value))) return true;
  const [west, south, east, north] = parts;
  if (east <= west || north <= south) return true;
  return east - west > maxDegrees || north - south > maxDegrees;
}

function hasWord(text, words) {
  return words.some((word) => new RegExp(`(^|[^a-z])${word}([^a-z]|$)`).test(text));
}

function resolveRef(doc, ref) {
  if (!ref || !ref.startsWith("#/")) return null;
  let cursor = doc;
  for (const part of ref.slice(2).split("/")) {
    if (!cursor || typeof cursor !== "object") return null;
    cursor = cursor[part];
  }
  return cursor || null;
}

function parameterNames(op, doc) {
  const names = [];
  for (const param of op.parameters || []) {
    const resolved = param && param.$ref ? resolveRef(doc, param.$ref) : param;
    if (resolved && resolved.name && (resolved.in === "query" || resolved.in == null)) names.push(resolved.name);
  }
  return names;
}

function kindFor(path, op) {
  const pathText = path.toLowerCase();
  const text = [path, op.operationId, op.summary, ...(op.tags || [])].filter(Boolean).join(" ").toLowerCase();
  const pathPoint = hasWord(pathText, POINT_WORDS);
  const pathLine = hasWord(pathText, LINE_WORDS);
  if (pathPoint && !pathLine) return "point";
  if (pathLine && !pathPoint) return "line";
  const textPoint = hasWord(text, POINT_WORDS);
  const textLine = hasWord(text, LINE_WORDS);
  if (textPoint && !textLine) return "point";
  if (textLine && !textPoint) return "line";
  return null;
}

function isSpatial(params) {
  return params.some((name) => /bbox|min_lon|max_lon|start_min_lon|min_lat|max_lat/i.test(name));
}

export function operationsFromOpenApi(doc) {
  const paths = (doc && doc.paths) || {};
  const ops = [];
  const details = [];
  for (const [path, item] of Object.entries(paths)) {
    if (!item || !item.get) continue;
    if (path.includes("{")) {
      details.push(path);
      continue;
    }
    const params = parameterNames(item.get, doc);
    const kind = kindFor(path, item.get);
    if (!kind || !isSpatial(params)) continue;
    ops.push({
      kind,
      path,
      params,
      limitMax: MAX_GRID_LIMIT,
      source: "openapi",
    });
  }
  return { ops, details };
}

export function chooseOperations(discovered) {
  const ops = (discovered && discovered.ops) || [];
  return {
    line: ops.find((op) => op.kind === "line") || LINE_FALLBACK,
    point: ops.find((op) => op.kind === "point") || null,
    fromOpenApi: Boolean(discovered && ops.length),
  };
}

export function buildGridUrl(base, operation, {
  bbox,
  country,
  limit = 2000,
  minV = 0,
  powerValue,
} = {}) {
  const [west, south, east, north] = String(bbox).split(",").map(Number);
  const names = new Set(operation.params || []);
  const params = new URLSearchParams();
  const put = (name, value) => {
    if (!names.has(name) || value == null || value === "") return;
    params.set(name, String(value));
  };

  put("bbox", bbox);
  put("start_min_lon", west);
  put("start_min_lat", south);
  put("start_max_lon", east);
  put("start_max_lat", north);
  put("min_lon", west);
  put("min_lat", south);
  put("max_lon", east);
  put("max_lat", north);
  if (country) put("country", String(country).trim().toUpperCase());

  const cap = Math.min(Math.max(1, Number(limit) || 2000), operation.limitMax || MAX_GRID_LIMIT);
  put("limit", cap);

  const volts = Number(minV) || 0;
  if (volts > 0) {
    if (names.has("min_v")) params.set("min_v", String(volts));
    else if (names.has("min_voltage")) params.set("min_voltage", String(volts));
    else if (names.has("voltage_min")) params.set("voltage_min", String(volts));
    else if (names.has("min_voltage_kv")) params.set("min_voltage_kv", String(Math.round(volts / 1000)));
    else if (names.has("min_kv")) params.set("min_kv", String(Math.round(volts / 1000)));
  }
  if (powerValue) put("power_value", powerValue);
  if (names.has("format")) put("format", "geojson");

  const root = String(base || "").replace(/\/$/, "");
  const query = params.toString();
  return query ? `${root}${operation.path}?${query}` : `${root}${operation.path}`;
}

export function voltageVolts(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return 0;
  if (number <= 2000) return number * 1000;
  return number;
}

export function gridColorCss(voltage) {
  const volts = voltageVolts(voltage);
  if (volts >= 500000) return "#e74c3c";
  if (volts >= 330000) return "#e67e22";
  if (volts >= 220000) return "#f39c12";
  if (volts >= 110000) return "#f1c40f";
  return "#5dade2";
}

export function gridFeatures(data) {
  if (!data) return [];
  if (data.type === "FeatureCollection" && Array.isArray(data.features)) {
    return data.features.map((feature) => ({
      geometry: feature.geometry || null,
      properties: feature.properties || {},
    }));
  }
  const items = Array.isArray(data) ? data : (data.items || data.data || []);
  return items.map((item) => {
    if (item && item.type === "Feature") {
      return { geometry: item.geometry || null, properties: item.properties || {} };
    }
    return {
      geometry: item && item.geometry || null,
      properties: item || {},
      geom: item && item.geom,
      lon: item && (item.lon ?? item.lng ?? item.longitude),
      lat: item && (item.lat ?? item.latitude),
    };
  });
}

export function stableId(properties) {
  const props = properties || {};
  for (const key of ID_KEYS) {
    if (props[key] != null && props[key] !== "") return { field: key, id: String(props[key]) };
  }
  return { field: null, id: null };
}

export function gridExt(kind, properties, path) {
  const props = properties || {};
  const stable = stableId(props);
  const voltage = props.voltage ?? props.voltage_v ?? props.voltage_min_v ?? null;
  return {
    type: kind === "point" ? "grid_point" : "grid_line",
    id: stable.id,
    id_field: stable.field,
    path,
    voltage: voltage == null || voltage === "" ? null : voltage,
    power_value: props.power_value || null,
    country: props.country || null,
    name: props.name || null,
  };
}

export function slimGridRecord(record) {
  if (!record || typeof record !== "object") return null;
  const source = record.type === "Feature" ? (record.properties || {}) : record;
  const slim = {};
  for (const key of SHOW_KEYS) {
    if (source[key] != null && source[key] !== "") slim[key] = source[key];
  }
  return slim;
}

export function detailPathFor(ext, details) {
  if (!ext || !ext.id || !ext.path || !Array.isArray(details)) return null;
  const match = details.find((path) => path.startsWith(`${ext.path}/{`) && path.indexOf("{") === ext.path.length + 1);
  if (!match) return null;
  return match.replace(/\{[^}]+\}/, encodeURIComponent(ext.id));
}
