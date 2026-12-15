import json, os, sys
from datetime import datetime

ROOT = r"D:\ai\RP"
OUT_REPO = os.path.join(ROOT, "nova-laws", "bundle.json")
OUT_APP = os.path.join(ROOT, "law-helper", "data", "bundle.json")

COLLECTIONS = [
    ("laws", os.path.join(ROOT, "laws"), "md"),
    ("rules", os.path.join(ROOT, "rules"), "md"),
]

docs = []
missing = []
for kind, src, sub in COLLECTIONS:
    meta_path = os.path.join(src, "meta.json")
    if not os.path.exists(meta_path):
        continue
    meta = json.load(open(meta_path, encoding="utf-8"))
    for m in meta:
        fn = os.path.join(src, sub, m["file"])
        if not os.path.exists(fn):
            missing.append(m["file"])
            continue
        markdown = open(fn, encoding="utf-8").read()
        docs.append({
            "id": m["id"],
            "kind": kind,
            "section": m.get("section", ""),
            "title": m["title"],
            "url": m["url"],
            "forum": m.get("forum"),
            "file": f"{kind}/{m['file']}",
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
for path in (OUT_REPO, OUT_APP):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    open(tmp, "w", encoding="utf-8", newline="\n").write(payload)
    os.replace(tmp, path)

print("bundle:", bundle["generatedAt"], "docs:", len(docs), "size:", round(len(payload.encode("utf-8")) / 1024 / 1024, 2), "MB")
if missing:
    print("missing:", missing, file=sys.stderr)
    sys.exit(1)
