import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent / "data.db"
CACHE_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS points (
    id INTEGER PRIMARY KEY,
    animal_id INTEGER NOT NULL REFERENCES animals(id),
    study_id INTEGER,
    study_name TEXT,
    individual TEXT,
    location_lat REAL NOT NULL,
    location_long REAL NOT NULL,
    observed_at TEXT,
    kind TEXT NOT NULL DEFAULT 'track'
);
CREATE INDEX IF NOT EXISTS ix_points_animal ON points (animal_id);

CREATE TABLE IF NOT EXISTS fetch_log (
    animal_id INTEGER PRIMARY KEY REFERENCES animals(id),
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS family_facts (
    family TEXT PRIMARY KEY,
    species_total INTEGER NOT NULL,
    threats_assessed INTEGER NOT NULL,
    threats_json TEXT NOT NULL,
    actions_assessed INTEGER NOT NULL,
    actions_json TEXT NOT NULL
);
"""


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    con.executescript(SCHEMA)
    con.close()


def families():
    con = connect()
    rows = con.execute('SELECT DISTINCT "group_Name" AS family FROM animals ORDER BY 1').fetchall()
    con.close()
    return [r["family"] for r in rows]


def family_info(family):
    con = connect()
    r = con.execute("SELECT * FROM family_facts WHERE family = ?", (family,)).fetchone()
    con.close()
    if r is None:
        return None
    return {
        "family": r["family"],
        "species_total": r["species_total"],
        "threats_assessed": r["threats_assessed"],
        "threats": json.loads(r["threats_json"]),
        "actions_assessed": r["actions_assessed"],
        "actions": json.loads(r["actions_json"]),
        "source": "IUCN Red List of Threatened Species, https://www.iucnredlist.org "
                  "(данные скачаны 21.11.2026)",
    }

def _json_or_none(value):
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _animal_row(r):
    d = dict(r)
    for key in ("habitat", "facts", "reasons"):
        d[key] = _json_or_none(d.get(key))
    return d

def _json_or_none(value):
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _animal_row(r):
    d = dict(r)
    for key in ("habitat", "facts", "reasons"):
        d[key] = _json_or_none(d.get(key))
    return d

def animals(family=None):
    con = connect()
    sql = '''SELECT a.id, a.scientific_name, a.status, a.iucn_url, a.wikipedia_url,
                    a.image_url, a.description, a."group_Name" AS family,
                    a.family_spec,
                    d.population, d.measures_protect, d.habitat_desc,
                    d.habitat, d.habitat_url_img, d.facts, d.reasons
             FROM animals a
             LEFT JOIN animal_desc d ON d.animal_id = a.id'''
    args = ()
    if family:
        sql += ' WHERE a."group_Name" = ?'
        args = (family,)
    rows = con.execute(sql + " ORDER BY a.scientific_name", args).fetchall()
    con.close()
    return [_animal_row(r) for r in rows]

def animals_grouped():
    con = connect()
    rows = con.execute(
        '''SELECT a.id, a.scientific_name, a.status, a.iucn_url, a.wikipedia_url,
                  a.image_url, a.description, a."group_Name" AS family,
                  a.family_spec,
                  d.population, d.measures_protect, d.habitat_desc,
                  d.habitat, d.habitat_url_img, d.facts, d.reasons
           FROM animals a
           LEFT JOIN animal_desc d ON d.animal_id = a.id
           ORDER BY a."group_Name", a.scientific_name'''
    ).fetchall()
    con.close()

    grouped = {}
    for r in rows:
        item = _animal_row(r)
        grouped.setdefault(item["family"], []).append(item)
    return grouped


def _cache_is_fresh(con, animal_id):
    row = con.execute("SELECT fetched_at FROM fetch_log WHERE animal_id = ?",
                      (animal_id,)).fetchone()
    if row is None:
        return False
    limit = datetime.now(timezone.utc) - timedelta(days=CACHE_DAYS)
    return datetime.fromisoformat(row["fetched_at"]) > limit


def _refresh_cache(con, animal_id, taxon, client):
    tracks, failed = client.tracks_for_taxon(taxon)
    with con:
        if tracks or not failed:
            con.execute("DELETE FROM points WHERE animal_id = ?", (animal_id,))
            con.executemany(
                """INSERT INTO points (animal_id, study_id, study_name, individual,
                                       location_lat, location_long, observed_at, kind)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [(animal_id, t["study_id"], t["study_name"], t["individual"],
                  t["lat"], t["lng"], t["observed_at"], t["kind"]) for t in tracks])
        if failed:
            return f"не удалось получить данные из {failed} исследований"
        con.execute("""INSERT INTO fetch_log (animal_id, fetched_at) VALUES (?, ?)
                       ON CONFLICT(animal_id) DO UPDATE SET fetched_at = excluded.fetched_at""",
                    (animal_id, datetime.now(timezone.utc).isoformat()))
    return None


def points_of_animal(animal_id, get_client):
    con = connect()
    animal = con.execute("SELECT id, movebank_name FROM animals WHERE id = ?",
                         (animal_id,)).fetchone()
    if animal is None:
        con.close()
        return None

    error = None
    if not _cache_is_fresh(con, animal_id):
        try:
            error = _refresh_cache(con, animal_id, animal["movebank_name"], get_client())
        except Exception as e:
            error = str(e)
            print(f"[db] animal {animal_id}: {e}")

    rows = con.execute(
        """SELECT study_id, study_name, kind, individual, location_lat AS lat,
                  location_long AS lng, observed_at
           FROM points WHERE animal_id = ? ORDER BY kind, individual, observed_at""",
        (animal_id,)).fetchall()
    con.close()
    return [dict(r) for r in rows], error