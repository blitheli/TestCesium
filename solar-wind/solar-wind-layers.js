/**
 * 光伏 / 风电图层.
 *
 * 由说明文档中的参考实现改写, 以适配本仓库的静态 Cesium 页面:
 * - 只把 __ext 挂到实体 / 点上, 不把整行字段塞进场景;
 * - 点击按文档路由反查, 不用显示名, 数组下标或 face_id 去查点接口;
 * - 查询使用 filter + bbox + decimate;
 * - 密钥只从 getApiKey() 读取, 请求头为 x-api-key.
 *
 * 导出 createSolarWindLayers({ viewer, apiBase, getApiKey, parseWkb, onSite, onWindPoint }).
 */

/* global Cesium */

import {
  GRID_ORIGIN,
  OPENAPI_CANDIDATES,
  buildGridUrl,
  chooseOperations,
  detailPathFor,
  gridColorCss,
  gridExt,
  gridFeatures,
  operationsFromOpenApi,
  slimGridRecord,
  viewTooWide,
} from "./grid-api.js";

const SOLAR_ORIGIN = "https://solar.dev.starintell-insight.com";

const POINT_SELECT = "fid,site_id,point_id,wind_point_id,capacity_mw,status,adm_city,geom";

export function createSolarWindLayers(options = {}) {
  const {
    viewer,
    apiBase = `${SOLAR_ORIGIN}/api`,
    tileBase = SOLAR_ORIGIN,
    getApiKey,
    gridBase = GRID_ORIGIN,
    getGridApiKey,
    parseWkb,
    styleFace,
    onSite,
    onWindPoint,
    onGrid,
    onError,
  } = options;

  if (!viewer) throw new Error("createSolarWindLayers: viewer is required");

  const state = {
    faceSources: {},
    pointCollections: {},
    faceTiles: {},
    faceGen: {},
    pointGen: {},
    gridLines: null,
    gridPoints: null,
    gridGen: 0,
    gridSpec: undefined,
    gridDetails: [],
    siteCache: new Map(),
    handler: null,
    ignorePoints: false,
  };

  const fail = (err, ctx) => {
    try {
      (onError || console.warn)(err, ctx);
    } catch {
      /* ignore */
    }
  };

  function readKey(source) {
    try {
      const value = typeof source === "function" ? source() : source || "";
      return value ? String(value) : "";
    } catch {
      return "";
    }
  }

  function apiKey() {
    return readKey(getApiKey);
  }

  function gridKey() {
    return readKey(getGridApiKey);
  }

  async function fetchJson(url, { signal } = {}) {
    const key = apiKey();
    const headers = { Accept: "application/json" };
    if (key) headers["x-api-key"] = key;
    const response = await fetch(url, { headers, signal });
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 300);
      throw new Error(`HTTP ${response.status}: ${detail}`);
    }
    return response.json();
  }

  function queryUrl(collection, {
    filter,
    bbox,
    decimate = true,
    limit = 3000,
    withGeometry = true,
    select,
  } = {}) {
    const params = new URLSearchParams();
    if (filter) params.set("filter", filter);
    if (bbox) params.set("bbox", bbox);
    if (withGeometry) params.set("with_geometry", "true");
    if (decimate) params.set("decimate", "true");
    if (limit) params.set("limit", String(limit));
    if (select) params.set("select", select);
    return `${apiBase}/v1/query/${collection}?${params.toString()}`;
  }

  function itemGeometry(item) {
    if (item && item.geometry && item.geometry.type) return item.geometry;
    if (item && item.geom && item.geom.type) return item.geom;
    if (item && typeof item.geom === "string" && item.geom.length > 16 && parseWkb) {
      try {
        return parseWkb(item.geom);
      } catch {
        return null;
      }
    }
    return null;
  }

  function itemsToFeatureCollection(data) {
    if (data && data.type === "FeatureCollection") return data;
    const items = Array.isArray(data) ? data : (data && data.items) || [];
    return {
      type: "FeatureCollection",
      features: items
        .map((item) => {
          const geometry = itemGeometry(item);
          if (!item || !geometry) return null;
          const properties = {};
          for (const key of ["source_combo", "n_units", "face_id", "grw_fid", "farm_id", "site_id"]) {
            if (item[key] != null) properties[key] = item[key];
          }
          return { type: "Feature", geometry, properties };
        })
        .filter(Boolean),
    };
  }

  function queryMeta(data, drawn, collection, url) {
    const items = Array.isArray(data) ? data : (data && (data.items || data.features)) || [];
    return {
      collection,
      url,
      total: data && data.total != null ? data.total : null,
      returned: data && data.returned != null ? data.returned : items.length,
      decimated: data && data.decimated != null ? data.decimated : null,
      drawn,
    };
  }

  function viewportBbox(pad = 0.05) {
    const rect = viewer.camera.computeViewRectangle(viewer.scene.globe.ellipsoid);
    if (!rect) return null;
    const deg = (radians) => Cesium.Math.toDegrees(radians);
    let west = deg(rect.west);
    let south = deg(rect.south);
    let east = deg(rect.east);
    let north = deg(rect.north);
    if (east < west) return null;
    west = Math.max(-180, west - pad);
    south = Math.max(-85, south - pad);
    east = Math.min(180, east + pad);
    north = Math.min(85, north + pad);
    return [west, south, east, north].map((value) => value.toFixed(5)).join(",");
  }

  function defaultFaceStyle(domain, props) {
    if (domain === "wind") {
      const count = Number(props.n_units || 0);
      if (count >= 100) return Cesium.Color.fromCssColorString("#1f78b4").withAlpha(0.5);
      if (count >= 30) return Cesium.Color.fromCssColorString("#6baed6").withAlpha(0.45);
      return Cesium.Color.fromCssColorString("#9ecae1").withAlpha(0.4);
    }
    const key = String(props.source_combo || "");
    if (/屋顶|roof/i.test(key)) return Cesium.Color.fromCssColorString("#f6c85f").withAlpha(0.45);
    if (/地面|ground/i.test(key)) return Cesium.Color.fromCssColorString("#4e9f3d").withAlpha(0.45);
    return Cesium.Color.fromCssColorString("#f39c12").withAlpha(0.45);
  }

  function faceExt(domain, props) {
    const faceId = props.face_id != null ? String(props.face_id) : null;
    const grwFid = props.grw_fid != null ? String(props.grw_fid) : null;
    const farmId = props.farm_id != null ? String(props.farm_id) : null;
    let type = "face";
    if (grwFid || domain === "grw") type = "grw";
    else if (farmId || domain === "wind") type = "wind_face";
    return {
      type,
      face_id: faceId,
      grw_fid: grwFid,
      farm_id: farmId,
      site_id: props.site_id || null,
    };
  }

  function collectionFor(domain) {
    if (domain === "wind") return "wind_farm_v4";
    if (domain === "grw") return "grw_export";
    return "face_export";
  }

  function isAbort(error) {
    return error && (error.name === "AbortError" || /aborted/i.test(String(error.message || "")));
  }

  async function loadFaces({
    domain = "solar",
    filter,
    bbox,
    limit = 3000,
    decimate = true,
    signal,
  } = {}) {
    const collection = collectionFor(domain);
    const url = queryUrl(collection, {
      filter,
      bbox,
      limit,
      decimate,
      withGeometry: true,
    });
    state.faceGen[domain] = (state.faceGen[domain] || 0) + 1;
    const gen = state.faceGen[domain];
    let data;
    try {
      data = await fetchJson(url, { signal });
    } catch (error) {
      if (isAbort(error)) return null;
      throw error;
    }
    if (state.faceGen[domain] !== gen) return null;

    const fc = itemsToFeatureCollection(data);
    const dataSource = await Cesium.GeoJsonDataSource.load(fc, { clampToGround: false });
    if (state.faceGen[domain] !== gen) return null;
    const style = (props) => (styleFace ? styleFace(domain, props) : defaultFaceStyle(domain, props));

    for (const entity of dataSource.entities.values) {
      const props = entity.properties?.getValue?.(Cesium.JulianDate.now()) || {};
      const ext = faceExt(domain, props);
      entity.properties = new Cesium.PropertyBag({ __ext: ext });
      entity.name = ext.grw_fid || ext.farm_id || ext.face_id || ext.type;
      const color = style(props);
      if (entity.polygon) {
        entity.polygon.material = color;
        entity.polygon.outline = true;
        entity.polygon.outlineColor = Cesium.Color.WHITE.withAlpha(0.55);
        entity.polygon.outlineWidth = 1;
        entity.polygon.height = 0;
        entity.polygon.heightReference = Cesium.HeightReference.NONE;
      }
      if (entity.rectangle) {
        entity.rectangle.material = color;
        entity.rectangle.height = 0;
        entity.rectangle.heightReference = Cesium.HeightReference.NONE;
      }
    }

    const previous = state.faceSources[domain];
    if (previous) {
      try {
        viewer.dataSources.remove(previous, true);
      } catch {
        /* ignore */
      }
    }
    dataSource.__query = queryMeta(data, dataSource.entities.values.length, collection, url);
    state.faceSources[domain] = dataSource;
    viewer.dataSources.add(dataSource);
    return dataSource;
  }

  function pointPosition(item) {
    const lon = Number(item.lon ?? item.lng ?? item.longitude);
    const lat = Number(item.lat ?? item.latitude);
    if (Number.isFinite(lon) && Number.isFinite(lat)) return { lon, lat };

    if (typeof item.geom === "string" && item.geom.length > 16 && parseWkb) {
      try {
        const geometry = parseWkb(item.geom);
        if (geometry && geometry.type === "Point") {
          return { lon: geometry.coordinates[0], lat: geometry.coordinates[1] };
        }
      } catch {
        /* ignore */
      }
    }

    const coordinates = item.geometry && item.geometry.coordinates;
    if (Array.isArray(coordinates) && coordinates.length >= 2) {
      return { lon: coordinates[0], lat: coordinates[1] };
    }
    return null;
  }

  async function loadPoints({
    domain = "solar",
    filter,
    bbox,
    limit = 30000,
    decimate = true,
    signal,
  } = {}) {
    const collection = domain === "wind" ? "wind_point_master" : "solar_point_master";
    const url = queryUrl(collection, {
      filter,
      bbox,
      limit,
      decimate,
      withGeometry: false,
      select: POINT_SELECT,
    });
    state.pointGen[domain] = (state.pointGen[domain] || 0) + 1;
    const gen = state.pointGen[domain];
    let data;
    try {
      data = await fetchJson(url, { signal });
    } catch (error) {
      if (isAbort(error)) return null;
      throw error;
    }
    if (state.pointGen[domain] !== gen) return null;

    const points = new Cesium.PointPrimitiveCollection();
    let drawn = 0;
    for (const item of data.items || []) {
      const position = pointPosition(item);
      if (!position) continue;
      const color = domain === "wind"
        ? Cesium.Color.fromCssColorString("#1f78b4").withAlpha(0.95)
        : Cesium.Color.fromCssColorString("#e67e22").withAlpha(0.95);
      points.add({
        position: Cesium.Cartesian3.fromDegrees(position.lon, position.lat),
        pixelSize: 8,
        color,
        outlineColor: Cesium.Color.WHITE.withAlpha(0.7),
        outlineWidth: 1,
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        id: {
          __ext: {
            type: "point",
            domain,
            fid: item.fid,
            point_id: item.point_id ?? null,
            wind_point_id: item.wind_point_id ?? null,
            site_id: item.site_id || null,
          },
        },
      });
      drawn += 1;
    }

    if (state.pointGen[domain] !== gen) return null;
    const previous = state.pointCollections[domain];
    if (previous) {
      try {
        viewer.scene.primitives.remove(previous);
      } catch {
        /* ignore */
      }
    }
    points.__query = queryMeta(data, drawn, collection, url);
    points.__count = drawn;
    state.pointCollections[domain] = points;
    viewer.scene.primitives.add(points);
    return points;
  }

  async function loadFaceTiles({ domain = "solar", url, style } = {}) {
    const tilesUrl = url || (domain === "wind"
      ? `${tileBase}/tiles/wind_v1/tileset.json`
      : `${tileBase}/tiles/face_v3/tileset.json`);
    const tileset = await Cesium.Cesium3DTileset.fromUrl(tilesUrl);
    if (style) {
      tileset.style = style;
    } else if (Cesium.Cesium3DTileStyle) {
      tileset.style = new Cesium.Cesium3DTileStyle({
        color: domain === "wind" ? "color('#1f78b4', 0.5)" : "color('#f39c12', 0.45)",
      });
    }
    const previous = state.faceTiles[domain];
    if (previous) {
      try {
        viewer.scene.primitives.remove(previous);
      } catch {
        /* ignore */
      }
    }
    state.faceTiles[domain] = tileset;
    viewer.scene.primitives.add(tileset);
    return tileset;
  }

  async function fetchGrid(url, { signal } = {}) {
    const key = gridKey();
    const headers = { Accept: "application/json" };
    if (key) headers["x-api-key"] = key;
    const response = await fetch(url, { headers, signal });
    if (!response.ok) {
      const detail = (await response.text()).slice(0, 300);
      throw new Error(`HTTP ${response.status}: ${detail}`);
    }
    return response.json();
  }

  async function discoverGrid(signal, refresh) {
    if (!refresh && state.gridSpec !== undefined) return state.gridSpec;
    let lastError = null;
    for (const path of OPENAPI_CANDIDATES) {
      try {
        const doc = await fetchGrid(`${String(gridBase).replace(/\/$/, "")}${path}`, { signal });
        const parsed = operationsFromOpenApi(doc);
        state.gridSpec = parsed;
        state.gridDetails = parsed.details || [];
        return parsed;
      } catch (error) {
        if (isAbort(error)) throw error;
        lastError = error;
      }
    }
    state.gridSpec = null;
    state.gridDetails = [];
    state.gridDiscoverError = lastError;
    return null;
  }

  function geometryOfGrid(feature) {
    if (feature.geometry && feature.geometry.type) return feature.geometry;
    if (typeof feature.geom === "string" && parseWkb) {
      try {
        return parseWkb(feature.geom);
      } catch {
        return null;
      }
    }
    const lon = Number(feature.lon);
    const lat = Number(feature.lat);
    if (Number.isFinite(lon) && Number.isFinite(lat)) return { type: "Point", coordinates: [lon, lat] };
    const props = feature.properties || {};
    const propLon = Number(props.lon ?? props.lng ?? props.longitude);
    const propLat = Number(props.lat ?? props.latitude);
    if (Number.isFinite(propLon) && Number.isFinite(propLat)) {
      return { type: "Point", coordinates: [propLon, propLat] };
    }
    return null;
  }

  function removePrimitive(primitive) {
    if (!primitive) return;
    try {
      viewer.scene.primitives.remove(primitive);
    } catch {
      /* ignore */
    }
  }

  function drawGrid(kind, operation, data) {
    const features = gridFeatures(data);
    const previous = kind === "point" ? state.gridPoints : state.gridLines;
    removePrimitive(previous);
    let drawn = 0;
    if (kind === "point") {
      const points = new Cesium.PointPrimitiveCollection();
      for (const feature of features) {
        const geometry = geometryOfGrid(feature);
        if (!geometry || geometry.type !== "Point") continue;
        const [lon, lat] = geometry.coordinates;
        const ext = gridExt("point", feature.properties, operation.path);
        points.add({
          position: Cesium.Cartesian3.fromDegrees(lon, lat),
          pixelSize: 12,
          color: Cesium.Color.fromCssColorString(gridColorCss(ext.voltage)).withAlpha(0.95),
          outlineColor: Cesium.Color.WHITE.withAlpha(0.75),
          outlineWidth: 1,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
          id: { __ext: ext },
        });
        drawn += 1;
      }
      points.__query = { collection: operation.path, total: null, returned: features.length, decimated: false, drawn };
      points.__count = drawn;
      state.gridPoints = points;
      viewer.scene.primitives.add(points);
      return points;
    }

    const lines = new Cesium.PolylineCollection();
    for (const feature of features) {
      const geometry = geometryOfGrid(feature);
      if (!geometry) continue;
      const parts = geometry.type === "LineString"
        ? [geometry.coordinates]
        : geometry.type === "MultiLineString"
          ? geometry.coordinates
          : [];
      const ext = gridExt("line", feature.properties, operation.path);
      const color = Cesium.Color.fromCssColorString(gridColorCss(ext.voltage)).withAlpha(0.95);
      for (const part of parts) {
        if (!Array.isArray(part) || part.length < 2) continue;
        lines.add({
          positions: part.map(([lon, lat]) => Cesium.Cartesian3.fromDegrees(lon, lat)),
          width: 4,
          material: Cesium.Material.fromType("Color", { color }),
          id: { __ext: ext },
        });
        drawn += 1;
      }
    }
    lines.__query = { collection: operation.path, total: null, returned: features.length, decimated: false, drawn };
    lines.__count = drawn;
    state.gridLines = lines;
    viewer.scene.primitives.add(lines);
    return lines;
  }

  async function loadGrid({
    lines = true,
    points = true,
    bbox,
    country,
    limit = 2000,
    minV = 0,
    powerValue = "line",
    signal,
    refreshSpec = false,
  } = {}) {
    if (!bbox) throw new Error("输电查询需要当前视口 bbox, 不能一次拉全国.");
    if (viewTooWide(bbox)) {
      throw new Error("视口超过 8 度. 输电接口没有 decimate, 请缩小范围后再查.");
    }
    state.gridGen += 1;
    const gen = state.gridGen;
    const discovered = await discoverGrid(signal, refreshSpec);
    if (state.gridGen !== gen) return null;
    const chosen = chooseOperations(discovered);
    const query = { bbox, country, limit, minV, powerValue };
    const result = { lines: null, points: null, warning: "", spec: chosen.fromOpenApi ? "openapi" : "fallback" };

    const warnings = [];
    if (lines) {
      try {
        const url = buildGridUrl(gridBase, chosen.line, query);
        const data = await fetchGrid(url, { signal });
        if (state.gridGen !== gen) return null;
        result.lines = drawGrid("line", chosen.line, data);
      } catch (error) {
        if (isAbort(error)) throw error;
        warnings.push(error.message || String(error));
      }
    } else {
      removePrimitive(state.gridLines);
      state.gridLines = null;
    }

    if (points) {
      if (!chosen.point) {
        warnings.push("没有读到输电点的 OpenAPI 路径. 线按说明里的 /v1/segments 请求. 点要等 power-grid-api.prod.starintell-insight.com 的 /openapi.json 能打开后再自动选择.");
      } else {
        try {
          const url = buildGridUrl(gridBase, chosen.point, query);
          const data = await fetchGrid(url, { signal });
          if (state.gridGen !== gen) return null;
          result.points = drawGrid("point", chosen.point, data);
        } catch (error) {
          if (isAbort(error)) throw error;
          warnings.push(error.message || String(error));
        }
      }
    } else {
      removePrimitive(state.gridPoints);
      state.gridPoints = null;
    }
    result.warning = warnings.join("\n");
    return result;
  }

  async function openGrid(ext) {
    const relative = detailPathFor(ext, state.gridDetails);
    if (!relative) return slimGridRecord(ext);
    try {
      const record = await fetchGrid(`${String(gridBase).replace(/\/$/, "")}${relative}`);
      return slimGridRecord(record) || slimGridRecord(ext);
    } catch (error) {
      fail(error, { at: "openGrid", ext });
      return slimGridRecord(ext);
    }
  }

  function extFromTileFeature(feature) {
    const faceId = feature.getProperty("face_id");
    const grwFid = feature.getProperty("grw_fid");
    const farmId = feature.getProperty("farm_id");
    if (faceId == null && grwFid == null && farmId == null) return null;
    let type = "face";
    if (grwFid != null) type = "grw";
    else if (farmId != null) type = "wind_face";
    return {
      type,
      face_id: faceId != null ? String(faceId) : null,
      grw_fid: grwFid != null ? String(grwFid) : null,
      farm_id: farmId != null ? String(farmId) : null,
      site_id: feature.getProperty("site_id") || null,
    };
  }

  function isTileFeature(value) {
    if (!value || typeof value.getProperty !== "function") return false;
    if (Cesium.Cesium3DTileFeature && value instanceof Cesium.Cesium3DTileFeature) return true;
    if (Cesium.Cesium3DTilePointFeature && value instanceof Cesium.Cesium3DTilePointFeature) return true;
    return false;
  }

  function extFromEntity(entity) {
    if (!entity) return null;
    if (entity.__ext) return entity.__ext;
    if (entity.id && entity.id.__ext) return entity.id.__ext;
    const prop = entity.properties && entity.properties.__ext;
    if (!prop) return null;
    return prop.getValue ? prop.getValue(Cesium.JulianDate.now()) : prop;
  }

  function extFromPick(picked) {
    if (!picked) return null;
    const tile = [picked, picked.primitive].find(isTileFeature);
    if (tile) return extFromTileFeature(tile);
    return extFromEntity(picked.id) || extFromEntity(picked.primitive) || extFromEntity(picked);
  }

  function rankExt(ext) {
    if (!ext) return 99;
    if (ext.type === "point") return 0;
    if (ext.type === "grid_point") return 1;
    if (ext.type === "grw") return 2;
    if (ext.type === "face") return 3;
    if (ext.type === "wind_face") return 4;
    if (ext.type === "grid_line") return 5;
    return 50;
  }

  function chooseExt(pickedList) {
    let best = null;
    let bestRank = 99;
    for (const picked of pickedList || []) {
      const ext = extFromPick(picked);
      const rank = rankExt(ext);
      if (ext && rank < bestRank) {
        best = ext;
        bestRank = rank;
      }
    }
    return best;
  }

  function drill(position) {
    if (typeof viewer.scene.drillPick === "function") {
      return viewer.scene.drillPick(position, 16) || [];
    }
    const picked = viewer.scene.pick(position);
    return picked ? [picked] : [];
  }

  async function resolveSiteId(ext) {
    if (!ext) return null;
    const key = JSON.stringify(ext);
    if (state.siteCache.has(key)) return state.siteCache.get(key);

    let siteId = null;
    try {
      if (ext.type === "point" && ext.domain === "wind") {
        if (ext.fid == null) {
          siteId = ext.site_id || null;
        } else {
          const data = await fetchJson(
            `${apiBase}/v1/query/wind_point_master?filter=${encodeURIComponent(`fid:eq:${ext.fid}`)}&limit=1`,
          );
          siteId = data?.items?.[0]?.site_id || ext.site_id || null;
        }
      } else if (ext.type === "point") {
        if (ext.fid == null) {
          siteId = ext.site_id || null;
        } else {
          const point = await fetchJson(`${apiBase}/v1/points/by-fid/${encodeURIComponent(ext.fid)}`);
          siteId = point.site_id || ext.site_id || null;
        }
      } else if (ext.type === "grw") {
        if (ext.grw_fid == null) {
          siteId = ext.site_id || null;
        } else {
          const geometry = await fetchJson(
            `${apiBase}/v1/geometries/${encodeURIComponent(`solar:grw:${ext.grw_fid}`)}`,
          );
          siteId = geometry.site_id || ext.site_id || null;
        }
      } else if (ext.type === "face") {
        if (ext.face_id == null) {
          siteId = ext.site_id || null;
        } else {
          const geometry = await fetchJson(
            `${apiBase}/v1/geometries/${encodeURIComponent(`solar:geom:${ext.face_id}`)}`,
          );
          siteId = geometry.site_id || null;
          if (!siteId) siteId = `solar:site:${ext.face_id}`;
        }
      } else if (ext.type === "wind_face") {
        siteId = ext.farm_id ? `wind:site:C-${ext.farm_id}` : ext.site_id || null;
      } else {
        siteId = ext.site_id || null;
      }
    } catch (error) {
      if (ext.type === "face" && ext.face_id) siteId = `solar:site:${ext.face_id}`;
      else if (ext.type === "wind_face" && ext.farm_id) siteId = `wind:site:C-${ext.farm_id}`;
      else siteId = ext.site_id || null;
      if (!siteId) fail(error, { at: "resolveSiteId", ext });
    }

    if (siteId) state.siteCache.set(key, siteId);
    return siteId;
  }

  async function fetchSite(siteId) {
    return fetchJson(
      `${apiBase}/v1/sites/${encodeURIComponent(siteId)}?include=geometries,phases&limit=500`,
    );
  }

  async function fetchWindPoint(ref) {
    const data = await fetchJson(
      `${apiBase}/v1/query/wind_point_master?filter=${encodeURIComponent(`fid:eq:${ref.fid}`)}&limit=1`,
    );
    return data?.items?.[0] || null;
  }

  async function openSite(siteId, ref) {
    if (!siteId) return null;
    try {
      const site = await fetchSite(siteId);
      if (site && onSite) onSite(site, ref);
      return site;
    } catch (error) {
      fail(error, { at: "openSite", siteId });
      return null;
    }
  }

  async function openWindPoint(ref) {
    try {
      const point = await fetchWindPoint(ref);
      if (point && onWindPoint) onWindPoint(point, ref);
      return point;
    } catch (error) {
      fail(error, { at: "openWindPoint", ref });
      return null;
    }
  }

  function setIgnorePoints(value) {
    state.ignorePoints = Boolean(value);
  }

  function installClick() {
    if (state.handler) return state.handler;
    const handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);
    state.handler = handler;
    let ticket = 0;

    handler.setInputAction(async (movement) => {
      const my = ++ticket;
      const hidden = [];
      let pickedList;
      if (state.ignorePoints) {
        const collections = [...Object.values(state.pointCollections), state.gridPoints];
        for (const collection of collections) {
          if (collection && collection.show) {
            collection.show = false;
            hidden.push(collection);
          }
        }
      }
      try {
        pickedList = drill(movement.position);
      } finally {
        for (const collection of hidden) collection.show = true;
      }
      if (state.ignorePoints) {
        pickedList = (pickedList || []).filter((picked) => {
          const ext = extFromPick(picked);
          return !ext || (ext.type !== "point" && ext.type !== "grid_point");
        });
      }
      const ext = chooseExt(pickedList);
      if (!ext || my !== ticket) return;

      try {
        if (ext.type === "grid_line" || ext.type === "grid_point") {
          const record = await openGrid(ext);
          if (my !== ticket) return;
          if (onGrid) onGrid(record, ext);
          return;
        }
        if (ext.type === "point" && ext.domain === "wind") {
          const point = await fetchWindPoint(ext);
          if (my !== ticket || !point) return;
          if (onWindPoint) onWindPoint(point, ext);
          return;
        }
        const siteId = await resolveSiteId(ext);
        if (my !== ticket || !siteId) return;
        const site = await fetchSite(siteId);
        if (my !== ticket || !site) return;
        if (onSite) onSite(site, ext);
      } catch (error) {
        if (my === ticket) {
          const at = ext.type === "point" && ext.domain === "wind" ? "openWindPoint" : "openSite";
          fail(error, { at, ext });
        }
      }
    }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

    return handler;
  }

  function installViewportRefresh(refresh, { delay = 300 } = {}) {
    let timer = null;
    const onMove = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const bbox = viewportBbox();
        if (!bbox) return;
        Promise.resolve(refresh(bbox)).catch((error) => fail(error, { at: "viewportRefresh" }));
      }, delay);
    };
    viewer.camera.moveEnd.addEventListener(onMove);
    return () => {
      clearTimeout(timer);
      viewer.camera.moveEnd.removeEventListener(onMove);
    };
  }

  function clearGrid(kind = "all") {
    if (kind === "all" || kind === "line") {
      removePrimitive(state.gridLines);
      state.gridLines = null;
    }
    if (kind === "all" || kind === "point") {
      removePrimitive(state.gridPoints);
      state.gridPoints = null;
    }
  }

  function clear({ domain, kind = "all" } = {}) {
    if (!domain || domain === "grid") {
      clearGrid(kind === "face" ? "all" : kind);
      if (domain === "grid") return;
    }
    const domains = domain ? [domain] : ["solar", "wind", "grw"];
    for (const name of domains) {
      if (kind === "all" || kind === "face") {
        const source = state.faceSources[name];
        if (source) {
          try {
            viewer.dataSources.remove(source, true);
          } catch {
            /* ignore */
          }
        }
        delete state.faceSources[name];
      }
      if (kind === "all" || kind === "point") {
        const points = state.pointCollections[name];
        if (points) {
          try {
            viewer.scene.primitives.remove(points);
          } catch {
            /* ignore */
          }
        }
        delete state.pointCollections[name];
      }
      if (kind === "all" || kind === "tiles") {
        const tiles = state.faceTiles[name];
        if (tiles) {
          try {
            viewer.scene.primitives.remove(tiles);
          } catch {
            /* ignore */
          }
        }
        delete state.faceTiles[name];
      }
    }
  }

  function destroy() {
    if (state.handler) {
      try {
        state.handler.destroy();
      } catch {
        /* ignore */
      }
      state.handler = null;
    }
    clear();
    state.siteCache.clear();
  }

  return {
    state,
    queryUrl,
    viewportBbox,
    loadFaces,
    loadPoints,
    loadFaceTiles,
    loadGrid,
    openGrid,
    installClick,
    installViewportRefresh,
    setIgnorePoints,
    resolveSiteId,
    openSite,
    openWindPoint,
    clear,
    destroy,
  };
}
