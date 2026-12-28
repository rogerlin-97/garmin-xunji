"""读取训记的训练和可选体重数据，整理 Garmin 所需的动作组。

训练与体重各用独立的 API Key。这里负责本地缓存、动作映射和重量换算。
向 Garmin 提交前的配对、确认与核对由 sync.py 处理。
"""
import gzip
import json
import os
import sys
import time
import tempfile
import urllib.error
import urllib.request
from datetime import datetime

def api_key(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"请设置环境变量 {name}")
    return value


XUNJI_URL = "https://trains.xunjiapp.cn/api_trains_for_llm_v2"

BODY_URL = "https://api.xunjiapp.cn/open/body/query_gzip"

HERE = os.path.dirname(os.path.abspath(__file__))
MAPPING_FILE = os.path.join(HERE, "xunji_mapping.json")
CACHE_DIR = os.path.join(HERE, ".local", "xunji_cache")
BODY_CACHE = os.path.join(HERE, ".local", "xunji_body.json")

DEFAULT_SET_SECONDS = 45


def save_cache(path, payload):
    """多次读请求并发时也只替换完整文件，文件权限 0600。"""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(f.name, path)


# ---------- 训记读取 ----------

def read_xunji(datestr, full=True):
    if datetime.strptime(datestr, "%Y-%m-%d").date().isoformat() != datestr:
        raise ValueError("需要 YYYY-MM-DD 日期")
    body = json.dumps({
        "schema_version": "train_open_api_v2",
        "datestr": datestr,
        "include_full_data": full,
    }).encode("utf-8")

    req = urllib.request.Request(
        XUNJI_URL, data=body,
        headers={
            "Authorization": f"Bearer {api_key('XUNJI_KEY')}",
            "Content-Type": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    raw = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                print("  训记限流（429），20 秒后重试", file=sys.stderr)
                time.sleep(20)
                continue
            raise
    if raw is None:
        sys.exit("训记训练接口：重试 3 次仍失败")
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))

    if data.get("success") is False:
        sys.exit("训记训练接口返回失败，请核对授权和频率")
    trains = (data.get("res") or {}).get("trains")
    if not isinstance(trains, list) or any(not isinstance(t, dict) or
            t.get("datestr", datestr) != datestr for t in trains):
        raise ValueError("训记响应格式或日期异常，已保留缓存")
    if full:
        cache_write(datestr, trains)
    return trains


def cache_write(datestr, trains):
    """按天落盘，给个人看板读；写失败不影响主流程。"""
    try:
        path = os.path.join(CACHE_DIR, f"{datestr}.json")
        save_cache(path, {"date": datestr, "saved_at": datetime.now().isoformat(timespec="seconds"), "trains": trains})
    except OSError as e:  # noqa: BLE001
        print(f"  ⚠️ 缓存写入失败：{e}", file=sys.stderr)


def read_body(days=120):
    """读训记身体数据（默认体重），返回按日期倒序的记录并落盘。"""
    from datetime import date, timedelta

    end = date.today()
    start = end - timedelta(days=days)
    payload = {
        "schema_version": "body_open_api_v1",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "types": ["weight"],
        "include_latest": True,
        "include_records": True,
        "limit": 500,
    }
    req = urllib.request.Request(
        BODY_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key('XUNJI_BODY_KEY')}",
            "Content-Type": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    raw = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                print("  训记限流（429），20 秒后重试", file=sys.stderr)
                time.sleep(20)
                continue
            raise
    if raw is None:
        sys.exit("训记身体数据接口：重试 3 次仍失败")
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    data = json.loads(raw.decode("utf-8"))
    if data.get("success") is False:
        sys.exit("训记身体数据接口返回失败，请核对授权和频率")

    records = (data.get("res") or {}).get("records")
    if not isinstance(records, list):
        raise ValueError("体重响应异常，已保留缓存")
    records = [
        {"date": r.get("datestr"), "type": r.get("type"), "value": r.get("value"), "unit": r.get("unit")}
        for r in records
        if r.get("datestr") and r.get("type") == "weight" and r.get("value") is not None
    ]
    try:
        save_cache(BODY_CACHE, {"saved_at": datetime.now().isoformat(timespec="seconds"), "records": records})
    except OSError as e:  # noqa: BLE001
        print(f"  ⚠️ 体重缓存写入失败：{e}", file=sys.stderr)
    return records


