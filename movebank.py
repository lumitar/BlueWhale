import concurrent.futures
import csv
import hashlib
import io
import os
import threading
import time

import requests
from dotenv import load_dotenv

load_dotenv()

BASE = "https://www.movebank.org/movebank/service/direct-read"
GPS_SENSOR_ID = 653
LOCATION_SENSORS = ("gps", "argos-doppler-shift")
STUDIES_TTL = 24 * 60 * 60
MIN_INTERVAL = 1.5   
MAX_PARALLEL = 3    
MAX_RETRIES = 5


class MovebankError(Exception):
    pass


def _norm(name):
    return (name or "").strip().lower().replace(" ", "-").replace("_", "-")


class Movebank:
    def __init__(self, user=None, password=None):
        user = user or os.getenv("MOVEBANK_USER")
        password = password or os.getenv("MOVEBANK_PASSWORD")
        if not user or not password:
            raise MovebankError("В .env не заданы MOVEBANK_USER и MOVEBANK_PASSWORD")
        self._user = user
        self._password = password
        self._local = threading.local()         
        self._studies = None
        self._studies_time = 0.0
        self._sensor_map = None
        self._lock = threading.RLock()           
        self._slot_lock = threading.Lock()      
        self._next_slot = 0.0
        self._inflight = threading.Semaphore(MAX_PARALLEL)

    def _session(self):
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.auth = (self._user, self._password)
            self._local.session = s
        return s

    @staticmethod
    def _is_license(resp):
        return "accept-license" in resp.headers or \
            "text/html" in resp.headers.get("Content-Type", "")

    def _wait_for_slot(self):
        """Каждый запрос получает свой момент старта; старты разнесены на MIN_INTERVAL."""
        with self._slot_lock:
            now = time.monotonic()
            start = max(now, self._next_slot)
            self._next_slot = start + MIN_INTERVAL
        delay = start - now
        if delay > 0:
            time.sleep(delay)

    def _get(self, params):
        for attempt in range(MAX_RETRIES):
            self._wait_for_slot()
            with self._inflight:
                r = self._session().get(BASE, params=params, timeout=120)
            if r.status_code != 429:
                return r
            try:
                delay = int(r.headers.get("Retry-After", ""))
            except ValueError:
                delay = 5 * (attempt + 1)
            delay = min(delay, 60)
            print(f"[movebank] 429, пауза для всех потоков {delay} с (попытка {attempt + 1})")
            with self._slot_lock:   
                self._next_slot = max(self._next_slot, time.monotonic() + delay)
        return r

    def _read(self, **params):
        r = self._get(params)
        if r.status_code == 401:
            raise MovebankError("Movebank не принял логин или пароль")
        if self._is_license(r):
            md5 = hashlib.md5(r.content).hexdigest()
            r = self._get({**params, "license-md5": md5})
        r.raise_for_status()
        if self._is_license(r):
            raise MovebankError("Не удалось принять условия использования исследования")
        r.encoding = "utf-8"
        return list(csv.DictReader(io.StringIO(r.text)))

    def studies(self):
        with self._lock:
            if self._studies is None or time.time() - self._studies_time > STUDIES_TTL:
                self._studies = self._read(entity_type="study")
                self._studies_time = time.time()
            return self._studies

    def _studies_with_taxon(self, taxon):
        studies = self.studies()
        if studies and "taxon_ids" not in studies[0]:
            raise MovebankError("В списке исследований нет столбца taxon_ids")
        taxon = taxon.strip().lower()
        return [st for st in studies
                if taxon in [t.strip().lower() for t in (st["taxon_ids"] or "").split(",")]]

    @staticmethod
    def _download_denied(st):
        return (st.get("i_have_download_access") or "").strip().lower() == "false"

    def find_studies(self, taxon):
        return [st for st in self._studies_with_taxon(taxon) if not self._download_denied(st)]

    def approx_points(self, taxon, limit=5):
        result = []
        for st in self._studies_with_taxon(taxon):
            if not self._download_denied(st):
                continue
            try:
                lat = float(st.get("main_location_lat") or "")
                lng = float(st.get("main_location_long") or "")
            except ValueError:
                continue
            result.append({
                "study_id": int(st["id"]),
                "study_name": st.get("name") or "",
                "kind": "approx",
                "individual": None,
                "lat": lat,
                "lng": lng,
                "observed_at": None,
            })
            if len(result) >= limit:
                break
        return result

    def sensor_map(self):
        with self._lock:
            return self._sensor_map_locked()

    def _sensor_map_locked(self):
        if self._sensor_map is None:
            try:
                rows = self._read(entity_type="tag_type")
            except (requests.RequestException, MovebankError):
                return {"gps": str(GPS_SENSOR_ID)}
            m = {}
            for r in rows:
                for key in (r.get("external_id"), r.get("name")):
                    if key and r.get("id"):
                        m[_norm(key)] = r["id"]
            self._sensor_map = m or {"gps": str(GPS_SENSOR_ID)}
        return self._sensor_map

    def sensors_for_study(self, study):
        m = self.sensor_map()
        ids = []
        for t in (_norm(t) for t in (study.get("sensor_type_ids") or "").split(",")):
            if t in LOCATION_SENSORS and t in m and m[t] not in ids:
                ids.append(m[t])
        return ids or [str(GPS_SENSOR_ID)]

    def individuals(self, study_id, taxon):
        rows = self._read(entity_type="individual", study_id=study_id)
        taxon = taxon.strip().lower()
        return [r for r in rows
                if (r.get("taxon_canonical_name") or "").strip().lower() == taxon]

    def events(self, study_id, individual_id, sensor_ids, max_points=100):
        rows = self._read(
            entity_type="event",
            study_id=study_id,
            individual_id=individual_id,
            sensor_type_id=",".join(sensor_ids),
            attributes="timestamp,location_long,location_lat",
        )
        pts = [r for r in rows if r.get("location_lat") and r.get("location_long")]
        if len(pts) > max_points:
            step = -(-len(pts) // max_points)
            last = pts[-1]
            pts = pts[::step]
            if pts[-1] is not last:
                pts.append(last)
        return pts

    def _events_parallel(self, study_id, individuals, sensors, max_points):
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL) as ex:
            futures = [ex.submit(self.events, study_id, ind["id"], sensors, max_points)
                       for ind in individuals]
            return [(ind, f.result()) for ind, f in zip(individuals, futures)]

    def tracks_for_taxon(self, taxon, max_studies=2, max_individuals=3,
                         max_points=100, max_tries=8):
        result, failed = [], 0
        for st in self.find_studies(taxon)[:max_studies]:
            study_id = st["id"]
            try:
                sensors = self.sensors_for_study(st)
                candidates = self.individuals(study_id, taxon)[:max_tries]
                got = pos = 0
                while got < max_individuals and pos < len(candidates):
                    batch = candidates[pos:pos + (max_individuals - got)]
                    pos += len(batch)
                    for ind, pts in self._events_parallel(study_id, batch, sensors, max_points):
                        if not pts:
                            continue
                        got += 1
                        for p in pts:
                            result.append({
                                "study_id": int(study_id),
                                "study_name": st.get("name") or "",
                                "kind": "track",
                                "individual": ind.get("local_identifier") or ind["id"],
                                "lat": float(p["location_lat"]),
                                "lng": float(p["location_long"]),
                                "observed_at": p["timestamp"],
                            })
            except (requests.RequestException, MovebankError) as e:
                failed += 1
                print(f"[movebank] исследование {study_id}: {e}")
        if not result and not failed:
            result = self.approx_points(taxon)
        return result, failed