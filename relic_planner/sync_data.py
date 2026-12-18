"""Fribbels HSR Optimizer のソースから、キャラごとの採点データを抜き出して data/ に保存する。

使い方:
    git clone --depth 1 https://github.com/fribbels/hsr-optimizer /path/to/hsr-optimizer
    python3 -m relic_planner.sync_data /path/to/hsr-optimizer

遺物セットの日本語名は StarRailRes (Mar-7th/StarRailRes) から取得する。
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

DATA = Path(__file__).parent / "data"
STARRAILRES = "https://raw.githubusercontent.com/Mar-7th/StarRailRes/master/index_min/{lang}/relic_sets.json"

# Fribbels の Stats キー -> Mihomo API の affix type
STAT_KEYS = {
    "ATK": "AttackDelta", "ATK_P": "AttackAddedRatio",
    "DEF": "DefenceDelta", "DEF_P": "DefenceAddedRatio",
    "HP": "HPDelta", "HP_P": "HPAddedRatio",
    "SPD": "SpeedDelta", "CR": "CriticalChanceBase", "CD": "CriticalDamageBase",
    "EHR": "StatusProbabilityBase", "RES": "StatusResistanceBase",
    "BE": "BreakDamageAddedRatioBase", "ERR": "SPRatioBase", "OHB": "HealRatioBase",
    "Physical_DMG": "PhysicalAddedRatio", "Fire_DMG": "FireAddedRatio",
    "Ice_DMG": "IceAddedRatio", "Lightning_DMG": "ThunderAddedRatio",
    "Wind_DMG": "WindAddedRatio", "Quantum_DMG": "QuantumAddedRatio",
    "Imaginary_DMG": "ImaginaryAddedRatio",
}
PART_KEYS = {"Body": "3", "Feet": "4", "PlanarSphere": "5", "LinkRope": "6"}


def block(text, start, open_ch="{", close_ch="}"):
    """start 以降で最初の open_ch から対応する close_ch までを返す。"""
    i = text.index(open_ch, start)
    depth = 0
    for j in range(i, len(text)):
        if text[j] == open_ch:
            depth += 1
        elif text[j] == close_ch:
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
    raise ValueError("unbalanced")


def keyed(text, key, start=0, open_ch="{", close_ch="}"):
    m = re.compile(r"\b" + key + r"\s*:\s*" + re.escape(open_ch)).search(text, start)
    if not m:
        return None
    return block(text, m.start(), open_ch, close_ch)


def parse_parts(body):
    out = {}
    if body is None:
        return out
    for m in re.finditer(r"\[Parts\.(\w+)\]\s*:\s*\[([^\]]*)\]", body):
        stats = [STAT_KEYS[s] for s in re.findall(r"Stats\.(\w+)", m.group(2)) if s in STAT_KEYS]
        out[PART_KEYS[m.group(1)]] = stats
    return out


def parse_character(src, set_names):
    m = re.search(r"export const (\w+): CharacterConfig = \{\s*id: '([^']+)'", src)
    if not m:
        return None
    char_id = m.group(2)
    sm = re.search(r"const scoring = \(\): ScoringMetadata => \(", src)
    if not sm:
        return None
    scoring = block(src, sm.end() - 1, "(", ")")
    stats = {}
    for k, v in re.findall(r"\[Stats\.(\w+)\]\s*:\s*([\d.]+)", keyed(scoring, "stats") or ""):
        if k in STAT_KEYS:
            stats[STAT_KEYS[k]] = float(v)
    parts = parse_parts(keyed(scoring, "parts"))

    sim_parts, relic_sets, ornament_sets = {}, [], []
    sim = re.search(r"const simulation = \(\): SimulationMetadata => \(", src)
    if sim:
        simtext = block(src, sim.end() - 1, "(", ")")
        sim_parts = parse_parts(keyed(simtext, "parts"))
        rs = keyed(simtext, "relicSets", open_ch="[", close_ch="]") or ""
        for a, b in re.findall(r"\[Sets\.(\w+),\s*Sets\.(\w+)\]", rs):
            if a in set_names and b in set_names:
                relic_sets.append([set_names[a], set_names[b]])
        os_ = keyed(simtext, "ornamentSets", open_ch="[", close_ch="]") or ""
        ornament_sets = [set_names[s] for s in re.findall(r"Sets\.(\w+)", os_) if s in set_names]

    # 胴・靴・球・縄のメインは scoring 側を優先し、空なら simulation 側を使う
    mains = {p: (parts.get(p) or sim_parts.get(p) or []) for p in PART_KEYS.values()}
    return char_id, {
        "key": m.group(1),
        "weights": stats,
        "mains": mains,
        "relic_sets": relic_sets,
        "ornament_sets": ornament_sets,
    }


def fetch_json(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)


def main(repo):
    repo = Path(repo)
    consts = (repo / "src/lib/constants/constants.ts").read_text(encoding="utf-8")
    # Sets のキー -> 英語名
    sets_block = block(consts, consts.index("export const Sets = {") + len("export const Sets = ") - 1)
    key_to_en = {k: v.replace("\\'", "'") for k, v in re.findall(r"(\w+): '((?:[^'\\]|\\.)*)'", sets_block)}

    en = fetch_json(STARRAILRES.format(lang="en"))
    jp = fetch_json(STARRAILRES.format(lang="jp"))
    en_to_id = {v["name"].lower(): k for k, v in en.items()}
    set_names = {}
    missing = []
    for key, name in key_to_en.items():
        sid = en_to_id.get(name.lower())
        if sid:
            set_names[key] = sid
        else:
            missing.append(name)
    if missing:
        print("StarRailRes で見つからないセット:", ", ".join(missing), file=sys.stderr)

    relic_sets = {sid: {"name": jp[sid]["name"], "en": en[sid]["name"]} for sid in en}
    chars = {}
    for f in sorted((repo / "src/lib/conditionals/character").rglob("*.ts")):
        parsed = parse_character(f.read_text(encoding="utf-8"), set_names)
        if parsed:
            chars[parsed[0]] = parsed[1]

    DATA.mkdir(exist_ok=True)
    (DATA / "characters.json").write_text(json.dumps(chars, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    (DATA / "relic_sets.json").write_text(json.dumps(relic_sets, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"characters: {len(chars)}, relic sets: {len(relic_sets)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "hsr-optimizer")
