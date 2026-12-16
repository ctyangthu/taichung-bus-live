# 台中公車動態

臺中市 395 條市區公車路線的即時位置與時刻表，資料來自交通部 [TDX 運輸資料流通服務](https://tdx.transportdata.tw/)（與臺中市公車動態系統同一份來源）。

## 功能

- **GPS 即時**：地圖顯示所有回報 GPS 的公車（方向、時速、GPS 時間），點車輛可看資訊並跳到路線。
- **路線**：搜尋路線，看兩個方向的站序、各站到站時間、車輛目前在哪一站，以及起點發車時刻表（平日／假日）。
- **站牌**：搜尋站牌名稱，列出經過的路線方向與下一班車。
- **運行中**：目前各路線的車輛數。
- **班表推算**：不用 GPS，依官方發車時刻推算每一班車的位置，可拖時間軸或加速播放。

## 到站時間怎麼來的

| 畫面標示 | 來源 |
| --- | --- |
| 官方預估 | TDX `EstimatedTimeOfArrival`。有金鑰時自動更新；沒有金鑰時可在路線頁按「查詢官方預估到站」查一次（用掉 1 次額度，10 分鐘後不再採用） |
| GPS 推算（約 N 分） | 公車 GPS 位置投影到路線上，加上推算的行車時間 |
| 班表推算（約 HH:MM） | 起點**官方**發車時刻，加上推算的行車時間 |
| 官方班距（每 N 分） | 官方只公布班距的路線，直接顯示班距，不排出假想的班次 |
| 無班表 | TDX 沒有公布這個方向的班表 |

TDX 的臺中市班表只有**起點站發車時刻**（11,905 班中只有 32 班列出第二站以後的時間），所以各站行車時間只能推算：
相鄰兩站約 60 秒加上每公尺 0.085 秒，再依 TDX 官方預估到站資料，逐一路線方向乘上校正比值
（`tools/calibrate.py` → `data/calib.json`，全體比值 0.887）。

拿 2026-11-13 的官方預估到站快照交叉驗證（一半車輛校正、另一半檢驗），與官方預估相比：

| 官方預估 | 未校正（中位／九成內） | 校正後（中位／九成內） |
| --- | --- | --- |
| 10 分鐘內 | 1.5／4.9 分 | 1.2／3.7 分 |
| 10–20 分鐘 | 3.0／10.1 分 | 2.6／7.3 分 |
| 20–40 分鐘 | 5.2／17.6 分 | 4.9／12.2 分 |
| 40 分鐘以上 | 7.5／24.2 分 | 7.7／18.2 分 |

越遠的站誤差越大，所以推算的時間一律標「約」，要準確的到站時間請用官方預估。

## TDX 存取限制

- 未登入的 TDX 每個網路位址一天只能查詢 **20 次**。所以沒有金鑰時，頁面只在開啟時與按「更新 GPS」時讀取一次全市車輛位置（5 分鐘內重新整理會沿用上一次的結果）。
- 在頁面右上角「TDX 金鑰」填入自己的 Client ID／Secret 後，車輛位置每 20 秒自動更新，選取的路線改用官方預估到站。金鑰只存在瀏覽器的 localStorage，只會傳給 TDX。

## 資料限制

- 只收 TDX 公布的資料，不自行補班次。60 個路線方向 TDX 沒有班表（例如 300 往靜宜大學的臺中車站發車方向），這些方向不顯示各站時間；有 GPS 車輛時仍會依位置推算。
- 16 個路線方向只公布班距（例如 5、35、73），畫面顯示「每 N 分」。「班表推算」模式模擬車輛位置時，才依班距中值排出班次，並標明是推算的班次。
- TDX 班表只分平日與週六日。國定假日、颱風或交通管制的班次異動不在資料中，以客運業者公告為準。
- 環狀或折返路線上，GPS 推算可能把車輛對到錯的路段。
- 本系統為非官方展示，實際行車以臺中市政府與客運業者公告為準。

## 資料更新

部署流程每天台灣時間 03:30 自動從 TDX 重抓路線、站序、線形與班表，重建 `data/bus.json`。
新資料先經 `tools/check_data.py` 檢查（路線、站牌、班次數不得比前一版少一成以上），通過才提交回 repo 並上線；
TDX 連不上或資料可疑時沿用前一版，部署紀錄會出現警告。
GitHub 執行環境的網路位址由多人共用，免金鑰額度可能被用完；在 repo 的 Actions secrets 設定
`TDX_CLIENT_ID`、`TDX_CLIENT_SECRET` 就改用金鑰抓取。

## 專案結構

```
src/app.html          頁面（Leaflet + OpenStreetMap 圖磚）
data/bus.json         路線、站序、線形、發車時刻（tools/build_data.py 產生）
raw/                  TDX 原始資料（不納入版本控制）
tools/fetch_tdx.py    下載 TDX 的 Route、StopOfRoute、Shape、Schedule
tools/build_data.py   整理成 data/bus.json
tools/calibrate.py    用 raw/eta/ 的官方預估到站快照校正行車時間 → data/calib.json
tools/check_data.py   比對新舊 bus.json，資料異常時不更新
tools/build.py        組出 dist/
```

## 建置

```bash
python3 tools/build.py
```

更新路線與班表（未登入一次用掉 4 次查詢額度；可設定 `TDX_CLIENT_ID`、`TDX_CLIENT_SECRET`）：

```bash
python3 tools/fetch_tdx.py --force && python3 tools/build_data.py && python3 tools/build.py
```

重新校正行車時間：把 TDX 全市 `EstimatedTimeOfArrival` 存到 `raw/eta/日期-時間.json`（可放多份），再執行

```bash
python3 tools/calibrate.py --check   # 看交叉驗證誤差
python3 tools/calibrate.py && python3 tools/build_data.py && python3 tools/build.py
```

開發時可用 `?snapshot=檔名.json` 讀取放在 `dist/` 的 `RealTimeByFrequency` 快照，不消耗 TDX 額度。
