/**
 * 不启动浏览器, 检查查询参数, __ext 和点击路由.
 * 运行: node solar-wind/self-check.mjs
 */

import { createSolarWindLayers } from "./solar-wind-layers.js";
import { parseWkb } from "./wkb.js";
import {
  buildGridUrl,
  chooseOperations,
  gridExt,
  operationsFromOpenApi,
  slimGridRecord,
  viewTooWide,
  LINE_FALLBACK,
} from "./grid-api.js";

const failures = [];

function assert(condition, message) {
  if (!condition) failures.push(message);
}

function hexFrom(writer) {
  const bytes = new Uint8Array(writer.buffer);
  return [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
}

function pointWkb(lon, lat, { srid = 0, z = null } = {}) {
  const isoZ = z != null && !srid;
  const size = 5 + (srid ? 4 : 0) + (z != null ? 24 : 16);
  const view = new DataView(new ArrayBuffer(size));
  view.setUint8(0, 1);
  if (isoZ) view.setUint32(1, 1001, true);
  else view.setUint32(1, srid ? 1 | 0x20000000 : 1, true);
  let cursor = 5;
  if (srid) {
    view.setUint32(cursor, srid, true);
    cursor += 4;
  }
  view.setFloat64(cursor, lon, true);
  view.setFloat64(cursor + 8, lat, true);
  if (z != null) view.setFloat64(cursor + 16, z, true);
  return hexFrom(view);
}

function polygonWkb(ring) {
  const size = 5 + 4 + 4 + ring.length * 16;
  const view = new DataView(new ArrayBuffer(size));
  view.setUint8(0, 1);
  view.setUint32(1, 3, true);
  view.setUint32(5, 1, true);
  view.setUint32(9, ring.length, true);
  let cursor = 13;
  for (const [lon, lat] of ring) {
    view.setFloat64(cursor, lon, true);
    view.setFloat64(cursor + 8, lat, true);
    cursor += 16;
  }
  return hexFrom(view);
}

const geometry = parseWkb(pointWkb(116.4, 39.9));
assert(geometry.type === "Point" && geometry.coordinates[0] === 116.4 && geometry.coordinates[1] === 39.9, "wkb point");
const sridPoint = parseWkb(pointWkb(116.4, 39.9, { srid: 4326 }));
assert(sridPoint.coordinates[0] === 116.4 && sridPoint.coordinates[1] === 39.9, "ewkb srid point");
const zPoint = parseWkb(pointWkb(10, 20, { z: 5 }));
assert(zPoint.coordinates[0] === 10 && zPoint.coordinates[1] === 20 && zPoint.coordinates.length === 2, "iso pointz");
const ring = [[116.1, 39.8], [116.5, 39.8], [116.5, 40.1], [116.1, 39.8]];
const parsedRing = parseWkb(polygonWkb(ring));
assert(parsedRing.type === "Polygon" && parsedRing.coordinates[0].length === 4, "wkb polygon");
assert(parsedRing.coordinates[0][1][0] === 116.5, "wkb polygon x");

class PropertyBag {
  constructor(values) {
    this._values = {};
    for (const [key, value] of Object.entries(values || {})) {
      this._values[key] = value;
      this[key] = { getValue: () => value };
    }
  }

  getValue() {
    return { ...this._values };
  }
}

class Color {
  constructor(css, alpha = 1) {
    this.css = css;
    this.alpha = alpha;
  }

  withAlpha(alpha) {
    return new Color(this.css, alpha);
  }

  static fromCssColorString(css) {
    return new Color(css);
  }
}
Color.WHITE = new Color("#ffffff");

class PointPrimitiveCollection {
  constructor() {
    this.show = true;
    this.added = [];
  }

  add(point) {
    this.added.push(point);
    return point;
  }
}

class PolylineCollection {
  constructor() {
    this.show = true;
    this.added = [];
  }

  add(line) {
    this.added.push(line);
    return line;
  }
}

class ScreenSpaceEventHandler {
  constructor() {
    this.fn = null;
  }

  setInputAction(fn) {
    this.fn = fn;
    globalThis.__solarClick = fn;
  }

  destroy() {
    this.fn = null;
  }
}

class Cesium3DTileFeature {}
class Cesium3DTileStyle {
  constructor(style) {
    this.style = style;
  }
}

const calls = [];
const pickResponses = [];
const dataSources = [];
const primitives = [];

globalThis.Cesium = {
  Color,
  PropertyBag,
  PointPrimitiveCollection,
  PolylineCollection,
  Material: { fromType: (type, opts) => ({ type, ...(opts || {}) }) },
  ScreenSpaceEventHandler,
  ScreenSpaceEventType: { LEFT_CLICK: 0 },
  HeightReference: { NONE: 0 },
  JulianDate: { now: () => 0 },
  Math: { toDegrees: (radians) => (radians * 180) / Math.PI },
  Cartesian3: { fromDegrees: (lon, lat) => ({ lon, lat }) },
  Cesium3DTileFeature,
  Cesium3DTilePointFeature: class Cesium3DTilePointFeature {},
  Cesium3DTileStyle,
  Cesium3DTileset: { fromUrl: async (url) => ({ url, style: null }) },
  GeoJsonDataSource: {
    async load(featureCollection) {
      const values = (featureCollection.features || []).map((feature) => {
        const entity = {
          properties: new PropertyBag(feature.properties || {}),
          polygon: undefined,
          rectangle: undefined,
        };
        const type = feature.geometry && feature.geometry.type;
        if (type === "Polygon" || type === "MultiPolygon") entity.polygon = {};
        return entity;
      });
      return { entities: { values }, show: true };
    },
  },
};

globalThis.fetch = async (url, options = {}) => {
  calls.push({ url: String(url), headers: options.headers || {} });
  const target = String(url);
  const body = responseFor(target);
  return {
    ok: true,
    status: 200,
    json: async () => body,
    text: async () => JSON.stringify(body),
  };
};

const solarPoints = [
  { fid: "fid-solar-1", geom: pointWkb(116.41, 39.91) },
  { fid: "fid-solar-2", lon: 1, lat: 2, geom: pointWkb(9, 9) },
];
const windPoints = [
  { fid: "fid-wind-1", wind_point_id: "wp-1", capacity_mw: 3.5, status: "operating", lon: 116.8, lat: 39.9 },
];

function responseFor(url) {
  if (url.includes("/query/face_export")) {
    return {
      items: [
        {
          face_id: 123,
          source_combo: "ground",
          adm_city: "北京市",
          capacity_mw: 999,
          geometry: { type: "Polygon", coordinates: [[[116.2, 39.8], [116.4, 39.8], [116.4, 40], [116.2, 39.8]]] },
        },
        {
          face_id: "roof-1",
          source_combo: "屋顶",
          geometry: { type: "Polygon", coordinates: [[[116.5, 39.8], [116.6, 39.8], [116.6, 39.9], [116.5, 39.8]]] },
        },
        {
          face_id: "wkb-face",
          source_combo: "ground",
          geom: polygonWkb(ring),
        },
      ],
      total: 10,
      returned: 3,
      decimated: true,
    };
  }
  if (url.includes("/query/wind_farm_v4")) {
    return {
      items: [
        { farm_id: "F9", n_units: 120, name: "不该进场景", geometry: { type: "Polygon", coordinates: [ring] } },
        { farm_id: "F2", n_units: 40, geometry: { type: "Polygon", coordinates: [ring] } },
        { farm_id: "F3", n_units: 1, geometry: { type: "Polygon", coordinates: [ring] } },
      ],
      total: 3,
      returned: 3,
      decimated: true,
    };
  }
  if (url.includes("/query/grw_export")) {
    return {
      items: [{ grw_fid: "g1", geometry: { type: "Polygon", coordinates: [ring] } }],
      total: 1,
      returned: 1,
      decimated: true,
    };
  }
  if (url.includes("/query/solar_point_master")) {
    return { items: solarPoints, total: 80, returned: 2, decimated: true };
  }
  if (url.includes("/query/wind_point_master")) {
    if (url.includes("fid%3Aeq%3A") || url.includes("fid:eq:")) {
      return {
        items: [{
          fid: "fid-wind-1",
          wind_point_id: "wp-1",
          capacity_mw: 3.5,
          status: "operating",
          adm_city: "北京市",
          geom: "should-not-be-required",
        }],
      };
    }
    return { items: windPoints, total: 40, returned: 1, decimated: true };
  }
  if (url.includes("/points/by-fid/")) {
    return { fid: "fid-solar-1", site_id: "solar:site:123", name: "不要用这个名字去查" };
  }
  if (url.includes("/geometries/")) {
    if (url.includes("grw")) return { site_id: "solar:site:grw-g1" };
    return { site_id: "solar:site:123" };
  }
  if (url.includes("/sites/")) {
    return {
      site_id: "solar:site:123",
      name: "示例光伏站",
      adm_city: "北京市",
      geometries: { items: [{ src_face_id: "123" }] },
      phases: { items: [] },
    };
  }
  throw new Error(`unexpected url ${url}`);
}

const degree = Math.PI / 180;
const viewer = {
  dataSources: {
    add(source) { dataSources.push(source); },
    remove(source) {
      const index = dataSources.indexOf(source);
      if (index >= 0) dataSources.splice(index, 1);
    },
  },
  scene: {
    canvas: {},
    globe: { ellipsoid: {} },
    primitives: {
      add(primitive) { primitives.push(primitive); },
      remove(primitive) {
        const index = primitives.indexOf(primitive);
        if (index >= 0) primitives.splice(index, 1);
      },
    },
    drillPick() {
      return pickResponses.shift() || [];
    },
  },
  camera: {
    computeViewRectangle() {
      return { west: 116 * degree, south: 39 * degree, east: 117 * degree, north: 40 * degree };
    },
    moveEnd: {
      addEventListener() {},
      removeEventListener() {},
    },
  },
};

const sites = [];
const windHits = [];
const layers = createSolarWindLayers({
  viewer,
  apiBase: "https://solar.dev.starintell-insight.com/api",
  getApiKey: () => "test-key",
  parseWkb,
  onSite: (site, ref) => sites.push({ site, ref }),
  onWindPoint: (point, ref) => windHits.push({ point, ref }),
});

const bbox = layers.viewportBbox();
assert(bbox === "115.95000,38.95000,117.05000,40.05000", `bbox ${bbox}`);

const solarFaces = await layers.loadFaces({
  domain: "solar",
  filter: "adm_city:eq:北京市",
  bbox,
  limit: 3000,
  decimate: true,
});
const solarUrl = new URL(calls[0].url);
assert(solarUrl.pathname.endsWith("/v1/query/face_export"), "solar collection");
assert(solarUrl.searchParams.get("filter") === "adm_city:eq:北京市", "filter kept");
assert(solarUrl.searchParams.get("bbox") === bbox, "bbox kept");
assert(solarUrl.searchParams.get("decimate") === "true", "decimate");
assert(solarUrl.searchParams.get("with_geometry") === "true", "with_geometry");
assert(solarUrl.searchParams.get("limit") === "3000", "limit");
assert(!solarUrl.searchParams.has("x-api-key"), "key not in query");
assert(calls[0].headers["x-api-key"] === "test-key", "x-api-key header");
assert(solarFaces.entities.values.length === 3, "three solar faces, including WKB geom");
const ground = solarFaces.entities.values[0];
const stored = ground.properties.getValue();
assert(Object.keys(stored).join(",") === "__ext", `face properties ${Object.keys(stored)}`);
assert(stored.__ext.type === "face" && stored.__ext.face_id === "123", "solar __ext");
assert(stored.__ext.grw_fid == null && stored.__ext.farm_id == null, "solar __ext ids");
assert(!JSON.stringify(stored).includes("999"), "capacity not stored on face");
assert(!JSON.stringify(stored).includes("北京市"), "adm not stored on face");
assert(ground.polygon.material.css === "#4e9f3d", "ground color");
assert(solarFaces.entities.values[1].polygon.material.css === "#f6c85f", "roof color");
assert(solarFaces.__query.total === 10 && solarFaces.__query.decimated === true, "face meta");

const windFaces = await layers.loadFaces({ domain: "wind", bbox, filter: "adm_city:eq:北京市" });
assert(calls[1].url.includes("/query/wind_farm_v4"), "wind collection");
assert(dataSources.length === 2, "solar layer kept while loading wind");
assert(layers.state.faceSources.solar === solarFaces, "solar source identity");
assert(windFaces.entities.values[0].properties.getValue().__ext.type === "wind_face", "wind __ext");
assert(windFaces.entities.values[0].properties.getValue().__ext.farm_id === "F9", "farm id");
assert(windFaces.entities.values[0].polygon.material.css === "#1f78b4", "large wind color");
assert(windFaces.entities.values[1].polygon.material.css === "#6baed6", "mid wind color");
assert(windFaces.entities.values[2].polygon.material.css === "#9ecae1", "small wind color");
assert(!JSON.stringify(windFaces.entities.values[0].properties.getValue()).includes("不该进场景"), "name not stored");

const grw = await layers.loadFaces({ domain: "grw", bbox });
assert(calls.at(-1).url.includes("/query/grw_export"), "grw collection");
assert(grw.entities.values[0].properties.getValue().__ext.type === "grw", "grw __ext");
assert(grw.entities.values[0].properties.getValue().__ext.grw_fid === "g1", "grw fid");

const solarPointLayer = await layers.loadPoints({ domain: "solar", bbox, limit: 30000 });
const pointUrl = new URL(calls.find((call) => call.url.includes("solar_point_master")).url);
assert(pointUrl.searchParams.get("decimate") === "true", "point decimate");
assert(pointUrl.searchParams.get("select") === "fid,site_id,point_id,wind_point_id,capacity_mw,status,adm_city,geom", "point select");
assert(pointUrl.searchParams.get("with_geometry") == null, "points do not request full geometry");
assert(solarPointLayer.added.length === 2, "two solar points");
assert(solarPointLayer.added[0].position.lon === 116.41 && solarPointLayer.added[0].position.lat === 39.91, "wkb point position");
assert(solarPointLayer.added[1].position.lon === 1 && solarPointLayer.added[1].position.lat === 2, "lon/lat wins over geom");
const pointExt = solarPointLayer.added[0].id.__ext;
assert(pointExt.type === "point" && pointExt.domain === "solar" && pointExt.fid === "fid-solar-1", "point __ext");
assert(!JSON.stringify(solarPointLayer.added[0].id).includes("geom"), "geom not attached to point id");

const windPointLayer = await layers.loadPoints({ domain: "wind", bbox });
assert(windPointLayer.added[0].id.__ext.domain === "wind", "wind point domain");
assert(windPointLayer.added[0].id.__ext.wind_point_id === "wp-1", "wind_point_id");
assert(layers.state.pointCollections.solar === solarPointLayer, "solar points kept");

layers.installClick();

async function click(list) {
  calls.length = 0;
  sites.length = 0;
  windHits.length = 0;
  layers.state.siteCache.clear();
  pickResponses.push(list);
  await globalThis.__solarClick({ position: { x: 8, y: 8 } });
}

await click([
  { id: solarFaces.entities.values[0] },
  { id: solarPointLayer.added[0].id },
]);
assert(calls.some((call) => call.url.includes("/points/by-fid/fid-solar-1")), "point priority uses by-fid");
assert(!calls.some((call) => call.url.includes("/geometries/")), "point priority does not query geometries");
assert(!calls.some((call) => call.url.includes("/points/by-fid/123")), "face_id is not a point query");
assert(!calls.some((call) => call.url.includes("/points/by-fid/0")), "array index is not a point query");
assert(sites.length === 1 && sites[0].site.site_id === "solar:site:123", "site panel from by-fid");
assert(sites[0].ref.fid === "fid-solar-1" && sites[0].ref.type === "point", "site ref is __ext");

await click([{ id: solarFaces.entities.values[0] }]);
assert(calls.some((call) => call.url.includes("/geometries/solar%3Ageom%3A123")), `face route ${calls.map((call) => call.url)}`);
assert(calls.some((call) => call.url.includes("/sites/solar%3Asite%3A123")), "face opens site");
assert(!calls.some((call) => call.url.includes("/points/")), "face click does not call point api");

await click([{ id: grw.entities.values[0] }]);
assert(calls.some((call) => call.url.includes("/geometries/solar%3Agrw%3Ag1")), "grw route");
assert(!calls.some((call) => call.url.includes("/points/")), "grw does not call point api");

await click([{ id: windFaces.entities.values[0] }]);
assert(calls.some((call) => call.url.includes("/sites/wind%3Asite%3AC-F9")), `wind face route ${calls.map((call) => call.url)}`);
assert(!calls.some((call) => call.url.includes("/points/")), "wind face does not call point api");
assert(!calls.some((call) => call.url.includes("/geometries/")), "wind face does not use solar geom");

await click([{ id: windPointLayer.added[0].id }]);
assert(calls.some((call) => call.url.includes("/query/wind_point_master") && call.url.includes("fid%3Aeq%3Afid-wind-1")), "wind point route");
assert(!calls.some((call) => call.url.includes("/points/by-fid/")), "wind point does not use by-fid");
assert(!calls.some((call) => call.url.includes("/sites/")), "wind point does not open site");
assert(windHits.length === 1 && windHits[0].point.wind_point_id === "wp-1", "wind panel");
assert(windHits[0].ref.domain === "wind" && windHits[0].ref.fid === "fid-wind-1", "wind ref");

layers.setIgnorePoints(true);
await click([
  { id: solarPointLayer.added[0].id },
  { id: solarFaces.entities.values[1] },
]);
assert(calls.some((call) => call.url.includes("/geometries/solar%3Ageom%3Aroof-1")), "ignore points reaches the face");
assert(!calls.some((call) => call.url.includes("/points/by-fid/")), "ignore points skips point route");
assert(solarPointLayer.show === true, "points are shown again after the pick");

const bare = layers.queryUrl("face_export", { filter: "status:eq:operating", decimate: false, withGeometry: false, limit: 10 });
const bareUrl = new URL(bare);
assert(bareUrl.searchParams.get("decimate") == null, "decimate can be off");
assert(bareUrl.searchParams.get("with_geometry") == null, "geometry flag can be off");

let gridNeedsView = false;
try {
  await layers.loadGrid();
} catch (error) {
  gridNeedsView = /视口/.test(error.message);
}
assert(gridNeedsView, "grid requires a viewport");
let gridTooWide = false;
try {
  await layers.loadGrid({ bbox: "0,0,40,40" });
} catch (error) {
  gridTooWide = /8 度/.test(error.message);
}
assert(gridTooWide, "grid refuses a country-sized viewport");

const openapi = {
  paths: {
    "/v1/segments": {
      get: {
        operationId: "listSegments",
        summary: "line segments",
        parameters: [
          { name: "country", in: "query" },
          { name: "power_value", in: "query" },
          { name: "format", in: "query" },
          { name: "limit", in: "query" },
          { name: "start_min_lon", in: "query" },
          { name: "start_min_lat", in: "query" },
          { name: "start_max_lon", in: "query" },
          { name: "start_max_lat", in: "query" },
          { name: "min_v", in: "query" },
        ],
      },
    },
    "/v1/segments/{segment_id}": { get: { operationId: "getSegment" } },
    "/v1/substations": {
      get: {
        operationId: "listSubstations",
        summary: "substation points",
        parameters: [
          { name: "country", in: "query" },
          { name: "limit", in: "query" },
          { name: "min_lon", in: "query" },
          { name: "min_lat", in: "query" },
          { name: "max_lon", in: "query" },
          { name: "max_lat", in: "query" },
          { name: "min_voltage_kv", in: "query" },
        ],
      },
    },
    "/v1/substations/{id}": { get: { operationId: "getSubstation" } },
    "/v1/health": { get: { summary: "health" } },
  },
};
const discovered = operationsFromOpenApi(openapi);
const chosen = chooseOperations(discovered);
assert(chosen.line.path === "/v1/segments", "openapi line path");
assert(chosen.point.path === "/v1/substations", "openapi point path");
assert(!discovered.ops.some((op) => op.path === "/v1/health"), "non spatial route ignored");
const lineUrl = new URL(buildGridUrl("https://power-grid-api.prod.starintell-insight.com", chosen.line, {
  bbox: "116.00000,39.00000,117.00000,40.00000",
  country: "cn",
  limit: 50000,
  minV: 220000,
  powerValue: "line",
}));
assert(lineUrl.pathname === "/v1/segments", "segment path");
assert(lineUrl.searchParams.get("limit") === "10000", "grid limit cap");
assert(lineUrl.searchParams.get("country") === "CN", "country code");
assert(lineUrl.searchParams.get("start_min_lon") === "116", "segment bbox");
assert(lineUrl.searchParams.get("format") === "geojson", "geojson format");
assert(lineUrl.searchParams.get("min_v") === "220000", "min voltage volts");
assert(lineUrl.searchParams.get("decimate") == null, "grid has no decimate");
assert(!lineUrl.searchParams.has("x-api-key"), "grid key stays out of the query");
const gridPointUrl = new URL(buildGridUrl("https://power-grid-api.prod.starintell-insight.com", chosen.point, {
  bbox: "116.00000,39.00000,117.00000,40.00000",
  limit: 1000,
  minV: 220000,
}));
assert(gridPointUrl.pathname === "/v1/substations", "point path from openapi");
assert(gridPointUrl.searchParams.get("min_lon") === "116", "point bbox");
assert(gridPointUrl.searchParams.get("min_voltage_kv") === "220", "point voltage in kv");
assert(viewTooWide("100,20,130,50"), "wide bbox");
assert(!viewTooWide("116,39,117,40"), "city bbox");
const fallbackUrl = buildGridUrl("https://power-grid-api.prod.starintell-insight.com", LINE_FALLBACK, {
  bbox: "116,39,117,40",
  limit: 100,
  powerValue: "line",
});
assert(fallbackUrl.includes("/v1/segments?") && fallbackUrl.includes("power_value=line"), "fallback segments");
const ext = gridExt("line", {
  segment_id: "seg-9",
  voltage: 500,
  power_value: "line",
  country: "CN",
  name: "示例线",
  geometry: { type: "LineString", coordinates: [[0, 0], [1, 1]] },
  extra_secret: "nope",
}, "/v1/segments");
assert(ext.type === "grid_line" && ext.id === "seg-9" && ext.id_field === "segment_id", "grid stable id");
assert(!JSON.stringify(ext).includes("extra_secret"), "grid ext drops unknown fields");
assert(!JSON.stringify(ext).includes("LineString"), "grid ext drops geometry");
const slim = slimGridRecord({
  id: "sub-1",
  name: "变电站",
  geometry: { type: "Point", coordinates: [116.4, 39.9] },
  voltage_v: 220000,
});
assert(slim.id === "sub-1" && slim.voltage_v === 220000 && !slim.geometry, "slim record");

layers.destroy();
assert(dataSources.length === 0 && primitives.length === 0, "destroy removes layers");

const quiet = [];
globalThis.fetch = async (url, options = {}) => {
  quiet.push(options.headers || {});
  return { ok: true, status: 200, json: async () => ({ items: [] }), text: async () => "{}" };
};
const noKey = createSolarWindLayers({
  viewer,
  apiBase: "https://solar.dev.starintell-insight.com/api",
  getApiKey: () => "",
  parseWkb,
});
await noKey.loadPoints({ domain: "solar", bbox: "0,0,1,1", limit: 1 });
assert(!("x-api-key" in quiet[0]), "empty getApiKey does not send a header");
noKey.destroy();

const gridCalls = [];
const gridHits = [];
function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => (typeof body === "string" ? body : JSON.stringify(body)),
  };
}
globalThis.fetch = async (url, options = {}) => {
  gridCalls.push({ url: String(url), headers: options.headers || {} });
  const target = String(url);
  if (target.includes("/openapi.json")) return jsonResponse(openapi);
  if (target.includes("/v1/segments/seg-9")) {
    return jsonResponse({
      segment_id: "seg-9",
      name: "示例线",
      voltage: 500000,
      country: "CN",
      geometry: { type: "LineString", coordinates: [[1, 1], [2, 2]] },
    });
  }
  if (target.includes("/v1/segments?")) {
    return jsonResponse({
      type: "FeatureCollection",
      features: [{
        type: "Feature",
        geometry: { type: "LineString", coordinates: [[116.4, 39.9], [116.5, 39.95]] },
        properties: {
          segment_id: "seg-9",
          voltage: 500000,
          power_value: "line",
          country: "CN",
          name: "示例线",
          note: "drop-me",
        },
      }],
    });
  }
  if (target.includes("/v1/substations?")) {
    return jsonResponse({
      items: [{
        id: "sub-1",
        lon: 116.45,
        lat: 39.92,
        voltage_v: 220000,
        name: "变电站",
        country: "CN",
        raw_geometry: "should-not-stick",
      }],
    });
  }
  throw new Error(`unexpected ${target}`);
};
const gridLayers = createSolarWindLayers({
  viewer,
  apiBase: "https://solar.dev.starintell-insight.com/api",
  gridBase: "https://power-grid-api.prod.starintell-insight.com",
  getApiKey: () => "solar-key-should-not-leak",
  getGridApiKey: () => "",
  parseWkb,
  onGrid: (record, ref) => gridHits.push({ record, ref }),
});
gridLayers.installClick();
const loaded = await gridLayers.loadGrid({
  bbox: "116.00000,39.00000,117.00000,40.00000",
  country: "CN",
  limit: 1000,
  minV: 220000,
  powerValue: "line",
  refreshSpec: true,
});
assert(loaded.lines && loaded.lines.added.length === 1, "draws one transmission line");
assert(loaded.points && loaded.points.added.length === 1, "draws one transmission point");
assert(loaded.lines.added[0].id.__ext.type === "grid_line" && loaded.lines.added[0].id.__ext.id === "seg-9", "line __ext");
assert(!JSON.stringify(loaded.lines.added[0].id).includes("drop-me"), "line primitive stays slim");
assert(loaded.points.added[0].id.__ext.type === "grid_point" && loaded.points.added[0].id.__ext.id === "sub-1", "point __ext");
assert(loaded.points.added[0].position.lon === 116.45, "point coordinate");
assert(gridCalls.every((call) => !("x-api-key" in call.headers)), "solar key is not forwarded to the grid host");
assert(!gridCalls.some((call) => call.url.includes("decimate")), "grid query has no decimate");
assert(!gridCalls.some((call) => call.url.includes("/points/by-fid")), "grid load does not use the solar point route");

