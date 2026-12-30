# CFD 体素可视化调研与示例

## 目标

调研 CFD 体数据能否在 CesiumJS / 3D Tiles 中显示, 并在本仓库放一个可运行示例.

本页数据是合成标量场, 用来模仿细长箭体跨声速绕流中的马赫数, 压力比和温度比. 它不是 Fluent 或 SU2 的计算结果.

## 调研结论

CesiumJS 当前稳定版已经能显示体素, 但这条能力仍是实验性的.

核对日期: 2026-12-29.

| 项目 | 核实结果 |
| --- | --- |
| 当前 CesiumJS 下载页版本 | 1.148.1, 发布日期 2026-12-02. 见 [Downloads](https://cesium.com/downloads/) |
| 本仓库页面使用的版本 | 1.140, 与 `CesiumTemplate.html` 一致 |
| 体素进入 CesiumJS | 1.101 (2023-01-02) 加入实验性 `3DTILES_content_voxels`. 见 [CHANGES.md](https://github.com/CesiumGS/cesium/blob/1.148.1/CHANGES.md) |
| 1.127 格式变化 | `Cesium3DTilesVoxelProvider` 改为读取带 `EXT_primitive_voxels` 的 glTF 瓦片. 旧的自定义 JSON 体素瓦片不再支持 |
| 1.140 | 官方 Sandcastle 已包含 Voxel Rendering, Voxel Picking, Voxels in 3D Tiles. CDN 构建中可检出 `VoxelPrimitive`, `Cesium3DTilesVoxelProvider`, `VoxelContent`, `viewerVoxelInspectorMixin` |
| 1.148.1 | `Cesium3DTilesVoxelProvider.fromUrl` 开始加载 3D Tiles 2.0 体素 tileset. `fromGltf` 被弃用, 计划在 1.152 移除 |
| 文档状态 | [VoxelPrimitive](https://cesium.com/learn/cesiumjs/ref-doc/VoxelPrimitive.html) 与 [Cesium3DTilesVoxelProvider](https://cesium.com/learn/cesiumjs/ref-doc/Cesium3DTilesVoxelProvider.html) 均标注 Experimental |
| 加载方式 | 体素 tileset 不能走普通 `Cesium3DTileset`. 2025-03-04 有人用 Cesium 1.27 加载官方 `VoxelBox3DTiles` 时得到 `Unsupported 3D Tiles Extension: 3DTILES_content_voxels`. 见 [论坛帖](https://community.cesium.com/t/unsupported-3d-tiles-extension-3dtiles-content-voxels/39039) |
| 形状限制 | 当前 provider 只接受 box, region, `3DTILES_bounding_volume_cylinder`. 规则网格体素不能直接表达 Fluent/SU2 的非结构网格 |
| 3D Tiles 2.0 | 草案 PR [3d-tiles#876](https://github.com/CesiumGS/3d-tiles/pull/876) 在 2026-09-30 的评论中写明处于 OGC Public RFC. `3DTILES_content_voxels` 与 `EXT_voxels` 在 [3d-tiles#845](https://github.com/CesiumGS/3d-tiles/issues/845) 的扩展表中标为 Final Draft. Khronos `EXT_primitive_voxels` 提案 [glTF#2496](https://github.com/KhronosGroup/glTF/pull/2496) 仍为 open |

因此: 背景资料里“3D Tiles 2.0 原生体素可直接切分 Fluent/SU2 马赫数场”不能当成已经落地的生产能力. 当前能核对的事实是, CesiumJS 已提供实验性体素渲染, 数据需要先变成规则网格, 再写成 3D Tiles 体素或自定义 `VoxelProvider`.

本仓库 `SampleData/Cesium3DTiles/Voxel/` 里的旧样例仍是 JSON + `a.bin` 格式, 与 Cesium 1.140 官方样例的 `0.gltf` + `EXT_primitive_voxels` 不一致. 本示例没有改那批旧文件.

## 可核对的例子

### 官方 Sandcastle

1. Voxel Rendering  
   程序化体素, 形状有 box / ellipsoid / cylinder, 用 CustomShader 控制颜色和透明度.  
   https://sandcastle.cesium.com/?src=Voxel%20Rendering.html  
   源码: https://github.com/CesiumGS/cesium/blob/1.140/Apps/Sandcastle/gallery/Voxels.html

2. Voxel Picking  
   鼠标拾取单个体素, 读取 metadata.  
   https://sandcastle.cesium.com/?src=Voxel%20Picking.html

3. Voxels in 3D Tiles  
   用 `Cesium3DTilesVoxelProvider.fromUrl` 加载官方小样例 `VoxelBox3DTiles`, `VoxelCylinder3DTiles`, `VoxelEllipsoid3DTiles`.  
   https://sandcastle.cesium.com/?src=Voxels%20in%203D%20Tiles.html  
   1.140 样例 tileset: https://github.com/CesiumGS/cesium/tree/1.140/Apps/SampleData/Cesium3DTiles/Voxel

这些官方样例是 2 x 4 x 3 一类的调试网格, 颜色跟格子坐标走, 不是 CFD 结果.

### 真实大体素应用, 但不是火箭 CFD

1. swissgeol viewer  
   瑞士地下岩性和渗透系数体素. Cesium 成员在 2026-03-06 的回复里把它列为真实数据例子.  
   https://viewer.swissgeol.ch/  
   https://community.cesium.com/t/voxels-from-3d-tiles-example/45414  
   数据入口示例: `https://download.swissgeol.ch/testvoxel/20240415/Voxel-Aaretal-Combined/tileset.json`

2. Bedrock.engineer / GeoTOP  
   荷兰 GeoTOP 地下体素, 约 9.1 亿个体素, CesiumJS + `3DTILES_content_voxels`, 支持切片.  
   https://geotop.bedrock.engineer/  
   https://cesium.com/blog/2026/04/08/bedrock-engineer-streams-subsurface-with-voxels/  
   https://bedrock.engineer/geotop-cesium-certified/

3. ORION WX  
   NOAA NEXRAD / MRMS 雷达风暴体素, 博文写明按 3D Tiles 2.0 流式加载.  
   https://cesium.com/blog/2026/12/07/orion-wx-weather-with-3d-tiles-voxels/

4. Cesium 路线图博文中的墨西哥湾水温体素截图  
   https://cesium.com/blog/2025/06/23/cesium-roadmap-for-bridging-the-built-and-natural-environment/  
   官方没有同时给出可运行 Sandcastle 或公开 tileset.

### CFD 相关, 但不是 Cesium 体素

1. ISPRS 2020 论文把 Stuttgart 街区 Fluent 风场做成点云, 再转 3D Tiles 点云或六边形网格, 在 Cesium 一类 Web 地球上显示. 这是点云/网格方案, 不是 `VoxelPrimitive`.  
   https://doi.org/10.5194/isprs-annals-vi-4-w2-2020-157-2020

本次调研没有找到可再分发, 且已经做成 Cesium 3D Tiles 体素的公开火箭 CFD 算例. 所以本页使用明确标注的合成体数据.

## 和替代方案的差别

| 做法 | 本仓库能否直接跑 | 和 3D Tiles 体素的差别 |
| --- | --- | --- |
| `Cesium3DTilesVoxelProvider` + `VoxelPrimitive` | 能. 本示例采用这条路 | 这就是当前 CesiumJS 的 3D Tiles 体素路径, 但是实验性 API |
| 自定义 `VoxelProvider` 程序化给数 | 能. 官方 Voxel Rendering 就是这样 | 渲染器相同, 但不经过 3D Tiles 文件 |
| 点云 / 顶点着色网格 / 切片纹理 | 能, 仓库里已有 Primitive 和尾焰例子 | 看到的是离散点或表面, 没有体素射线步进, 也没有 3D Tiles 体素 LOD |
| 直接加载 Fluent/SU2 非结构网格 | 当前 CesiumJS 体素接口做不到 | 需要先重采样到规则 box/cylinder/ellipsoid 网格 |

## 本示例实现

文件夹: `CfdVoxel/`

- `generate_cfd_voxels.py`: 生成合成场和 3D Tiles 体素文件
- `data/tileset.json`: 3D Tiles 1.1, `3DTILES_content_voxels`, box 范围 24 m x 24 m x 56 m
- `data/tiles/0/0/0/0.gltf`: `EXT_primitive_voxels` + 四个 SCALAR 属性 `mach`, `pressure`, `temperature`, `solid`
- `cfdVoxel.html`: CesiumJS 1.140 页面

合成场是轴对称解析场, 不是 Navier-Stokes 解. 它包含来流马赫数 1.35, 头部弓形激波, 肩部膨胀, 近壁低速高温层, 以及尾后低速热尾迹. 箭体内部 `solid = 1`, 着色器里不画.

页面控制:

- 切换马赫数, 压力比, 温度比
- 阈值下限
- 不透明度
- X/Y/Z 切面和半剖
- 叠加 `model/simpleRocket.glb`

放置位置: 经度 100.291, 纬度 40.958, 高度 1600 m. 当地地形大约 1040 m, 所以体数据和火箭都在地面以上.

glTF 体素轴和 3D Tiles 不同. 生成脚本按 `3DTILES_content_voxels` 说明, 把 3D Tiles 的 `[x, y, z]` 转到 glTF 的 `[x, z, Ny-1-y]`.

3D Tiles box 体素的 `minBounds` / `maxBounds` 是米制半轴, 不是程序化例子里的 -1 到 1. 切面滑条按这个范围计算.

## 如何打开

在仓库根目录:

```
python -m http.server 8000
```

浏览器打开:

```
http://localhost:8000/CfdVoxel/cfdVoxel.html
```

也可以从 `index.html` 的 CfdVoxel 卡片进入.

如需重新生成数据:

```
python CfdVoxel/generate_cfd_voxels.py
```

## 验证

2026-12-29 用本地静态服务打开页面后确认:

- 状态栏显示已加载 32 x 32 x 64 合成体素
- 能看到绕火箭的马赫数体显示
- X 切面能看到头部高马赫区, 箭体附近减速带和尾后低速区
- 温度场加阈值后, 只留下激波和尾迹附近的高温区域

当前做不到的部分:

- 没有真实火箭 CFD 网格
- 没有把非结构网格直接送进 Cesium
- 没有时间序列流场
- 3D Tiles 2.0 体素加载要到 CesiumJS 1.148.1 才进入 `fromUrl`, 本页按仓库约定停在 1.140 和 3D Tiles 1.1 体素扩展
