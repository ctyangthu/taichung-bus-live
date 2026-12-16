#!/usr/bin/env python3
"""用 TDX 官方預估到站資料校正各路線方向的行車時間，寫入 data/calib.json。

TDX 的臺中市班表只有起點發車時刻，各站時間要靠
「相鄰兩站秒數 = SEG_BASE + SEG_PER_M × 距離」推算。這支程式拿 raw/eta/ 裡的
官方預估到站快照（同一輛車到前後各站的預估秒數差），算出每個路線方向
「官方 ÷ 公式」的比值中位數，build_data.py 再依比值調整。

行車時間隨時段差很多（2026-12-16 23:10 的夜間快照比 11/13 16:23 的日間快照快約 17%），
所以依快照時間（檔名的 HHMM）分早尖峰 06–09、日間 09–17、晚尖峰 17–20、夜間 20–06
各自校正（時段定義在 build_data.py 的 BANDS）。尖峰沒有快照時沿用日間的比值。

用法：python3 tools/fetch_tdx.py --eta      # 先抓一份快照到 raw/eta/
      python3 tools/calibrate.py --check    # 交叉驗證：各時段一半車輛校正、另一半檢驗
      python3 tools/calibrate.py            # 寫入 data/calib.json（需先跑過 build_data.py）
"""
import json, pathlib, statistics as st, sys, zlib, collections

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from build_data import SEG_BASE, SEG_PER_M, BANDS, band_of, factor  # noqa: E402

DATA, OUT, ETA = ROOT / "data" / "bus.json", ROOT / "data" / "calib.json", ROOT / "raw" / "eta"


def base_secs(dr, i, j):
    """公式推算的 i → j 站秒數（不含校正）。"""
    return SEG_BASE * (j - i) + SEG_PER_M * (dr["o"][j] - dr["o"][i])


def snapshot_band(name):
    """檔名 YYYYMMDD-HHMM.json → 時段索引。"""
    hhmm = name.split("-")[1][:4]
    return band_of(int(hhmm[:2]) * 60 + int(hhmm[2:]))


def observations():
    """{時段: [(路線方向, 車牌, 方向資料, [(站索引, 官方秒數), ...]), ...]}, {時段: [檔名]}"""
    data = json.loads(DATA.read_text())
    dirs = {(r["id"], d["d"]): d for r in data["routes"] for d in r["dirs"]}
    out, files = collections.defaultdict(list), collections.defaultdict(list)
    for f in sorted(ETA.glob("*.json")):
        b = snapshot_band(f.name)
        files[b].append(f.name)
        obs = collections.defaultdict(dict)
        for e in json.loads(f.read_text()):
            if e.get("EstimateTime") is None or not e.get("PlateNumb"):
                continue
            obs[(e["RouteUID"], e["Direction"], e["PlateNumb"])][e["StopSequence"]] = e["EstimateTime"]
        for (rid, d, plate), m in obs.items():
            dr = dirs.get((rid, d))
            if not dr:
                continue
            q2i = {q: i for i, q in enumerate(dr["q"])}
            ix = sorted((q2i[s], v) for s, v in m.items() if s in q2i)
            if len(ix) >= 2:
                out[b].append((f"{rid}:{d}", f"{f.name}:{plate}", dr, ix))
    return out, files


def fit(obs):
    ratios, allr = collections.defaultdict(list), []
    for key, _, dr, ix in obs:
        (i, a), (j, b) = ix[0], ix[-1]
        mt = base_secs(dr, i, j)
        if b > a and mt > 0:
            ratios[key].append((b - a) / mt)
            allr.append((b - a) / mt)
    return {"g": round(st.median(allr), 3), "n": len(allr),
            "k": {k: [round(st.median(v), 3), len(v)] for k, v in sorted(ratios.items())}}


def errors(obs, calib):
    out = []
    for key, _, dr, ix in obs:
        f = factor(calib, key) if calib else 1
        i0, a = ix[0]
        for j, b in ix[1:]:
            if b > a:
                out.append((b - a, base_secs(dr, i0, j) * f - (b - a)))
    return out


def report(name, errs):
    def line(lo, hi):
        v = [e for off, e in errs if lo * 60 <= off < hi * 60]
        if not v:
            return "—"
        a = sorted(abs(x) for x in v)
        return f"{st.median(a) / 60:.1f}／{a[int(.9 * len(a))] / 60:.1f}（{st.median(v) / 60:+.1f}）"
    print(f"  {name:12s}" + "　".join(f"{lo}–{hi if hi < 999 else ''}分 {line(lo, hi)}"
                                      for lo, hi in ((0, 10), (10, 20), (20, 40), (40, 999))))


def main():
    obs, files = observations()
    if not obs:
        sys.exit("raw/eta/ 沒有可用的預估到站快照")
    if "--check" in sys.argv:
        print("與官方預估的誤差：中位／九成內（偏差），單位分鐘；校正用一半車輛，檢驗用另一半")
        part = lambda p: zlib.crc32(p.encode()) % 2
        for b, o in sorted(obs.items()):
            print(f"{BANDS[b][2]}（{', '.join(files[b])}，{len(o)} 車次）")
            before, after = [], []
            for p in (0, 1):
                train = [x for x in o if part(x[1]) == p]
                test = [x for x in o if part(x[1]) != p]
                before += errors(test, None)
                after += errors(test, fit(train))
            report("未校正", before)
            report("校正後", after)
        return
    fits = {b: fit(o) for b, o in obs.items()}
    bands = []
    for b, (lo, hi, name) in enumerate(BANDS):
        # 沒有快照的時段：尖峰沿用日間，其他沿用任一有資料的時段
        day = next(i for i, x in enumerate(BANDS) if x[2] == "日間")
        src = b if b in fits else day if day in fits else next(iter(fits))
        bands.append({**fits[src], "name": name, "from": lo, "to": hi, "files": files.get(src, []),
                      **({"borrowed": BANDS[src][2]} if src != b else {})})
    OUT.write_text(json.dumps({"bands": bands}, ensure_ascii=False, separators=(",", ":")))
    for x in bands:
        print(f"{x['name']} {x['from']:02d}–{x['to']:02d} 時：全體比值 {x['g']}，{len(x['k'])} 個路線方向，"
              f"來源 {', '.join(x['files'])}" + (f"（沿用{x['borrowed']}）" if "borrowed" in x else ""))


if __name__ == "__main__":
    main()
