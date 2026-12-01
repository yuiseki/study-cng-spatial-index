# DuckDB + GeoParquet 2D Spatial Index Experiment

## 結論（先読み）

1. **bbox-cols（xmin/ymin/xmax/ymax 列）が最速・最正確。**
   viewport サイズに関わらず 2–5 ms で一定。DuckDB の row group column statistics が自動的に pruning を行うため、IN 述語 overhead がない。

2. **IN 述語 overhead がすべての cell-based scheme に共通するボトルネック。**
   セル数が ~500 を超えると DuckDB は顕著に遅くなる。これは 3D Morton で観測された同じ問題の 2D 版。

3. **各 scheme のスイートスポット:**
   - H3: res=8–9（小〜中 viewport、2–6 ms、10–261 cells）
   - GeoHash: prec=6–7（2–10 ms；prec=8 以上は IN が爆発し 538 ms）
   - Quadkey: z=15–17（2–11 ms；z=19 の大 viewport は 92 ms）
   - Morton2D: viewport が大きくなっても range 数の増加が緩やか（最大 252 ranges、10 ms）

4. **コースすぎる解像度は FP が激増する。**
   H3 res=7・GeoHash prec=5・Quadkey z=15 は vp=0.01° で全件の 30–60% を返してしまう。

5. **HEALPix (NESTED) は被覆を区間に分ければ取りこぼしゼロ、四隅の min/max 1 区間では取りこぼす。**
   cdshealpix の zone_search / cone_search の被覆を [lo, hi] 区間にまとめた版は全クエリ・全 depth で recall 1.0。
   study-pg-spatial-index の四隅 min/max 方式（naive）は vp=0.01° で recall 0.85（点）/ 0.87（建物）、
   r=500 m で 0.87 に落ち、しかも偽陽性率は 72–84%。詳細は [HEALPix の節](#healpix-nested-ipix)。

---

## 目的

PostGIS GiST を持たない DuckDB + Parquet 環境で、
代表的な 2D 空間インデックス設計を比較する。

[3D Route 実験](../duckdb-geoparquet-3d-route/README.md) が「高さ次元を持つ 3D key design」を比較したのに対し、
本実験は **2D（水平位置のみ）** の空間インデックスパターンを比較する。

## 実験設定

| 項目 | 値 |
|------|-----|
| データ（点） | OSM 台東区 点フィーチャー 25,821 件 |
| データ（面） | OSM 台東区 建物 36,521 件（bbox cover） |
| 中心座標 | lon=139.785, lat=35.713 |
| viewport サイズ | 0.01° / 0.05° / 0.10° |
| radius | 500 m / 1,000 m / 2,000 m |
| DuckDB | 1.3.x |
| Parquet row group | 50,000 rows |

## 比較する scheme

| scheme | key | sort key | 特徴 |
|--------|-----|----------|------|
| H3 | 六角形セル文字列 | (resolution, h3_cell) | 均等面積セル、res=7–10 |
| GeoHash | Base32 文字列 | (precision, geohash) | 文字列プレフィックス局所性 |
| Quadkey | Web Mercator タイル文字列 | (zoom, quadkey) | Web 地図タイルと完全互換 |
| Morton2D | uint64 Z-order key | (zoom, key_u64) | single sorted key、box query で OR ranges |
| HEALPix | uint64 NESTED ipix | (depth, ipix) | 球面上の等面積セル、depth=13–17、被覆を BETWEEN 区間に |
| bbox-cols | xmin/ymin/xmax/ymax 列 | (xmin) | DuckDB column statistics で自動 pruning |

## Parquet ファイルサイズ

| ファイル | 行数 | サイズ |
|----------|------|--------|
| cells_h3_points.parquet (res=7–10) | 103,284 | 0.44 MB |
| cells_geohash_points.parquet (prec=5–8) | 103,284 | 0.50 MB |
| cells_quadkey_points.parquet (z=15,17,19) | 77,463 | 0.39 MB |
| cells_morton2d_points.parquet (z=19) | 25,821 | 0.19 MB |
| cells_h3_poly.parquet (res=7–10) | 146,090 | 0.72 MB |
| cells_geohash_poly.parquet (prec=5–8) | 197,702 | 1.02 MB |
| cells_quadkey_poly.parquet (z=15,17,19) | 128,096 | 0.63 MB |
| cells_morton2d_poly.parquet (z=19) | 50,937 | 0.27 MB |
| cells_healpix_points.parquet (depth=13–17) | 129,105 | 0.62 MB |
| cells_healpix_poly.parquet (depth=13–17) | 230,526 | 1.10 MB |
| points_with_bbox.geoparquet | 25,821 | 1.57 MB |
| poly_with_bbox.geoparquet | 36,521 | 3.86 MB |

## viewport_points 結果（点クエリ）

### vp=0.01°（約 1 km 四方）

| scheme | resolution | n_cells / n_ranges | count | avg_ms |
|--------|-----------|---------------------|-------|--------|
| **bbox_cols** | — | — | **3,400** | **2.2** |
| Morton2D | z=19 | 8 ranges | 3,874 | 2.0 |
| H3 | res=9 | 10 cells | 3,022 | 2.1 |
| H3 | res=10 | 71 cells | 3,349 | 2.6 |
| GeoHash | prec=7 | 72 cells | 4,344 | 2.7 |
| Quadkey | z=17 | 24 cells | 4,641 | 2.4 |
| Quadkey | z=19 | 285 cells | 3,614 | 3.6 |
| GeoHash | prec=6 | 3 cells | 5,472 | 2.1 |
| H3 | res=8 | 2 cells | 3,493 | 2.2 |

### vp=0.05°（約 5 km 四方）

| scheme | resolution | n_cells / n_ranges | count | avg_ms |
|--------|-----------|---------------------|-------|--------|
| **bbox_cols** | — | — | **25,821** | **4.1** |
| Quadkey | z=15 | 35 cells | 25,821 | 5.2 |
| GeoHash | prec=6 | 50 cells | 25,821 | 5.3 |
| H3 | res=8 | 38 cells | 25,821 | 5.3 |
| Morton2D | z=19 | 104 ranges | 25,821 | 7.2 |
| H3 | res=9 | 261 cells | 25,819 | 6.3 |
| Quadkey | z=17 | 456 cells | 25,821 | 6.5 |
| GeoHash | prec=7 | 1,369 cells | 25,821 | 9.7 |
| H3 | res=10 | 1,814 cells | 25,821 | 10.9 |

### vp=0.10°（約 10 km 四方）

| scheme | resolution | n_cells / n_ranges | count | avg_ms |
|--------|-----------|---------------------|-------|--------|
| **bbox_cols** | — | — | **25,821** | **3.9** |
| H3 | res=8 | 148 cells | 25,821 | 5.9 |
| GeoHash | prec=6 | 209 cells | 25,821 | 5.9 |
| Morton2D | z=19 | 252 ranges | 25,821 | 9.6 |
| Quadkey | z=15 | 132 cells | 25,821 | 5.6 |
| H3 | res=9 | 1,032 cells | 25,821 | 8.6 |
| Quadkey | z=17 | 1,748 cells | 25,821 | 11.2 |
| GeoHash | prec=7 | 5,402 cells | 25,821 | 20.9 |
| H3 | res=10 | 7,253 cells | 25,821 | 28.3 |
| Quadkey | z=19 | 26,460 cells | 25,821 | **92.3** |
| GeoHash | prec=8 | 170,236 cells | 25,821 | **538.7** |

## viewport_poly 結果（建物クエリ）

| scheme | resolution | vp=0.01° count | vp=0.01° ms | vp=0.05° ms | vp=0.10° ms |
|--------|-----------|---------------|-------------|-------------|-------------|
| **bbox_cols** | — | **4,833** | **3.0** | **5.6** | **5.1** |
| Morton2D | z=19 | 5,518 | 2.5 | 9.9 | 12.7 |
| H3 | res=9 | 4,249 | 2.5 | 7.8 | 9.9 |
| H3 | res=10 | 4,709 | 3.1 | 14.6 | 32.1 |
| GeoHash | prec=7 | 6,042 | 3.2 | 10.9 | 22.3 |
| GeoHash | prec=6 | 7,834 | 2.7 | 7.5 | 7.4 |
| Quadkey | z=17 | 6,462 | 3.1 | 9.5 | 13.7 |
| Quadkey | z=19 | 5,216 | 3.8 | 29.6 | **96.1** |
| GeoHash | prec=8 | 4,999 | 8.0 | 130.3 | **514.7** |

## radius_points 結果（H3 grid_disk）

| resolution | r=500m (k, cells) | count | ms | r=1000m (k, cells) | count | ms |
|-----------|-------------------|-------|----|--------------------|-------|-----|
| res=9 | k=3, 37 cells | 11,117 | 3.6 | k=6, 127 cells | 24,858 | 5.9 |
| res=10 | k=8, 217 cells | 9,224 | 3.9 | k=16, 817 cells | 24,616 | 7.8 |

H3 radius は grid_disk による近似のため、真の円より大きいエリアをカバーする。
正確な距離フィルタには bbox_cols + 事後 Haversine フィルタが適している。

## HEALPix (NESTED ipix)

### 方式

- 点は cdshealpix（BSD-3-Clause、healpy は GPL のため不使用）の `lonlat_to_healpix` で NESTED ipix（uint64）にし、depth=13–17 を 1 表に縦持ちする（sort key は `(depth, ipix)`）。
- 建物は bbox を `zone_search`（経線・緯線を辺とする領域。`box_search` は大円の辺なので使わない）で被覆し、depth ごとにセルを展開する。
- クエリ領域は viewport なら `zone_search`、radius なら `cone_search` の被覆（MOC、粗いセルを含む）を目的の depth の連続区間 `[ipix << 2Δ, ((ipix+1) << 2Δ) - 1]` に展開し、隣接区間を併合して `ipix BETWEEN lo AND hi` の OR にする。区間の併合は隙間ゼロのみなので、被覆以外のセルは足さない。
- **naive** は study-pg-spatial-index の `systems/healpix/bench/points/*.sql` の再現。bbox の四隅の ipix の min / max を 1 区間として BETWEEN で取る。radius は同 SQL と同じく `radius_m / 111320` 度の正方形（経度方向も同じ度数）の四隅。
- recall と偽陽性率（fp_rate = 余分な件数 / 返した件数）は、viewport が bbox_cols の述語、radius が点の haversine 距離を真値とする。H3 と Morton2D の recall は `accuracy_reference.csv` に同じ真値で出す。

セル幅（面積の平方根）の目安: depth 13 ≈ 800 m、14 ≈ 400 m、15 ≈ 200 m、16 ≈ 100 m、17 ≈ 50 m。

### 結果（2026-12-01 の 1 回の実行 `20261201T032300Z`、全 scheme 同じ実行の値）

#### vp=0.01°（約 1 km 四方、真値 点 3,400 / 建物 4,833）

| scheme | 解像度 | n_ranges / n_cells | 点 count | 点 recall | 点 fp | 点 ms | 建物 recall | 建物 fp | 建物 ms |
|--------|--------|--------------------|---------|-----------|-------|-------|-------------|---------|---------|
| bbox_cols | — | — | 3,400 | 1.0 | 0 | 2.5 | 1.0 | 0 | 3.3 |
| HEALPix | d=13 | 4 ranges | 8,832 | 1.0 | 0.62 | 2.5 | 1.0 | 0.60 | 3.4 |
| HEALPix | d=15 | 11 ranges | 5,038 | 1.0 | 0.33 | 2.7 | 1.0 | 0.31 | 3.0 |
| HEALPix | d=16 | 22 ranges | 4,039 | 1.0 | 0.16 | 3.3 | 1.0 | 0.19 | 4.3 |
| HEALPix | d=17 | 43 ranges | 3,787 | 1.0 | 0.10 | 5.3 | 1.0 | 0.12 | 6.6 |
| HEALPix naive | d=13 | 1 range | 17,602 | **0.851** | 0.84 | 3.3 | **0.871** | 0.76 | 3.6 |
| HEALPix naive | d=17 | 1 range | 16,067 | **0.850** | 0.82 | 3.4 | **0.870** | 0.72 | 3.8 |
| Morton2D | z=19 | 8 ranges | 3,874 | 1.0 | 0.12 | 1.8 | 1.0 | 0.12 | 2.3 |
| H3 | res=9 | 10 cells | 3,022 | 0.803 | 0.10 | 1.9 | 0.802 | 0.09 | 2.3 |
| H3 | res=10 | 71 cells | 3,349 | 0.950 | 0.04 | 2.4 | 0.938 | 0.04 | 3.4 |

#### vp=0.10°（約 10 km 四方、全件が真値）

| scheme | 解像度 | n_ranges / n_cells | 点 ms | 建物 ms | recall |
|--------|--------|--------------------|-------|---------|--------|
| bbox_cols | — | — | 4.3 | 5.5 | 1.0 |
| HEALPix | d=13 | 26 ranges | 5.5 | 7.6 | 1.0 |
| HEALPix | d=15 | 104 ranges | 11.4 | 11.4 | 1.0 |
| HEALPix | d=16 | 212 ranges | 15.3 | 17.6 | 1.0 |
| HEALPix | d=17 | 423 ranges | 28.6 | 34.8 | 1.0 |
| HEALPix naive | d=17 | 1 range | 5.0 | 6.4 | 1.0 |
| Morton2D | z=19 | 252 ranges | 10.2 | 12.9 | 1.0 |
| H3 | res=9 | 1,032 cells | 9.2 | 10.3 | 1.0 |
| H3 | res=10 | 7,253 cells | 30.6 | 36.6 | 1.0 |

#### radius_points（cone_search、真値は haversine）

| r | 真値 | HEALPix d=15 (ranges / recall / fp / ms) | HEALPix d=17 | naive d=17 (recall / fp / ms) |
|---|------|------------------------------------------|--------------|-------------------------------|
| 500 m | 2,837 | 11 / 1.0 / 0.31 / 2.7 | 34 / 1.0 / 0.11 / 4.4 | 0.869 / 0.74 / 2.4 |
| 1,000 m | 9,612 | 17 / 1.0 / 0.27 / 4.6 | 62 / 1.0 / 0.08 / 8.0 | 0.998 / 0.57 / 4.5 |
| 2,000 m | 25,030 | 35 / 1.0 / 0.01 / 7.0 | 127 / 1.0 / 0.003 / 13.1 | 1.0 / 0.03 / 4.6 |

depth 13–17 の全行は `data/results/<timestamp>/2d/summary.csv`（scheme = `healpix` / `healpix_naive`）にある。

### 所見

1. **被覆を区間にした HEALPix は、全 depth・全クエリで recall 1.0。** 区間数は depth を 1 上げるごとにほぼ倍（vp=0.10° で 26 → 423）、時間もそれに比例して伸びる（5.5 → 28.6 ms）。depth=15–16 が vp=0.01° で fp 0.16–0.33・3 ms 前後、vp=0.10° で 100–200 区間・11–15 ms と釣り合う。
2. **naive（四隅の min/max 1 区間）は取りこぼす。仮説どおり。** vp=0.01° では depth に関わらず点の 15%（3,400 件中約 510 件）、建物の 13% を落とす。r=500 m でも 13% を落とす。NEST の格子は経緯度の軸に対して斜めの菱形で、ipix は菱形の中の Z 順なので、経緯度の箱の四隅が ipix の最小・最大にならない。合成データのテスト（`tests/test_healpix_key.py`）でも台東区周辺のランダムな箱 2,000 個のうち 1,548 個で取りこぼしが起きた。
3. **naive は取りこぼしながら偽陽性も多い。** 1 区間が箱よりずっと広い Z 順の範囲を含むため、vp=0.01° で返す件数は真値の約 5 倍（fp 0.72–0.84）。区間 1 本なので時間は 3–6 ms と速いが、それは件数が台東区全体（2.6 万点）で頭打ちになっているから。
4. **vp=0.05° と 0.10° で naive の recall が 0.9999–1.0 に見えるのは、台東区のデータが全部箱の中にあるため。** この 2 つの大きさでは scheme の正しさを区別できない。
5. Morton2D（z=19、gap_factor=4 で併合）は vp=0.01° で 8 区間・fp 0.12・recall 1.0 と、HEALPix d=17（43 区間・fp 0.10）より区間が少ない。HEALPix の利点は球面上の等面積と全球で同じ扱いができることで、この台東区の箱では速さの差にはならない。


## IN 述語 overhead の閾値

DuckDB における IN 述語のスケーリング（点クエリ vp=0.10°):

