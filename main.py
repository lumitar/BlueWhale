import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from dotenv import load_dotenv

import db
from movebank import Movebank

load_dotenv()

HOST, PORT = "127.0.0.1", 8000
STATIC = (Path(__file__).parent / "static").resolve()

_client = None


def get_client():
    global _client
    if _client is None:
        _client = Movebank()
    return _client


def render_index():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    key = quote(os.getenv("GOOGLE_MAPS_KEY", ""))
    return html.replace("{{GOOGLE_MAPS_KEY}}", key).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def send_bytes(self, data, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_bytes(data, "application/json; charset=utf-8", status)

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)

        if url.path == "/api/families":
            return self.send_json(db.families())

        if url.path == "/api/grouped":
            return self.send_json(db.animals_grouped())

        if url.path == "/api/animals":
            family = query.get("family", [""])[0]
            return self.send_json(db.animals(family))

        if url.path == "/api/family_info":
            info = db.family_info(query.get("family", [""])[0])
            if info is None:
                return self.send_json({"error": "для этого семейства сводки нет"}, 404)
            return self.send_json(info)

        if url.path == "/api/points":
            try:
                animal_id = int(query.get("animal_id", [""])[0])
            except ValueError:
                return self.send_json({"error": "нужен animal_id"}, 400)
            result = db.points_of_animal(animal_id, get_client)
            if result is None:
                return self.send_json({"error": "вид не найден"}, 404)
            points, error = result
            return self.send_json({"points": points, "error": error})

        if url.path in ("/", "/index.html"):
            return self.send_bytes(render_index(), "text/html; charset=utf-8")

        file = (STATIC / url.path.lstrip("/")).resolve()
        if STATIC in file.parents and file.is_file():
            ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self.send_bytes(file.read_bytes(), ctype)
        else:
            self.send_error(404)


if __name__ == "__main__":
    db.init_db()
    db.backfill_animal_data()
    if not os.getenv("GOOGLE_MAPS_KEY"):
        print("Внимание: в .env не задан GOOGLE_MAPS_KEY, карта не загрузится")
    print(f"Сервер запущен: http://localhost:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()