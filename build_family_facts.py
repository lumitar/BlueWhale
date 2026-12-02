import csv
import json
from collections import defaultdict
from pathlib import Path

import db

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "iucn_data"
TOP = 5

THREATS = [
    ("1", "development", "Застройка и туризм на побережьях"),
    ("2", "agriculture", "Сельское хозяйство и плантации"),
    ("2.4", "aquaculture", "Морские фермы (аквакультура)"),
    ("3.1", "oil_gas", "Добыча нефти и газа"),
    ("3.2", "mining", "Горная добыча"),
    ("3.3", "renewable", "Возобновляемая энергетика"),
    ("4", "transport", "Дороги и линии коммуникаций"),
    ("4.3", "shipping", "Судоходство и столкновения с судами"),
    ("5.1", "hunting", "Охота и браконьерство"),
    ("5.1.3", "persecution", "Преследование и уничтожение человеком"),
    ("5.3", "logging", "Вырубка лесов"),
    ("5.4", "fishing_other", "Рыболовство и промысел (прочее)"),
    ("5.4.1", "fishing_target", "Целенаправленный промысел"),
    ("5.4.2", "fishing_target", "Целенаправленный промысел"),
    ("5.4.3", "bycatch", "Случайный прилов в рыболовных сетях"),
    ("5.4.4", "bycatch", "Случайный прилов в рыболовных сетях"),
    ("5.4.5", "persecution", "Преследование и уничтожение человеком"),
    ("6.1", "recreation", "Беспокойство от отдыхающих и туристов"),
    ("6.2", "war", "Войны и военные учения"),
    ("6.3", "work", "Работы и прочая деятельность человека"),
    ("7.1", "fire", "Пожары"),
    ("7.2", "dams", "Плотины и забор воды"),
    ("7.3", "ecosystem_change", "Прочие изменения экосистем"),
    ("8", "invasive_disease", "Инвазивные виды и болезни"),
    ("9.1", "sewage", "Бытовые и городские стоки"),
    ("9.2", "oil_industrial", "Нефть и промышленные стоки"),
    ("9.3", "agri_runoff", "Стоки с полей, пестициды"),
    ("9.4", "garbage", "Мусор и пластик"),
    ("9.5", "air_pollution", "Загрязнение воздуха"),
    ("9.6", "noise", "Шумовое загрязнение"),
    ("10", "geological", "Землетрясения и цунами"),
    ("11", "climate", "Изменение климата и экстремальная погода"),
    ("12", "other", "Прочие угрозы"),
]
ACTIONS = [
    ("1.1", "protected_areas", "Охраняемые территории"),
    ("1.2", "habitat_protection", "Охрана местообитаний и ресурсов"),
    ("2.1", "area_management", "Управление территориями"),
    ("2.2", "invasive_control", "Борьба с инвазивными видами"),
    ("2.3", "restoration", "Восстановление местообитаний"),
    ("3.1", "harvest_trade", "Регулирование промысла и торговли"),
    ("3.2", "recovery", "Программы восстановления вида"),
    ("3.3", "breeding", "Реинтродукция и разведение в неволе"),
    ("3.4", "breeding", "Реинтродукция и разведение в неволе"),
    ("4.1", "education", "Образование и обучение специалистов"),
    ("4.2", "education", "Образование и обучение специалистов"),
    ("4.3", "awareness", "Информирование и просвещение населения"),
    ("5.1", "laws", "Законы и государственная политика"),
    ("5.2", "laws", "Законы и государственная политика"),
    ("5.3", "business_standards", "Стандарты и нормы для бизнеса"),
    ("5.4", "enforcement", "Контроль соблюдения законов"),
    ("6", "incentives", "Экономические стимулы и альтернативные доходы"),
]
SKIP_TIMING = {"Past, Unlikely to Return"}
SKIP_SEVERITY = {"No decline"}


def build_lookup(rules):
    return {tuple(code.split(".")): (gid, name) for code, gid, name in rules}


