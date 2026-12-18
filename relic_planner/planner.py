"""UID の展示キャラの遺物を採点し、どの侵蝕トンネル / 次元界を周回すべきかを順位づける。

使い方:
    python3 -m relic_planner 802103425
    python3 -m relic_planner 802103425 --offline   # 前回取得したデータを使う
    python3 -m relic_planner 802103425 --json      # 結果を JSON で出す

採点の単位は「有効ロール」: 重み1のサブステが最大値で1回伸びると1.0。
"""
import argparse
import json
import random
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CACHE = HERE / "cache"
MIHOMO = "https://api.mihomo.me/sr_info_parsed/{uid}?lang=jp"

SLOT_NAMES = {1: "頭", 2: "手", 3: "胴", 4: "靴", 5: "次元界オーブ", 6: "連結縄"}
STAT_NAMES = {
    "HPDelta": "HP", "AttackDelta": "攻撃力", "DefenceDelta": "防御力",
    "HPAddedRatio": "HP%", "AttackAddedRatio": "攻撃力%", "DefenceAddedRatio": "防御力%",
    "SpeedDelta": "速度", "CriticalChanceBase": "会心率", "CriticalDamageBase": "会心ダメ",
    "StatusProbabilityBase": "効果命中", "StatusResistanceBase": "効果抵抗",
    "BreakDamageAddedRatioBase": "撃破特効", "SPRatioBase": "EP回復効率", "HealRatioBase": "治癒量",
    "PhysicalAddedRatio": "物理与ダメ", "FireAddedRatio": "炎与ダメ", "IceAddedRatio": "氷与ダメ",
    "ThunderAddedRatio": "雷与ダメ", "WindAddedRatio": "風与ダメ", "QuantumAddedRatio": "量子与ダメ",
    "ImaginaryAddedRatio": "虚数与ダメ",
}

# ★5サブステ1回分の値 (最低, 刻み)。最大値は 最低 + 2*刻み
SUB_ROLL = {
    "HPDelta": (33.87004, 4.233755), "AttackDelta": (16.935019, 2.116877), "DefenceDelta": (16.935019, 2.116877),
    "HPAddedRatio": (0.03456, 0.00432), "AttackAddedRatio": (0.03456, 0.00432), "DefenceAddedRatio": (0.0432, 0.0054),
    "SpeedDelta": (2.0, 0.3), "CriticalChanceBase": (0.02592, 0.00324), "CriticalDamageBase": (0.05184, 0.00648),
    "StatusProbabilityBase": (0.03456, 0.00432), "StatusResistanceBase": (0.03456, 0.00432),
    "BreakDamageAddedRatioBase": (0.05184, 0.00648),
}
# サブステの抽選の重み
SUB_WEIGHT = {
    "HPDelta": 10, "AttackDelta": 10, "DefenceDelta": 10,
    "HPAddedRatio": 10, "AttackAddedRatio": 10, "DefenceAddedRatio": 10,
    "SpeedDelta": 4, "CriticalChanceBase": 6, "CriticalDamageBase": 6,
    "StatusProbabilityBase": 8, "StatusResistanceBase": 8, "BreakDamageAddedRatioBase": 8,
}
ELEMENTS = ["PhysicalAddedRatio", "FireAddedRatio", "IceAddedRatio", "ThunderAddedRatio",
            "WindAddedRatio", "QuantumAddedRatio", "ImaginaryAddedRatio"]
