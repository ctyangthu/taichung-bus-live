#!/usr/bin/env python3
"""用 TDX 官方預估到站資料校正各路線方向的行車時間，寫入 data/calib.json。

TDX 的臺中市班表只有起點發車時刻，各站時間要靠
「相鄰兩站秒數 = SEG_BASE + SEG_PER_M × 距離」推算。這支程式拿 raw/eta/ 裡的
官方預估到站快照（同一輛車到前後各站的預估秒數差），算出每個路線方向
「官方 ÷ 公式」的比值中位數，build_data.py 再依比值調整。

用法：python3 tools/calibrate.py          # 需先跑過 build_data.py（要用 data/bus.json 的站序與里程）
      python3 tools/calibrate.py --check  # 交叉驗證：一半車輛校正、另一半檢驗
"""
import json, pathlib, statistics as st, sys, zlib, collections

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from build_data import SEG_BASE, SEG_PER_M, factor  # noqa: E402

DATA, OUT, ETA = ROOT / "data" / "bus.json", ROOT / "data" / "calib.json", ROOT / "raw" / "eta"


def base_secs(dr, i, j):
    """公式推算的 i → j 站秒數（不含校正）。"""
    return SEG_BASE * (j - i) + SEG_PER_M * (dr["o"][j] - dr["o"][i])


def observations():
    """[(路線方向, 車牌, [(站索引, 官方秒數), ...]), ...]"""
    data = json.loads(DATA.read_text())
    dirs = {(r["id"], d["d"]): d for r in data["routes"] for d in r["dirs"]}
    out, files = [], sorted(ETA.glob("*.json"))
    for f in files:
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
                out.append((f"{rid}:{d}", plate, dr, ix))
    return out, [f.name for f in files]


def fit(obs):
    ratios, allr = collections.defaultdict(list), []
    for key, _, dr, ix in obs:
        (i, a), (j, b) = ix[0], ix[-1]
        mt = base_secs(dr, i, j)
        if b > a and mt > 0:
            ratios[key].append((b - a) / mt)
            allr.append((b - a) / mt)
    g = st.median(allr)
    return {"g": round(g, 3), "k": {k: [round(st.median(v), 3), len(v)] for k, v in sorted(ratios.items())}}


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
    def line(sel):
        v = [e for off, e in errs if sel(off)]
        if not v:
            return "—"
        a = sorted(abs(x) for x in v)
        return f"中位 {st.median(a) / 60:.1f} 分、九成內 {a[int(.9 * len(a))] / 60:.1f} 分（偏差 {st.median(v) / 60:+.1f}，n={len(v)}）"
    print(f"{name}")
    for lo, hi in ((0, 10), (10, 20), (20, 40), (40, 999)):
        print(f"  官方 {lo}–{hi if hi < 999 else '以上'} 分：{line(lambda o: lo * 60 <= o < hi * 60)}")


def main():
    obs, files = observations()
    if not obs:
        sys.exit("raw/eta/ 沒有可用的預估到站快照")
    if "--check" in sys.argv:
        part = lambda p: zlib.crc32(p.encode()) % 2
        before, after = [], []
        for p in (0, 1):
            train = [o for o in obs if part(o[1]) == p]
            test = [o for o in obs if part(o[1]) != p]
            before += errors(test, None)
            after += errors(test, fit(train))
        report("未校正公式 vs 官方預估", before)
        report("校正後（另一半車輛檢驗）", after)
        return
    calib = fit(obs)
    calib["from"] = files
    OUT.write_text(json.dumps(calib, ensure_ascii=False, separators=(",", ":")))
    print(f"global ratio {calib['g']}, {len(calib['k'])} route directions, from {', '.join(files)}")


if __name__ == "__main__":
    main()