def classify(code, lookup):
    parts = code.strip().split(".")
    for n in range(len(parts), 0, -1):
        hit = lookup.get(tuple(parts[:n]))
        if hit:
            return hit
    return None


def read_csv(name):
    path = DATA / name
    if not path.exists():
        raise SystemExit(f"Нет файла {path}. Положите туда файлы из архива IUCN.")
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def summarize(rows, rules, family_of, skip=None):
    lookup = build_lookup(rules)
    assessed = defaultdict(set)
    groups = defaultdict(lambda: defaultdict(lambda: [None, set(), 0]))
    unknown = set()
    for r in rows:
        species = r["scientificName"]
        fam = family_of.get(species)
        if fam is None:
            unknown.add(species)
            continue
        assessed[fam].add(species)
        if skip and skip(r):
            continue
        hit = classify(r["code"], lookup)
        if hit is None:
            print(f"  [!] нет правила для кода {r['code']} ({r.get('name', '')})")
            continue
        gid, name = hit
        groups[fam][gid][0] = name
        groups[fam][gid][1].add(species)
        groups[fam][gid][2] += 1
    if unknown:
        print("  [!] нет в базе animals:", ", ".join(sorted(unknown)))
    return assessed, groups


def top_list(groups_of_family, n_assessed):
    items = [{"id": gid, "name": name, "species": len(sp), "of": n_assessed, "_mentions": cnt}
             for gid, (name, sp, cnt) in groups_of_family.items()]
    items.sort(key=lambda x: (-x["species"], -x["_mentions"], x["name"]))
    for it in items:
        del it["_mentions"]
    return items[:TOP]


def main():
    db.init_db()
    con = db.connect()
    family_of = {r["scientific_name"]: r["family"] for r in con.execute(
        'SELECT scientific_name, "group_Name" AS family FROM animals')}
    totals = defaultdict(int)
    for fam in family_of.values():
        totals[fam] += 1

    threats = read_csv("threats.csv")
    actions = read_csv("conservation_needed.csv")
    t_assessed, t_groups = summarize(
        threats, THREATS, family_of,
        skip=lambda r: r.get("timing") in SKIP_TIMING or r.get("severity") in SKIP_SEVERITY)
    a_assessed, a_groups = summarize(actions, ACTIONS, family_of)

    out = []
    for fam in sorted(totals):
        out.append({
            "family": fam,
            "species_total": totals[fam],
            "threats_assessed": len(t_assessed[fam]),
            "threats": top_list(t_groups[fam], len(t_assessed[fam])),
            "actions_assessed": len(a_assessed[fam]),
            "actions": top_list(a_groups[fam], len(a_assessed[fam])),
        })

    with con:
        con.execute("DELETE FROM family_facts")
        con.executemany(
            "INSERT INTO family_facts (family, species_total, threats_assessed, threats_json,"
            " actions_assessed, actions_json) VALUES (?, ?, ?, ?, ?, ?)",
            [(o["family"], o["species_total"], o["threats_assessed"],
              json.dumps(o["threats"], ensure_ascii=False),
              o["actions_assessed"], json.dumps(o["actions"], ensure_ascii=False)) for o in out])
    con.close()

    with open(ROOT / "data" / "family_facts.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["семейство", "тип", "название", "видов с этим", "из видов с данными"])
        for o in out:
            for t in o["threats"]:
                w.writerow([o["family"], "угроза", t["name"], t["species"], t["of"]])
            for a in o["actions"]:
                w.writerow([o["family"], "мера", a["name"], a["species"], a["of"]])

    for o in out:
        print(f"\n== {o['family']} (видов: {o['species_total']}, "
              f"с данными об угрозах: {o['threats_assessed']}, о мерах: {o['actions_assessed']})")
        for t in o["threats"]:
            print(f"   угроза: {t['name']} — {t['species']} из {t['of']}")
        for a in o["actions"]:
            print(f"   мера:   {a['name']} — {a['species']} из {a['of']}")
    print("\nГотово: таблица family_facts обновлена, файл data/family_facts.csv создан")


if __name__ == "__main__":
    main()