# メインステータスの出現率 (データマイン値に基づく近似)
MAIN_PROB = {
    1: {"HPDelta": 1.0},
    2: {"AttackDelta": 1.0},
    3: {"HPAddedRatio": .2, "AttackAddedRatio": .2, "DefenceAddedRatio": .2, "CriticalChanceBase": .1,
        "CriticalDamageBase": .1, "HealRatioBase": .1, "StatusProbabilityBase": .1},
    4: {"HPAddedRatio": .28, "AttackAddedRatio": .30, "DefenceAddedRatio": .30, "SpeedDelta": .12},
    5: {"HPAddedRatio": .12, "AttackAddedRatio": .13, "DefenceAddedRatio": .12, **{e: .09 for e in ELEMENTS}},
    6: {"BreakDamageAddedRatioBase": .16, "SPRatioBase": .05, "HPAddedRatio": .26,
        "AttackAddedRatio": .27, "DefenceAddedRatio": .26},
}
FLAT_OF = {"HPDelta": ("HPAddedRatio", "hp"), "AttackDelta": ("AttackAddedRatio", "atk"),
           "DefenceDelta": ("DefenceAddedRatio", "def")}
DROPS_PER_RUN = 2.1  # 開拓力40で出る★5遺物の平均個数 (近似)


def load_json(name):
    return json.loads((HERE / "data" / name).read_text(encoding="utf-8"))


