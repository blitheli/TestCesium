# 月球南极本地 3D Tiles 月面光照

## 目标

在 `moonsp3dtiles.html` 上让本地 `ldem80s` 南极 3D Tiles 呈现随太阳移动的月面光照. 验收: 拖动时间后明暗跟着太阳走, 底色不再使用固定方向的烘焙山体阴影, 阴影接近黑色.

云端拿不到用户机器上约 45 GB, 21845 个 `.glb` 的瓦片, 因此仓库只提交脚本, 页面和小样例检查. 大栅格和瓦片都不进仓库.

## 已核对的数据事实

- 页面使用 CesiumJS 1.140, 默认加载 `./ldem80s/tileset.json`.
- 用户机器上瓦片在 `F:\GIS\out\ldem80s`, 通过目录联接挂到 `D:\TestCesium\MoonSp3Dtiles\ldem80s`.
- tileset 由 STK AgTerrain2Tiles 13.1.0 生成, `asset.version` 1.0, 带 `3DTILES_content_gltf`.
- `.glb` 只有 `POSITION` 和 `TEXCOORD_0`, 没有 `NORMAL`. 材质是普通 PBR, 没有 `KHR_materials_unlit`.
- 影像来源是 `F:/GIS/LDEM_80S_20MPP_ADJ_HILL.tiff`, 灰度山体阴影已烘焙进底色. 地形是 `F:/GIS/LDEM_80S_20MPP_ADJ.tiff`.
- CesiumJS 1.140 `MaterialPipelineStage`: 图元没有 `NORMAL` 时把 lightingModel 设为 `UNLIT`. `GeometryPipelineStage` 只在存在 `NORMAL` 语义时加 `HAS_NORMALS`. `LightingStageFS` 的 PBR 分支要求同时有 `LIGHTING_PBR` 和 `HAS_NORMALS`. 引擎不会自动补法线.

## 四步做法

### 1. 无阴影反照率

仓库里没有可用反照率. 公开来源有:

- LROC WAC empirically normalized 643 nm 南极镶嵌 `WAC_EMP_643NM_P900S0000_304P`, 约 100 m, 60S-90S, 光度归一化, 适合作为无阴影底色.
- LOLA `LDAM_50S_1000M` 1064 nm 反照率, 1 km, 用来补永久阴影区里 WAC 缺测的像素.

另一台电脑上的 `E:\GIS\Lunar_LRO_LROC-WAC_Mosaic_global_100m_June2013.tif` 是形态镶嵌, 仍带光照, 脚本会拒绝把它当反照率. `*_HILL.tiff` 同样拒绝.

`replace_albedo.py` 用瓦片顶点的月固坐标和 `TEXCOORD_0` 把反照率栅格采样进纹理, 写到新目录. 缺数据时退出并打印下载地址, 不生成假反照率.

WAC EMP 约 100 m, 比 20 m DEM 粗. 这是目前公开且类型正确的南极反照率, 不是 20 m 无阴影影像.

### 2. DEM 坡度平滑法线

`write_dem_normals.py` 读取原始 DEM, 在南极立体投影平面上按像元步长取邻域高程, 还原到月固直角坐标后叉乘得到平滑法线, 再变换回 glTF 局部坐标写入 `NORMAL`.

相邻瓦片采样同一套 DEM 坡度, 接缝两侧法线一致. 这不是按三角形平面法线平均.

默认写到新目录, 不覆盖 `F:\GIS\out\ldem80s`.

### 3. Lunar-Lambert CustomShader

页面用 `CustomShader`, `lightingModel = UNLIT`, 在片段里按场景光方向 `czm_lightDirectionEC` 计算 Lunar-Lambert:

`shade = (1 - L) * mu0 + L * 2 * mu0 / (mu0 + mu)`, `L = 1 - phase / pi`.

有 `NORMAL` 时用顶点法线. 若仍加载未处理瓦片, 回退到屏幕空间导数法线, 那只是临时平面法线, 最终结果以 DEM 法线为准.

太阳方向跟 `SunLight` 和时钟走, 打开 animation / timeline 后可拖动时间.

Cesium 默认用地球固定系把 ICRF 太阳方向转到场景. 月球页面必须在创建 Viewer 之前设置:

```
Cesium.Transforms.computeIcrfToCentralBodyFixedMatrix = Cesium.Transforms.computeIcrfToMoonFixedMatrix
```

否则同一 UTC 时刻每天的明暗会重复, 不符合月球约 29.5 天的昼夜周期.

### 4. 阴影

`viewer.shadows = true`, tileset `ShadowMode.ENABLED`, `shadowMap.darkness = 0.02`, 接近月面黑. 默认 0.3 会让阴影发灰. `maximumDistance` 提到 2500000 m, 否则南极俯视距离下阴影会被裁掉. 关闭 `fadingEnabled`, 避免掠射太阳时阴影被 horizon fade 吃掉.

## 本地命令

Windows, 先安装:

```
pip install numpy rasterio pillow
```

下载反照率, 不要放进仓库:

```
WAC_EMP_643NM_P900S0000_304P.TIF
http://imbrium.mit.edu/DATA/LOLA_GDR/POLAR/FLOAT_IMG/LDAM_50S_1000M_FLOAT.IMG
http://imbrium.mit.edu/DATA/LOLA_GDR/POLAR/FLOAT_IMG/LDAM_50S_1000M_FLOAT.LBL
```

WAC 下载页:

```
https://pds.lroc.im-ldi.com/data/LRO-L-LROC-5-RDR-V1.0/LROLRC_2001/DATA/MDR/WAC_EMP/WAC_EMP_643NM_P900S0000_304P.TIF
```

处理到新目录:

```
python MoonSp3Dtiles/prepare_lunar_tiles.py --tiles F:\GIS\out\ldem80s --dem F:\GIS\LDEM_80S_20MPP_ADJ.tiff --albedo D:\GIS\WAC_EMP_643NM_P900S0000_304P.TIF --lola-albedo D:\GIS\LDAM_50S_1000M_FLOAT.IMG --out F:\GIS\out\ldem80s_lit --workers 4
```

若反照率还没下完, 可先只写法线:

```
python MoonSp3Dtiles/prepare_lunar_tiles.py --tiles F:\GIS\out\ldem80s --dem F:\GIS\LDEM_80S_20MPP_ADJ.tiff --out F:\GIS\out\ldem80s_lit --skip-albedo --workers 4
```

然后把目录联接 `MoonSp3Dtiles\ldem80s_lit` 指到 `F:\GIS\out\ldem80s_lit`. 页面会优先加载 `./ldem80s_lit/tileset.json`, 找不到再退回 `./ldem80s/tileset.json`.

小样例检查:

```
python MoonSp3Dtiles/check_lunar_pipeline.py
```

静态服务:

```
python -m http.server 8000
```

打开 `MoonSp3Dtiles/moonsp3dtiles.html`.

## 缺少的数据

- 无阴影反照率栅格不在本仓库, 也不在云端环境.
- 用户本机已知的是山体阴影和 DEM.
- 45 GB 瓦片不在本仓库, 云端不能做最终目视验收.

## 验证

`check_lunar_pipeline.py` 用合成南极 DEM, 两块相邻无 `NORMAL` 的 GLB 和合成反照率, 检查:

- 投影往返
- Lunar-Lambert 夜侧为 0, 相位为 pi 时退回 Lambert
- 拒绝 hillshade 和形态镶嵌文件名
- 写出 `NORMAL`, 单位长度, 接缝法线接近
- 纹理不再是原来的山体阴影坡度
- 页面包含 Lunar-Lambert, 时间轴和阴影黑度