def load_mapping():
    with open(MAPPING_FILE, encoding="utf-8") as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


# ---------- 展开已完成的超级组并转换为 Garmin 格式 ----------

def training_movements(train):
    """训记按整轮勾选超级组。仅展开已核实的自重组合，其他复杂组保留复核标记。"""
    for move in train.get("movements") or []:
        rounds = move.get("sets") or []
        if move.get("name") != "山羊挺身+平板蝴蝶收腹" or not rounds:
            yield move
            continue
        completed = [r for r in rounds if r.get("done") is True]
        if not all(not r.get("dropSets") and
                   [i.get("name") for i in r.get("items") or []] == ["山羊挺身", "平板蝴蝶收腹"]
                   and all((i.get("set") or {}).get("weight") in (None, "", 0, "0")
                           and str(i["set"].get("reps", "")).isdigit() and not i["set"].get("dropSets")
                           for i in r["items"]) for r in completed):
            yield move
            continue
        for r in completed:
            for item in r["items"]:
                yield dict(move, name=item["name"], sets=[dict(item["set"], done=True)])


def build_payload(trains, mapping, activity_id):
    """返回 (exerciseSets, 未映射动作列表)"""
    out = []
    unmapped = []

    for t in trains:
        for m in training_movements(t):
            cn = (m.get("name") or "").strip()
            entry = mapping.get(cn)
            sets = [s for s in (m.get("sets") or []) if s.get("done") is True]
            if not sets:
                continue
            if entry is None:
                unmapped.append(cn)
                continue

            cat = entry["category"]
            name = entry.get("exercise")

            # 重量倍数：优先用训记自己的 singleSide 标记（True=单边记录，Garmin 要总重）
            # 该字段为 None 时说明是总重记录；仍为 None 才回退到映射表的 mult
            if m.get("singleSide") is True:
                mult = 2.0
            elif m.get("singleSide") is False or m.get("singleSide") is None:
                mult = 1.0
            else:
                mult = float(entry.get("mult", 1))

            rest = int(m.get("restTime") or 60)

            for s in sets:
                w = s.get("weight")
                reps = s.get("reps")

                # 重量：训记字符串 → float；空/0 → 自重(-1)
                kg = None
                if w not in (None, "", "0", 0):
                    try:
                        kg = float(w) * mult
                    except (TypeError, ValueError):
                        kg = None

                rep = None
                if reps not in (None, ""):
                    try:
                        rep = int(float(reps))
                    except (TypeError, ValueError):
                        rep = None

                out.append({
                    "setType": "ACTIVE",
                    "exercises": [{
                        "category": cat,
                        "name": None if name == cat else name,
                        "probability": 100,
                    }],
                    "repetitionCount": rep,
                    "weight": -1 if kg is None else round(kg * 1000),  # 克
                    "duration": DEFAULT_SET_SECONDS,
                })
                out.append({
                    "setType": "REST",
                    "exercises": [],
                    "repetitionCount": None,
                    "weight": -1,
                    "duration": rest,
                })

    # 末尾多余的 REST 去掉
    if out and out[-1]["setType"] == "REST":
        out.pop()

    return out, unmapped


def preview(sets, unmapped):
    active = [s for s in sets if s["setType"] == "ACTIVE"]
    rest = [s for s in sets if s["setType"] == "REST"]
    total_kg = sum(
        s["weight"] * (s["repetitionCount"] or 0)
        for s in active if s["weight"] > 0
    ) / 1000

    print(f"\n  将写入 {len(active)} 组训练 + {len(rest)} 组休息，总容量 {total_kg:g} kg（重量×次数）")
    for i, s in enumerate(active, 1):
        e = s["exercises"][0]
        w = f"{s['weight']/1000:g} kg" if s["weight"] > 0 else "自重"
        print(f"    {i:02d}. {e['name'] or e['category']:<28} {s['repetitionCount'] or '-':>3} 次  {w}")

    if unmapped:
        print("\n  ⚠️ 以下动作没有映射，本次跳过（可加到 xunji_mapping.json）：")
        for u in dict.fromkeys(unmapped):
            print(f"     - {u}")
