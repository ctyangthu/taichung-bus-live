#!/usr/bin/env python3
"""檢查新建的 data/bus.json 是否合理，再決定要不要換上線。

用法：python3 tools/check_data.py 舊檔 新檔
新資料的路線、站牌或班次數比舊資料少一成以上，或有方向少於兩站，就以非零結束，
避免 TDX 回傳不完整時把網站資料蓋掉。
"""
import json, sys


def stats(path):
    d = json.load(open(path, encoding="utf-8"))
    dirs = [x for r in d["routes"] for x in r["dirs"]]
    return {
        "routes": len(d["routes"]),
        "stops": len(d["stops"]),
        "departures": sum(len(x["wk"]) + len(x["we"]) for x in dirs),
        "short": sum(1 for x in dirs if len(x["s"]) < 2),
    }


old, new = stats(sys.argv[1]), stats(sys.argv[2])
print("old", old)
print("new", new)
bad = [k for k in ("routes", "stops", "departures") if new[k] < old[k] * 0.9]
if new["short"]:
    bad.append("short")
if bad:
    sys.exit("新資料可疑，不更新：" + "、".join(bad))
print("ok")
