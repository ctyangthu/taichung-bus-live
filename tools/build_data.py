#!/usr/bin/env python3
"""把 raw/ 的 TDX 臺中市公車資料整理成 data/bus.json。

每條路線每個方向：站序（含各站在線形上的里程與推估行車秒數）、簡化後的線形、
平日與假日的發車時刻。TDX 的臺中市班表只有起點站發車時刻，各站時間為推算：
相鄰兩站秒數依公式推算（t，未校正），再乘上 data/calib.json 依官方預估到站校正的比值；
比值分早尖峰、日間、晚尖峰、夜間四個時段（k，依發車時刻選用），由頁面在計算時套用。

只收 TDX 公布的資料：官方沒有班表的方向就留空，不用對向班表代推；
只公布班距的路線存班距（hw），不展開成一班一班的時刻。
"""
import json, math, pathlib, re, datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
RAW, OUT = ROOT / "raw", ROOT / "data" / "bus.json"
KX = 111320 * math.cos(math.radians(24.15))  # 公尺／經度
KY = 110540
# 由 TDX 預估到站資料回歸而得：相鄰兩站行車秒數 ≈ SEG_BASE + SEG_PER_M × 距離
SEG_BASE, SEG_PER_M = 60, 0.085
SIMPLIFY_M = 4
CALIB = ROOT / "data" / "calib.json"
# 校正時段：[起, 迄（時）, 名稱]；夜間跨午夜。尖峰沒有快照時沿用日間（見 calibrate.py）
BANDS = [[6, 9, "早尖峰"], [9, 17, "日間"], [17, 20, "晚尖峰"], [20, 6, "夜間"]]


def band_of(minute):
    h = (minute // 60) % 24
    return next(i for i, (lo, hi, _) in enumerate(BANDS) if (lo <= h < hi if lo < hi else h >= lo or h < hi))


def factor(calib, key, prior=3):
    """官方預估到站 ÷ 公式 的比值；樣本少的路線方向往全體比值收斂。"""
    g = calib["g"]
    k, n = calib["k"].get(key, (g, 0))
    return (k * n + g * prior) / (n + prior)


def load(name):
    return json.loads((RAW / f"{name}.json").read_text())


def parse_wkt(g):
    pts = []
    for part in re.findall(r"\(([^()]+)\)", g):
        for p in part.split(","):
            x, y = p.split()[:2]
            pts.append((float(x), float(y)))
    return pts


def xy(p):
    return (p[0] * KX, p[1] * KY)


def simplify(pts, tol):
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    m = [xy(p) for p in pts]
    while stack:
        a, b = stack.pop()
        ax, ay = m[a]
        bx, by = m[b]
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        best, bi = 0, -1
        for i in range(a + 1, b):
            px, py = m[i]
            if L == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L))
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            if d > best:
                best, bi = d, i
        if best > tol:
            keep[bi] = True
            stack += [(a, bi), (bi, b)]
    return [p for p, k in zip(pts, keep) if k]


def encode(pts):
    out, px, py = [], 0, 0
    for lon, lat in pts:
        y, x = round(lat * 1e5), round(lon * 1e5)
        for v in (y - py, x - px):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        px, py = x, y
    return "".join(out)


def stop_offsets(shape, stops):
    """各站投影到線形上的里程（公尺），並保持遞增以處理繞行、折返路段。"""
    m = [xy(p) for p in shape]
    cum = [0.0]
    for a, b in zip(m, m[1:]):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1]
    offs, prev = [], 0.0
    for s in stops:
        px, py = xy(s)
        cands = []
        for i in range(len(m) - 1):
            ax, ay = m[i]
            bx, by = m[i + 1]
            dx, dy = bx - ax, by - ay
            L = dx * dx + dy * dy
            t = 0 if L == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L))
            o = cum[i] + t * math.sqrt(L)
            if o >= prev - 1:
                cands.append((math.hypot(px - ax - t * dx, py - ay - t * dy), o))
        if not cands:
            offs.append(prev)
            continue
        dmin = min(c[0] for c in cands)
        # 距離差不多時取里程最前面的，避免在折返路段跳到回程
        o = min(c[1] for c in cands if c[0] <= dmin + 25)
        prev = max(prev, o)
        offs.append(prev)
    return offs, total


