"""Собрать bundle.json из laws/*.md и meta.json.

Запуск из корня репозитория:
    python tools/make_bundle.py

bundle.json — единый файл, который приложение Nova Law Helper скачивает с GitHub.
"""
import json, os
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "bundle.json")

meta = json.load(open(os.path.join(ROOT, "meta.json"), encoding="utf-8"))
docs = []
for m in meta:
    fn = os.path.join(ROOT, "laws", m["file"])
    if not os.path.exists(fn):
        raise SystemExit("нет файла: " + fn)
    markdown = open(fn, encoding="utf-8").read()
    docs.append({
        "id": m["id"],
        "title": m["title"],
        "url": m["url"],
        "forum": m.get("forum"),
        "file": m["file"],
        "posts": m.get("posts", 1),
        "author": m.get("author", ""),
        "date": m.get("date", ""),
        "chars": m.get("chars", len(markdown)),
        "markdown": markdown,
    })

bundle = {
    "schema": 1,
    "repo": "https://github.com/Slayez/nova-laws",
    "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
    "count": len(docs),
    "docs": docs,
}
payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
open(OUT, "w", encoding="utf-8", newline="\n").write(payload)
print("bundle.json:", bundle["generatedAt"], "docs:", len(docs), "size:", round(len(payload.encode("utf-8")) / 1024 / 1024, 2), "MB")
