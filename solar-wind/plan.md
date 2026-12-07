# 光伏 / 风电

## 仓库里现有的做法

本仓库没有 Vite, 也没有 package.json. 每个功能是一个目录里的静态 HTML, Cesium 1.140 从 cesium.com 的 CDN 引入. 根目录 `index.html` 只做链接. 新页面从 `CesiumTemplate.html` 起: 同一个 ion token, 一个 `cesiumContainer`.

`vercel.json` 只声明了输出目录, 没有把 solar API 反代进来. 测试方式本来是 `python -m http.server 8000`, 它不能转发跨域请求.

## 接入决定

- 页面放在 `solar-wind/index.html`, 图层模块是 `solar-wind/solar-wind-layers.js`, 导出 `createSolarWindLayers`.
- 浏览器不直连 `https://solar.dev.starintell-insight.com`. `dev_server.py` 提供静态文件, 并把 `/solar-api/*` 转到说明文档里的源站. 这是本地开发代理, 不是对方的 relay, 也不是仓库里原来就有的服务.
- 密钥不进仓库. `getApiKey()` 读 `config.local.js` 里的 `window.__SOLAR_API_KEY`. 没有这个文件时, 代理可以用环境变量 `SOLAR_API_KEY` 补请求头 `x-api-key`.
- 面走 `GeoJsonDataSource`, `clampToGround: false`, 不加载世界地形, 避免贴地后面不显示. 点走 `PointPrimitiveCollection`, 坐标优先 `lon/lat`, 否则用纯 JS 解析 WKB hex. 不引入 wkx.
- 实体和点只保留 `__ext`. 样式在替换属性之前用 `source_combo` / `n_units` 算好. 不使用 CZML, 也不把 `capacity`, 行政区或几何原文留在场景里.
- 点击路由按说明文档: 光伏点 `points/by-fid/{fid}`, 风点 `wind_point_master?filter=fid:eq:`, 光伏面 `geometries/solar:geom:`, GRW `geometries/solar:grw:`, 风场面直接组成 `wind:site:C-{farm_id}`. 不用显示名, 下标或 `face_id` 查点.
- 默认拾取顺序是点, GRW, 光伏面, 风场面. 「点选时让开点」对应说明里的隐藏点再 pick, 这样密点盖住面时仍能点到面.
- 光伏, 风电, GRW 各用自己的 dataSource / primitive. 替换某一域时不清除另一域.
- 查询带 `filter`, 可选 `bbox`, 默认 `decimate=true`. 视口在 `camera.moveEnd` 后 300ms 刷新.
- 3D Tiles 只保留 `loadFaceTiles()`, URL 用说明里的示例, 不在打开页面时自动加载.
- 输电走单独的 `/grid-api` 代理, 基地址是 `https://power-grid-api.prod.starintell-insight.com`. 不把光伏密钥转过去.
- 线的保底是说明里的 `GET /v1/segments`. 点只从 OpenAPI 里带空间参数的点类 GET 选择, 读不到文档时不猜路径.
- 视口超过 8 度不请求. `limit` 最大 10000. `__ext` 只留稳定 ID 和少数显示字段.

## Cesium

用到的类型: `Viewer`, `GeoJsonDataSource`, `PointPrimitiveCollection`, `ScreenSpaceEventHandler`, `Cesium3DTileset`, `PropertyBag`, `Cartesian3`, `Color`, `Rectangle`, `Camera.computeViewRectangle`.

文档: https://cesium.com/learn/cesiumjs/ref-doc/