def fetch_profile(uid, offline=False):
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{uid}.json"
    if not offline:
        req = urllib.request.Request(MIHOMO.format(uid=uid), headers={"User-Agent": "starrail-assist/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        except Exception as e:  # 失敗時はキャッシュで続行
            if not path.exists():
                raise SystemExit(f"プロフィールを取得できませんでした: {e}")
            print(f"取得に失敗したため前回のデータを使います: {e}", file=sys.stderr)
    if not path.exists():
        raise SystemExit("前回のデータがありません。--offline を外して実行してください。")
    return json.loads(path.read_text(encoding="utf-8"))


def partner_set(set_id):
    """侵蝕トンネル / 次元界は連番の2セットが同じ場所で出る。"""
    n = int(set_id)
    return str(n + 1 if n % 2 else n - 1)


class Character:
    def __init__(self, raw, meta):
        self.raw = raw
        self.name = raw["name"]
        cid = raw["id"]
        if raw.get("enhanced") and cid + "b1" in meta:
            cid += "b1"
        self.meta = meta.get(cid) or {}
        self.known = bool(self.meta)
        base = {a["field"]: a["value"] for a in raw.get("attributes", [])}
        w = dict(self.meta.get("weights", {}))
        # 実数ステは、そのキャラの基礎値で%ステ1回分と比べた価値に換算する
        for flat, (pct, field) in FLAT_OF.items():
            if w.get(flat) and base.get(field):
                fmax = SUB_ROLL[flat][0] + 2 * SUB_ROLL[flat][1]
                pmax = SUB_ROLL[pct][0] + 2 * SUB_ROLL[pct][1]
                w[flat] = w[flat] * fmax / (pmax * base[field])
        self.weights = w
        self.relics = {r["type"]: r for r in raw.get("relics", [])}
        self.scores = {t: self.score_subs([(s["type"], s["value"]) for s in r["sub_affix"]])
                       for t, r in self.relics.items()}

    def score_subs(self, subs):
        total = 0.0
        for typ, val in subs:
            lo, st = SUB_ROLL[typ]
            total += self.weights.get(typ, 0.0) * val / (lo + 2 * st)
        return total

    def allowed_mains(self, slot):
        if slot in (1, 2):
            return None
        allowed = set(self.meta.get("mains", {}).get(str(slot), []))
        cur = self.relics.get(slot)
        if cur:
            allowed.add(cur["main_affix"]["type"])  # 今の選択も尊重する
        return allowed

    def ideal_score(self, slot):
        """正しいメインで、伸ばしたいサブに9回すべて最大値で入った場合の点。"""
        cur = self.relics.get(slot)
        main = cur["main_affix"]["type"] if cur else None
        ws = sorted((self.weights.get(t, 0.0) for t in SUB_ROLL if t != main), reverse=True)
        return ws[0] * 6 + sum(ws[1:4])


def weighted_choice(rng, items):
    total = sum(w for _, w in items)
    x = rng.random() * total
    for k, w in items:
        x -= w
        if x <= 0:
            return k
    return items[-1][0]


def roll_relic(rng, slot):
    main = weighted_choice(rng, list(MAIN_PROB[slot].items()))
    pool = [(k, w) for k, w in SUB_WEIGHT.items() if k != main]
    n_init = 4 if rng.random() < 0.2 else 3
    subs = []
    for _ in range(n_init):
        k = weighted_choice(rng, pool)
        pool = [(a, b) for a, b in pool if a != k]
        subs.append(k)
    rolls = {k: [rng.randrange(3)] for k in subs}
    upgrades = 5
    if n_init == 3:
        k = weighted_choice(rng, pool)
        rolls[k] = [rng.randrange(3)]
        upgrades = 4
    keys = list(rolls)
    for _ in range(upgrades):
        rolls[rng.choice(keys)].append(rng.randrange(3))
    subs = []
    for k, steps in rolls.items():
        lo, st = SUB_ROLL[k]
        subs.append((k, sum(lo + st * s for s in steps)))
    return main, subs


def analyze(profile, n_sim=30000, seed=1, focus=None):
    meta = load_json("characters.json")
    set_names = load_json("relic_sets.json")
    chars = [Character(c, meta) for c in profile["characters"] if c.get("relics")]
    if focus:
        chars = [c for c in chars if any(f in c.name for f in focus)]
        if not chars:
            raise SystemExit("--focus に合うキャラが展示にいません。")

    # 部位ごとの現状
    slots = []
    for ch in chars:
        for slot, r in sorted(ch.relics.items()):
            ideal = ch.ideal_score(slot)
            main = r["main_affix"]["type"]
            allowed = set(ch.meta.get("mains", {}).get(str(slot), []))
            slots.append({
                "character": ch.name, "slot": slot, "slot_name": SLOT_NAMES[slot],
                "set_id": r["set_id"], "set_name": r["set_name"],
                "main": STAT_NAMES.get(main, main),
                "main_off_meta": slot > 2 and bool(allowed) and main not in allowed,
                "score": round(ch.scores[slot], 2), "ideal": round(ideal, 2),
                "ratio": round(ch.scores[slot] / ideal, 3) if ideal else None,
            })

    # 周回場所ごとのシミュレーション
    worn = {r["set_id"] for ch in chars for r in ch.relics.values()}
    domains = sorted({tuple(sorted((s, partner_set(s)))) for s in worn})
    rng = random.Random(seed)
    results = []
    for pair in domains:
        planar = pair[0].startswith("3")
        slot_choices = (5, 6) if planar else (1, 2, 3, 4)
        total_gain, hits = 0.0, 0
        by_target = {}
        for _ in range(n_sim):
            set_id = rng.choice(pair)
            slot = rng.choice(slot_choices)
            main, subs = roll_relic(rng, slot)
            best, who = 0.0, None
            for ch in chars:
                cur = ch.relics.get(slot)
                if not cur or cur["set_id"] != set_id:
                    continue
                allowed = ch.allowed_mains(slot)
                if allowed is not None and main not in allowed:
                    continue
                gain = ch.score_subs(subs) - ch.scores[slot]
                if gain > best:
                    best, who = gain, (ch.name, slot)
            if who:
                total_gain += best
                if best >= 1.0:
                    hits += 1
                by_target[who] = by_target.get(who, 0.0) + best
        per_drop = total_gain / n_sim
        p_hit = hits / n_sim
        targets = sorted(by_target.items(), key=lambda kv: -kv[1])
        results.append({
            "sets": [{"id": s, "name": set_names.get(s, {}).get("name", s)} for s in pair],
            "kind": "次元界" if planar else "侵蝕トンネル",
            "gain_per_run": round(per_drop * DROPS_PER_RUN, 4),
            "p_upgrade_per_run": round(1 - (1 - p_hit) ** DROPS_PER_RUN, 4),
            "runs_per_upgrade": round(1 / (1 - (1 - p_hit) ** DROPS_PER_RUN), 1) if p_hit else None,
            "beneficiaries": [
                {"character": c, "slot_name": SLOT_NAMES[s], "share": round(g / total_gain, 3)}
                for (c, s), g in targets[:4]
            ] if total_gain else [],
        })
    results.sort(key=lambda r: -r["gain_per_run"])

    notes = []
    for ch in chars:
        if not ch.known:
            notes.append(f"{ch.name}: 採点データがないため重みはすべて0です。")
            continue
        recs = ch.meta.get("relic_sets", [])
        relic_ids = {r["set_id"] for t, r in ch.relics.items() if t <= 4}
        if recs and not any(set(p) & relic_ids for p in recs):
            names = "、".join(set_names.get(p[0], {}).get("name", p[0]) for p in recs[:3])
            notes.append(f"{ch.name}: 今の遺物セットは推奨に入っていません(推奨: {names})。")
        orn = ch.meta.get("ornament_sets", [])
        orn_ids = {r["set_id"] for t, r in ch.relics.items() if t >= 5}
        if orn and not (set(orn) & orn_ids):
            names = "、".join(set_names.get(s, {}).get("name", s) for s in orn[:3])
            notes.append(f"{ch.name}: 今のオーナメントは推奨に入っていません(推奨: {names})。")

    return {
        "player": {"uid": profile["player"]["uid"], "nickname": profile["player"]["nickname"]},
        "characters": [{"name": c.name, "weights": {STAT_NAMES[k]: round(v, 2) for k, v in c.weights.items() if v}}
                       for c in chars],
        "domains": results,
        "slots": sorted(slots, key=lambda s: (s["ratio"] if s["ratio"] is not None else 9)),
        "notes": notes,
    }


def print_report(res):
    p = res["player"]
    print(f"# 遺物の周回優先度  {p['nickname']} (UID {p['uid']})\n")
    print("## 周回場所の順位 (開拓力40あたりの期待改善量、単位は有効ロール)")
    for i, d in enumerate(res["domains"], 1):
        sets = " / ".join(s["name"] for s in d["sets"])
        line = f"{i}. [{d['kind']}] {sets}  期待改善 {d['gain_per_run']:.3f}"
        if d["runs_per_upgrade"]:
            line += f"  有効ロール+1以上の更新: 平均{d['runs_per_upgrade']:.0f}回に1回"
        print(line)
        for b in d["beneficiaries"]:
            print(f"     - {b['character']} の{b['slot_name']} ({b['share'] * 100:.0f}%)")
    print("\n## 伸びしろの大きい部位 (理想値に対する現在の割合が低い順、上位12)")
    for s in res["slots"][:12]:
        flag = "  ※メインが推奨外" if s["main_off_meta"] else ""
        print(f"- {s['character']} {s['slot_name']} [{s['set_name']}] メイン{s['main']}: "
              f"{s['score']:.1f} / {s['ideal']:.1f} ({s['ratio'] * 100:.0f}%){flag}")
    if res["notes"]:
        print("\n## 補足")
        for n in res["notes"]:
            print("- " + n)


def main(argv=None):
    ap = argparse.ArgumentParser(description="遺物の周回優先度を出す")
    ap.add_argument("uid")
    ap.add_argument("--offline", action="store_true", help="前回取得したデータを使う")
    ap.add_argument("--json", action="store_true", help="結果を JSON で出す")
    ap.add_argument("--focus", nargs="+", metavar="名前", help="このキャラだけで計算する (名前の一部でよい)")
    ap.add_argument("--sims", type=int, default=30000, help="周回場所ごとの試行回数")
    args = ap.parse_args(argv)
    res = analyze(fetch_profile(args.uid, args.offline), n_sim=args.sims, focus=args.focus)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print_report(res)


if __name__ == "__main__":
    main()