def hm(s):
    h, m = s.split(":")[:2]
    return int(h) * 60 + int(m)


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def departures(sched):
    """回傳 (平日發車分鐘, 假日發車分鐘, 班距時段)。班距時段：[平日?, 假日?, 起, 迄, 最短, 最長]。"""
    wk, we, hw = set(), set(), []
    for t in sched.get("Timetables") or []:
        st = t.get("StopTimes") or []
        if not st:
            continue
        first = min(st, key=lambda x: x.get("StopSequence", 0))
        v = hm(first.get("DepartureTime") or first.get("ArrivalTime"))
        d = t["ServiceDay"]
        if any(d.get(k) for k in WEEKDAYS):
            wk.add(v)
        if d.get("Saturday") or d.get("Sunday"):
            we.add(v)
    for f in sched.get("Frequencys") or []:
        a, b = hm(f["StartTime"]), hm(f["EndTime"])
        if b <= a:
            b += 1440
        d = f["ServiceDay"]
        hw.append([int(any(d.get(k) for k in WEEKDAYS)), int(bool(d.get("Saturday") or d.get("Sunday"))),
                   a, b, f["MinHeadwayMins"], f["MaxHeadwayMins"]])
    # TDX 有時同一時段重複列出好幾次
    hw = [list(x) for x in {tuple(x) for x in hw}]
    return sorted(wk), sorted(we), sorted(hw, key=lambda x: (-x[0], -x[1], x[2]))


def natural(name):
    # 數字開頭的路線在前，同一段先比數字再比文字
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", name)]


def main():
    routes = load("Route")
    sor = {(s["SubRouteUID"], s["Direction"]): s for s in load("StopOfRoute")}
    shapes = {(s.get("SubRouteUID", s["RouteUID"]), s.get("Direction", 0)): s for s in load("Shape")}
    scheds = {(s["SubRouteUID"], s["Direction"]): s for s in load("Schedule")}
    calib = json.loads(CALIB.read_text()) if CALIB.exists() else None

    stops, stop_ix = [], {}
    out = []
    for r in sorted(routes, key=lambda r: natural(r["RouteName"]["Zh_tw"])):
        uid = r["RouteUID"]
        dirs = []
        for d in (0, 1):
            s = sor.get((uid, d))
            if not s or not s["Stops"]:
                continue
            seq = sorted(s["Stops"], key=lambda x: x["StopSequence"])
            pts = [(x["StopPosition"]["PositionLon"], x["StopPosition"]["PositionLat"]) for x in seq]
            sh = shapes.get((uid, d))
            shape = simplify(parse_wkt(sh["Geometry"]), SIMPLIFY_M) if sh else pts
            if len(shape) < 2:
                shape = pts
            offs, total = stop_offsets(shape, pts)
            ks = [round(factor(b, f"{uid}:{d}"), 3) for b in calib["bands"]] if calib else None
            tt, ids = [0], []
            for i, x in enumerate(seq):
                key = x["StopUID"]
                if key not in stop_ix:
                    stop_ix[key] = len(stops)
                    stops.append([x["StopName"]["Zh_tw"], round(pts[i][0], 5), round(pts[i][1], 5)])
                ids.append(stop_ix[key])
                if i:
                    tt.append(tt[-1] + round(SEG_BASE + SEG_PER_M * (offs[i] - offs[i - 1])))
            wk, we, hw = departures(scheds.get((uid, d), {}))
            dirs.append({
                "d": d,
                "s": ids,
                "q": [x["StopSequence"] for x in seq],
                "o": [round(o) for o in offs],
                "t": tt,
                "len": round(total),
                "p": encode(shape),
                "wk": wk,
                "we": we,
                **({"hw": hw} if hw else {}),
                **({"k": ks} if ks else {}),
            })
        if not dirs:
            continue
        out.append({
            "id": uid,
            "n": r["RouteName"]["Zh_tw"],
            "from": r.get("DepartureStopNameZh", ""),
            "to": r.get("DestinationStopNameZh", ""),
            "ops": [o["OperatorName"]["Zh_tw"] for o in r.get("Operators", [])],
            "dirs": dirs,
        })

    src_time = max(r["UpdateTime"] for r in routes)
    data = {
        "built": datetime.date.today().isoformat(),
        "source": src_time[:10],
        "bands": [[b["from"], b["to"], b["name"]] for b in calib["bands"]] if calib else [],
        "calib": sorted({f for b in calib["bands"] for f in b["files"]}) if calib else [],
        "stops": stops,
        "routes": out,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    nd = sum(len(r["dirs"]) for r in out)
    print(f"{len(out)} routes, {nd} directions, {len(stops)} stops, "
          f"{sum(len(d['wk']) for r in out for d in r['dirs'])} weekday / "
          f"{sum(len(d['we']) for r in out for d in r['dirs'])} weekend departures, "
          f"{OUT.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