| cells / ranges | avg_ms |
|----------------|--------|
| ~100–200 | 5–10 ms |
| ~500–1,000 | 8–12 ms |
| ~5,000–7,000 | 20–28 ms |
| ~26,000 | 92 ms |
| ~170,000 | 539 ms |

**IN 述語は ~500 cells を超えると線形的にコストが増加する。**
bbox-cols と Morton2D（BETWEEN ranges）はこの overhead から自由。

## 制約

- 点クエリの「実際の件数」は bbox_cols の値を基準とした（PostGIS PIP なし）
- polygon cover は bbox ベース（strict polygon cover ではない）
- H3 poly は `geo_to_cells`（inner containment）の fallback として centroid cell を使用
- radius は H3 `grid_disk` による近似（真の円ではない）
- Parquet は local filesystem（object storage での range request 効率は未計測）
- HEALPix は球面モデル（lon/lat をそのまま球面座標として扱う）。radius の真値も同じ球（半径 6,371,008.8 m）の haversine
- HEALPix 建物は bbox の zone_search 被覆（polygon_search は `healpix_polygon_ranges` として用意したが bench では未使用）
- vp=0.05° と 0.10° は台東区のデータ全件を含むため、recall の差が出るのは実質 vp=0.01° と r=500 m / 1,000 m
