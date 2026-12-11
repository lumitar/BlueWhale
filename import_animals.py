import csv
import shutil
import sys
from pathlib import Path

import db

args = [a for a in sys.argv[1:] if not a.startswith("--")]
DRY = "--dry-run" in sys.argv
SRC = Path(args[0]) if args else Path("data/dataset_animal.csv")


def main():
    if not SRC.exists():
        sys.exit(f"Не найден файл {SRC}")

    with open(SRC, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=","))

    if not DRY:
        backup = db.DB_PATH.with_name("data.db.bak")
        shutil.copy2(db.DB_PATH, backup)
        print(f"Копия базы: {backup}")

    con = db.connect()
    have = {r[0].lower() for r in con.execute("SELECT scientific_name FROM animals")}
    next_id = (con.execute("SELECT COALESCE(MAX(id), 0) FROM animals").fetchone()[0]) + 1

    added = 0
    for r in rows:
        name = r["scientific_name"].strip()
        if name.lower() in have:
            continue
        movebank = (r.get("movebank_accepted_name") or name).strip()
        print(f"+ {next_id:>3}  {name}  ({r['redlist_category_code']}, {r['family']})")
        if not DRY:
            con.execute(
                """INSERT INTO animals (id, scientific_name, movebank_name, status,
                                        iucn_url, wikipedia_url, image_url,
                                        description, "group_Name")
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (next_id, name, movebank, r["redlist_category_code"].strip(),
                 r["iucn_url"], r.get("wikipedia_url") or "",
                 r.get("image_url") or "", r.get("description") or "",
                 r["family"]))
        next_id += 1
        added += 1

    if not DRY:
        con.commit()
    total = con.execute("SELECT COUNT(*) FROM animals").fetchone()[0]
    con.close()
    print(f"\nДобавлено: {added}. Всего видов в базе: {total if not DRY else total + added} "
          f"{'(пробный запуск, ничего не записано)' if DRY else ''}")


if __name__ == "__main__":
    main()
