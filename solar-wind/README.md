# 光伏 / 风电 / 输电

在 Cesium 里查询并显示:

- 光伏, 风电的面和点. 基地址 `https://solar.dev.starintell-insight.com`, 文档 `/api/docs`, OpenAPI `/api/openapi.json`.
- 全球输电的线和点. 基地址 `https://power-grid-api.prod.starintell-insight.com`, 文档 `/docs`.

本仓库没有对方的 relay. 浏览器从本地页面直连会被跨域拦住, 所以开发时用下面的同源代理. 代理只是把路径原样转走.

## 启动

在仓库根目录执行:

```
python solar-wind/dev_server.py
```

浏览器打开:

```
http://127.0.0.1:8000/solar-wind/
```

入口页 `index.html` 里的「光伏 / 风电查询」也指向这个页面.

`python -m http.server` 只能发静态文件, 没有 `/solar-api` 代理, 查询会失败. 请用上面的 `dev_server.py`.

若返回 `upstream_unreachable` 或 `Name or service not known`, 当前网络解析不到源站主机名. 页面和代理仍然使用上面的真实基地址, 没有内置另一套数据. 需要在能解析这两个主机名的网络里运行.

2026-12-07 在这台环境里用 8.8.8.8 和 1.1.1.1 查询, `solar.dev.starintell-insight.com` 与 `power-grid-api.prod.starintell-insight.com` 都是 NXDOMAIN, HTTPS 在发请求头之前就失败. 因此这里没有拿到线上 OpenAPI, 也没有用真实数据做点击验证.

默认监听 `127.0.0.1:8000`. 需要换端口时设置 `PORT`.

## 配置密钥

请求使用请求头 `x-api-key`. 不要把密钥写进仓库, 也不要写进 URL.

两种方式, 有一种即可.

1. 本地文件. 复制 `solar-wind/config.example.js` 为 `solar-wind/config.local.js`, 写入:

```js
window.__SOLAR_API_KEY = "你的密钥";
```

`config.local.js` 已被 `solar-wind/.gitignore` 忽略. 页面的 `getApiKey()` 读取 `window.__SOLAR_API_KEY`, 再放进 `x-api-key`.

2. 环境变量. 启动代理前设置 `SOLAR_API_KEY`. 浏览器没有带头时, 代理只在 `/solar-api` 上补 `x-api-key`. 代理日志只记录请求行, 不记录这个头.

```
SOLAR_API_KEY=你的密钥 python solar-wind/dev_server.py
```

文件和环境变量同时存在时, 以浏览器头为准, 代理不改写它.

输电是否要密钥, 这台环境连不上文档, 没法核对. 代理默认不给 `/grid-api` 加光伏密钥, 先按匿名请求. 只有确认输电文档要求鉴权时, 再单独设置 `GRID_API_KEY` 或 `window.__GRID_API_KEY`. 不要把光伏密钥抄过去, 除非文档写明二者相同.

## 查询

页面默认看向北京, 筛选为 `adm_city:eq:北京市`.

- `filter`: 业务条件, 多个条件用英文逗号 AND. `in` 的多个值用竖线 `|`, 不要用逗号.
- `bbox`: 勾选「当前视口 bbox」后, 用相机当前范围, 不把国家或省市写成矩形.
- `decimate`: 默认打开. 抽稀时 `limit` 最大 30000, 关闭抽稀时最大 2000.
- 光伏面 `face_export`, 风电面 `wind_farm_v4`, GRW 面 `grw_export`, 光伏点 `solar_point_master`, 风电点 `wind_point_master`.
- 同一条 filter 会发给每个勾选的表. `adm_*` 这些表都有. `capacity_mw` / `status` 只适合点, 查点时不要勾面.
- 勾选「视口刷新」后, 相机停止移动约 300ms, 用新的 bbox 重新查询已勾选的图层. 加载风电不会清掉光伏.
- 面用 GeoJSON 实体, `clampToGround` 为 false. 点用 `PointPrimitiveCollection`. 场景上只挂 `__ext`, 不把整行字段放进实体或 CZML.

3D Tiles 按钮会请求说明文档里的示例地址 `/tiles/face_v3/tileset.json` 或 `/tiles/wind_v1/tileset.json`. 这只是示例, 源站没有该瓦片时按钮会报错, 不影响面和点查询.

## 点击

点击后读取 `__ext`, 再按这个路由查, 不用显示名, 数组下标或 `face_id` 去查点接口.

| 对象 | 路由 |
|---|---|
| 光伏点 | `GET /api/v1/points/by-fid/{fid}`, 再用返回的 `site_id` 打开站点 |
| 风电点 | `GET /api/v1/query/wind_point_master?filter=fid:eq:{fid}&limit=1`, 打开风点, 不走 `by-fid` |
| 光伏面 | `GET /api/v1/geometries/solar:geom:{face_id}`, 再打开站点 |
| GRW 面 | `GET /api/v1/geometries/solar:grw:{grw_fid}` |
| 风电场面 | `wind:site:C-{farm_id}`, 再 `GET /api/v1/sites/{site_id}` |

点和面叠在一起时, 默认优先点, 然后是 GRW, 光伏面, 风电场面. 勾选「点选时让开点」后, 这次拾取会先藏起点, 以便点到下面的面或瓦片.

站点请求是 `GET /api/v1/sites/{site_id}?include=geometries,phases&limit=500`. 面板只显示名称, 行政区, 容量, 状态和几何/期次条数, 不展示整包几何.

## 输电

勾选「输电线」和「输电点」后, 查询会走 `/grid-api`. 光伏的 `filter` 不会发给输电.

- 必须带当前视口. 东西或南北跨度超过 8 度就直接拒绝, 避免没有 `decimate` 时一次拉全国. `limit` 最大 10000.
- `country` 是可选的 ISO2, 和视口一起过滤. 只填国家, 不给视口, 不会发请求.
- 最低电压和 `power_value` 只在该接口的 OpenAPI 参数里存在时才附上. 线的保底参数来自接入说明: `GET /v1/segments`, `format=geojson`, `start_min_lon/lat`, `start_max_lon/lat`, `min_v`, `power_value`, `country`, `limit`.
- 打开页面或手动查询时, 先读 `/openapi.json` (其次 `/api/openapi.json`). 点只使用其中带空间参数的点类 GET, 例如路径或摘要里的 point, tower, substation, node. 读不到 OpenAPI 时不猜测点的路径, 状态栏会说明原因, 线仍按 `/v1/segments` 请求.
- 线和点按电压着色: 500 kV 及以上红, 330 kV 橙, 220 kV 黄橙, 110 kV 黄, 更低为蓝. 小于等于 2000 的数值按 kV 换算后再比.
- 场景上的 `__ext` 只保留类型, 稳定 ID, 路径, 电压, `power_value`, `country`, `name`. 不放几何和其他字段. 点击若 OpenAPI 有对应的 `/{id}` 路由, 用这个稳定 ID 再取一条, 面板仍只显示白名单字段.

## 网络限制

两个源站都要能做 DNS 解析. 解析失败时代理返回 502, 页面把错误写在左侧, 已画出的其他图层保留.

## 自检

```
node solar-wind/self-check.mjs
```

这个脚本用假的 Cesium 和假的接口响应, 检查 URL, `__ext` 和点击路由. 它不代替带密钥的真实查询.