gridCalls.length = 0;
pickResponses.push([{ id: loaded.lines.added[0].id }]);
await globalThis.__solarClick({ position: { x: 4, y: 4 } });
assert(gridHits.length === 1 && gridHits[0].record.name === "示例线", "grid click shows the line");
assert(!gridHits[0].record.geometry, "grid click drops geometry");
assert(gridCalls.some((call) => call.url.includes("/v1/segments/seg-9")), "grid click uses the stable id");
assert(!gridCalls.some((call) => call.url.includes("/points/by-fid")), "grid click does not call by-fid");

const fallbackCalls = [];
globalThis.fetch = async (url) => {
  fallbackCalls.push(String(url));
  if (String(url).includes("openapi")) return jsonResponse("missing", 404);
  if (String(url).includes("/v1/segments")) return jsonResponse({ type: "FeatureCollection", features: [] });
  throw new Error(`unexpected fallback ${url}`);
};
const fallbackLayers = createSolarWindLayers({
  viewer,
  gridBase: "https://power-grid-api.prod.starintell-insight.com",
  getApiKey: () => "solar-key-should-not-leak",
  getGridApiKey: () => "",
  parseWkb,
});
const fallback = await fallbackLayers.loadGrid({
  bbox: "116,39,117,40",
  limit: 100,
  powerValue: "line",
  refreshSpec: true,
});
assert(fallback.lines, "fallback still draws the line layer");
assert(/OpenAPI/.test(fallback.warning), "missing point path is explained");
assert(fallbackCalls.some((url) => url.includes("/v1/segments?")), "fallback calls segments");
assert(!fallbackCalls.some((url) => url.includes("/v1/points") || url.includes("/v1/substations")), "fallback does not invent a point url");
fallbackLayers.destroy();
gridLayers.destroy();

if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log("solar-wind self-check ok");
