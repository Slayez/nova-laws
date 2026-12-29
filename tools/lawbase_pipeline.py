"""Transactional forum snapshot updater. Never publishes a partial crawl.

Use --verify-existing for offline audit; only --refresh performs network requests.
The launcher refreshes browser session separately. This code never reads browser profiles.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, os, re, shutil, sqlite3, sys, tempfile, time, uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parents[2]
NOVA = "forum.nova-rp.com"
RMRP = "forum.rmrp.ru"
# Historical complete snapshot floors. Prior manifest IDs are also required.
COLLECTIONS = {
    "horizon-laws": ("laws", NOVA, {"1478":35, "1479":2}, "", "laws"),
    "nova-rules": ("rules", NOVA, {"893":1,"895":3,"896":5,"1135":3,"1242":6,"1243":21}, "", "rules"),
    "mirage-laws": ("laws", NOVA, {"929":28}, "nova-mirage", "laws"),
    "newera-laws": ("laws", NOVA, {"1320":33}, "nova-newera", "laws"),
    "rmrp-laws": ("laws", RMRP, {"laws":31}, "rmrp", "laws"),
    "rmrp-rules": ("rules", RMRP, {"obschie-pravila-proekta.308":16,"pravila-kriminalnyx-organizacij.309":5,"pravila-gosudarstvennyx-organizacij.310":6}, "rmrp", "rules"),
}
SECTION_NAMES = {"893":"Правила проекта","895":"Правила для государственных структур","896":"Правила для криминальных организаций","1135":"Правила неофициальных организаций","1242":"Общие правила","1243":"Общие правила мероприятий","obschie-pravila-proekta.308":"Общие правила проекта","pravila-kriminalnyx-organizacij.309":"Правила криминальных организаций","pravila-gosudarstvennyx-organizacij.310":"Правила государственных организаций"}
PROJECTS = {"nova-sa":("horizon-laws","nova-rules"),"nova-mirage":("mirage-laws","nova-rules"),"nova-newera":("newera-laws","nova-rules"),"rmrp":("rmrp-laws","rmrp-rules")}
MAX_PAGES = 1000

def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
def json_bytes(value, pretty=False):
    return json.dumps(value, ensure_ascii=False, indent=2 if pretty else None, separators=None if pretty else (",",":")).encode("utf-8")
def sha(data):
    return hashlib.sha256(data).hexdigest()
def text_sha(text):
    return sha(text.encode("utf-8"))
def norm_forum(f):
    return str(f).replace("pravila-gosudarstvennyx.organizacij.310","pravila-gosudarstvennyx-organizacij.310")
def thread_id(url):
    m=re.search(r"/threads/(?:[^/?#]+\.)?(\d+)(?:/|$)",urlparse(url).path)
    return m.group(1) if m else None
def forum_id(url):
    m=re.search(r"/forums/([^/]+)",urlparse(url).path)
    return norm_forum(m.group(1)) if m else None
def canonical_forum(f):
    f=norm_forum(f)
    return f.rsplit(".",1)[-1] if "." in f else f
def safe_filename(tid,title):
    # Avoid Windows reserved characters, trailing dots/spaces and path components.
    name=re.sub(r'[\\/:*?"<>|\r\n\t]+'," ",f"{tid} - {title}")
    name=re.sub(r"\s+"," ",name).strip()[:120].rstrip(". ")
    return name+".md"
def title_clean(title):
    t=re.sub(r"\s+"," ",title or "").strip()
    for _ in range(3):
        n=re.sub(r"^(?:ЗАКОНОДАТЕЛЬСТВО|ВАЖНО|Интересно|ЗАКРЕПЛЕНО|NEW|Закрыто|Архив|Устарело)(?:\s*[-–—:]\s*|\s+)","",t,flags=re.I).strip()
        if n==t: break
        t=n
    return t
def collection_paths(root,key):
    _,_,_,prefix,kind=COLLECTIONS[key]
    repo=Path(root)/"nova-laws"
    if prefix:
        base=repo/prefix/kind
        return base/"meta.json",base/"md"
    if key=="horizon-laws":
        return repo/"meta.json",repo/"laws"
    return repo/"rules"/"meta.json",repo/"rules"
def bundle_paths(root,project):
    prefix="" if project=="nova-sa" else project
    return (Path(root)/"nova-laws"/prefix/"bundle.json",Path(root)/"law-helper"/"data"/prefix/"bundle.json")

def validate_document(meta, markdown, key, strict_chars=True):
    kind,host,forums,_,_=COLLECTIONS[key]
    tid=str(meta.get("id","")); name=meta.get("file",""); title=meta.get("title","")
    url=meta.get("url",""); parsed=urlparse(url)
    if not tid.isdigit() or not title.strip() or "/" in name or "\\" in name or not name.startswith(tid+" - ") or not name.endswith(".md"):
        raise ValueError(f"{key}: invalid id/file/title {tid}")
    if parsed.scheme!="https" or parsed.hostname!=host or thread_id(url)!=tid or norm_forum(meta.get("forum","")) not in forums:
        raise ValueError(f"{key}: foreign thread/forum {tid}")
    if not isinstance(markdown,str) or not markdown.startswith("# "+title+"\n") or f"- Источник: {url}\n" not in markdown[:2000]:
        raise ValueError(f"{key}: mismatched Markdown header {tid}")
    n=meta.get("posts")
    header=re.search(r"(?m)^- Постов:\s*(\d+)\s*$",markdown[:2000])
    if type(n) is not int or n<1 or not header or int(header.group(1))!=n:
        raise ValueError(f"{key}: invalid posts/header {tid}")
    # Generated post delimiters: first author, then ## Пост N. Each later post must be present.
    actual=[int(x) for x in re.findall(r"(?m)^## Пост (\d+) — ",markdown)]
    if actual!=list(range(2,n+1)):
        raise ValueError(f"{key}: missing/duplicated post headings {tid}")
    divider=markdown.find("\n---\n")
    if divider<0 or len(markdown[divider+5:].strip())<30:
        raise ValueError(f"{key}: empty/truncated body {tid}")
    if strict_chars and meta.get("chars")!=len(markdown):
        raise ValueError(f"{key}: character count mismatch {tid}")

def validate_collection(items,key,prior=None,allow_removed=(),strict_chars=True):
    if not items: raise ValueError(f"{key}: empty collection")
    ids=set();files=set();counts=collections.Counter()
    prior_by_id={str(x["id"]):x for x in (prior or [])}
    for meta,md in items:
        validate_document(meta,md,key,strict_chars)
        tid=str(meta["id"]); filename=meta["file"].casefold()
        if tid in ids or filename in files: raise ValueError(f"{key}: duplicate id/file {tid}")
        if tid in prior_by_id and norm_forum(prior_by_id[tid]["forum"])!=norm_forum(meta["forum"]):
            raise ValueError(f"{key}: previous document {tid} changed forum; verify before publication")
        ids.add(tid);files.add(filename);counts[norm_forum(meta["forum"])]+=1
    permitted=set(allow_removed)
    if permitted & ids:
        raise ValueError(f"{key}: listed removal still present {sorted(permitted & ids)}")
    for forum,min_count in COLLECTIONS[key][2].items():
        removed=sum(1 for x in (prior or []) if norm_forum(x["forum"])==forum and str(x["id"]) in permitted and str(x["id"]) not in ids)
        if counts[forum]<max(1,min_count-removed):
            raise ValueError(f"{key}: forum {forum} only {counts[forum]}, expected at least {max(1,min_count-removed)}")
    missing={str(x["id"]) for x in (prior or [])}-ids-permitted
    if missing: raise ValueError(f"{key}: missing previous thread IDs {sorted(missing)} (verify official deletion before allow-removed)")
    return counts

def load_collection(root,key,strict_chars=True):
    meta_path,md_dir=collection_paths(root,key)
    meta=read_json(meta_path)
    items=[]
    for m in meta:
        fn=m.get("file","")
        if not fn or "/" in fn or "\\" in fn or (md_dir/fn).resolve().parent!=md_dir.resolve(): raise ValueError(f"{key}: invalid manifest path")
        items.append((m,(md_dir/fn).read_text(encoding="utf-8")))
    validate_collection(items,key,strict_chars=strict_chars)
    return items

def make_document(meta,md,key):
    kind=COLLECTIONS[key][0]
    return {"id":str(meta["id"]),"kind":kind,"section":meta.get("section",""),"title":meta["title"],"url":meta["url"],"forum":norm_forum(meta["forum"]),"file":f"{kind}/{meta['file']}","posts":meta["posts"],"author":meta.get("author",""),"date":meta.get("date",""),"chars":len(md),"markdown":md}

def make_bundles(collections_by_key,generated_at,removed=None):
    bundles={}
    for project,keys in PROJECTS.items():
        docs=[];manifest=[]
        for key in keys:
            items=collections_by_key[key]
            counts=validate_collection(items,key,allow_removed=(removed or {}).get(key,[]))
            for m,md in items:
                doc=make_document(m,md,key); docs.append(doc)
                manifest.append({"id":doc["id"],"kind":doc["kind"],"forum":doc["forum"],"posts":doc["posts"],"chars":doc["chars"],"sha256":text_sha(md)})
        if len({d["id"] for d in docs})!=len(docs): raise ValueError(f"{project}: cross-collection duplicate IDs")
        bundles[project]={"schema":1,"project":project,"repo":"https://github.com/Slayez/nova-laws","generatedAt":generated_at,"count":len(docs),"integrity":{"version":1,"docs":manifest,"removedIds":[str(x) for k in keys for x in (removed or {}).get(k,[])]},"docs":docs}
    return bundles

def verify_existing(root):
    """Audit historical bundles without touching user files; old chars are legacy warnings."""
    snapshots={k:load_collection(root,k,strict_chars=False) for k in COLLECTIONS}
    for project,keys in PROJECTS.items():
        repo,app=bundle_paths(root,project)
        a=repo.read_bytes();b=app.read_bytes()
        if a!=b: raise ValueError(f"{project}: app and source bundles differ")
        data=json.loads(a)
        if data.get("project")!=project or data.get("count")!=len(data["docs"]): raise ValueError(f"{project}: wrong project/count")
        expected={(COLLECTIONS[k][0],str(m["id"])):(m,md) for k in keys for m,md in snapshots[k]}
        actual={(d["kind"],str(d["id"])):d for d in data["docs"]}
        if len(actual)!=len(data["docs"]) or set(actual)!=set(expected): raise ValueError(f"{project}: bundle IDs differ")
        warnings=0
        integrity=data.get("integrity")
        checks={str(x["id"]):x for x in integrity["docs"]} if integrity else {}
        if integrity and (integrity.get("version")!=1 or len(checks)!=len(actual) or len(integrity["docs"])!=len(actual)):
            raise ValueError(f"{project}: invalid integrity manifest")
        for idx,(m,md) in expected.items():
            d=actual[idx]
            if d["markdown"]!=md or d["title"]!=m["title"] or d["url"]!=m["url"] or norm_forum(d["forum"])!=norm_forum(m["forum"]) or d["posts"]!=m["posts"] or d["file"]!=f"{idx[0]}/{m['file']}": raise ValueError(f"{project}: bundle mismatch {idx}")
            warnings+=int(d["chars"]!=len(md) or m["chars"]!=len(md))
            if integrity:
                check=checks.get(str(d["id"]),{})
                if check.get("sha256")!=text_sha(md) or check.get("posts")!=d["posts"] or check.get("chars")!=len(md) or d["chars"]!=len(md) or m["chars"]!=len(md):
                    raise ValueError(f"{project}: integrity mismatch {idx}")
        print(f"{project}: {len(actual)} docs; exact byte parity; legacy chars warnings={warnings}")
    return snapshots

def get_soup(html,url,kind,expected):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,"lxml")
    canonical=soup.select_one('link[rel="canonical"]')
    actual=(canonical.get("href","") if canonical else "") or (soup.select_one('meta[property="og:url"]') or {}).get("content","")
    if not actual or urlparse(actual).hostname!=urlparse(url).hostname:
        raise ValueError(f"missing/wrong canonical source: {url}")
    if kind=="forum":
        if canonical_forum(forum_id(actual) or "")!=canonical_forum(expected):
            raise ValueError(f"wrong forum page: {url} -> {actual}")
    elif thread_id(actual)!=expected: raise ValueError(f"wrong thread page: {url} -> {actual}")
    return soup

def next_page(soup,url):
    tag=soup.select_one("a.pageNav-jump--next, a.pageNavSimple-el--next")
    if not tag: return None
    dest=urljoin(url,tag.get("href",""))
    if not tag.get("href") or urlparse(dest).hostname!=urlparse(url).hostname:
        raise ValueError(f"invalid next page: {url}")
    return dest

def page_numbers(soup):
    values=[]
    for tag in soup.select(".pageNav a, .pageNavSimple a"):
        m=re.search(r"/page-(\d+)(?:[/?#]|$)",tag.get("href",""))
        if m: values.append(int(m.group(1)))
    return max(values,default=1)

def read_replies(item):
    for el in item.select(".structItem-cell--meta dl"):
        label=el.select_one("dt"); value=el.select_one("dd")
        if label and value and label.get_text(" ",strip=True).casefold() in ("ответы","replies","ответов"):
            txt=re.sub(r"[\s,]","",value.get_text(" ",strip=True))
            if txt.isdigit(): return int(txt)+1
    raise ValueError("listing lacks exact reply count")

def collect_forum(fetch,host,forum):
    first=f"https://{host}/forums/{forum}/"
    url=first; visited=set(); found={}; highest=1
    for current in range(1,MAX_PAGES+1):
        if url in visited: raise ValueError(f"repeated listing URL: {url}")
        visited.add(url); soup=get_soup(fetch(url),url,"forum",forum)
        highest=max(highest,page_numbers(soup))
        items=soup.select(".structItem--thread")
        if not items: raise ValueError(f"empty listing page: {url}")
        added=0
        for item in items:
            a=item.select_one(".structItem-title a[href*='/threads/']")
            if not a: raise ValueError(f"listing item without thread link: {url}")
            link=urljoin(url,a.get("href","")); tid=thread_id(link)
            if not tid or urlparse(link).hostname!=host: raise ValueError(f"invalid listed thread: {link}")
            posts=read_replies(item)
            title=title_clean(a.get_text(" ",strip=True))
            if not title: raise ValueError(f"empty listed title: {tid}")
            if tid in found:
                if found[tid]["posts"]!=posts: raise ValueError(f"reply count changed while collecting {tid}")
            else:
                added+=1; found[tid]={"id":tid,"title":title,"forum":forum,"url":f"https://{host}/threads/{tid}/","href":link,"posts":posts}
        if added==0: raise ValueError(f"duplicate listing page: {url}")
        following=next_page(soup,url)
        if not following and current<highest:
            following=first+f"page-{current+1}"
        if not following: return list(found.values())
        if canonical_forum(forum_id(following) or "")!=canonical_forum(forum): raise ValueError("next page crossed forum")
        url=following
    raise ValueError(f"too many listing pages: {forum}")

def convert_post(body,url):
    from markdownify import markdownify
    # Keep meaningful image and attachment addresses; normalize relative/lazy URLs.
    for unwanted in body.select("script,style"): unwanted.decompose()
    image_refs=[]
    for image in body.select("img"):
        source=image.get("data-src") or image.get("data-url") or image.get("src") or ""
        if not source or source.startswith("data:"):
            source=image.get("src") or ""
        if not source or source.startswith("data:"):
            if "smilie" in " ".join(image.get("class",[])).lower(): continue
            raise ValueError(f"picture without usable source in {url}")
        absolute=urljoin(url,source)
        if urlparse(absolute).scheme not in ("http","https"): raise ValueError(f"unsupported picture URL in {url}")
        image["src"]=absolute
        if absolute not in image_refs: image_refs.append(absolute)
    for link in body.select("a[href]"):
        if not link["href"].startswith("#"): link["href"]=urljoin(url,link["href"])
    text=markdownify(str(body),heading_style="ATX",bullets="-",strip=["script","style"])
    text=re.sub(r'\{\s*"lightbox[\s\S]*?\n\}\n?', "",text)
    text=re.sub("[\u200b\u200c\ufeff]","",text)
    text=re.sub(r"\n{3,}","\n\n",text).strip()
    # markdownify can suppress images embedded in headings. Preserve references.
    missing=[s for s in image_refs if s not in text]
    if missing: text+="\n\n"+"\n".join(f"![Изображение]({s})" for s in missing)
    if not text.strip(): raise ValueError(f"empty post body in {url}")
    return text

def fetch_thread(fetch,thread,kind):
    tid=thread["id"]; url=thread["href"] or thread["url"]; first_url=url
    visited=set(); posts=[]; post_ids=set(); title=""; highest=1
    for current in range(1,MAX_PAGES+1):
        if url in visited: raise ValueError(f"repeat thread page {url}")
        visited.add(url)
        soup=get_soup(fetch(url),url,"thread",tid)
        h=soup.select_one("h1.p-title-value")
        page_title=title_clean(h.get_text(" ",strip=True)) if h else ""
        if not page_title: raise ValueError(f"missing thread title {tid}")
        if not title: title=page_title
        if title!=page_title: raise ValueError(f"thread title changed while crawling {tid}")
        highest=max(highest,page_numbers(soup))
        messages=soup.select("article.message")
        if not messages: raise ValueError(f"empty thread page {tid}")
        for article in messages:
            body=article.select_one(".message-body .bbWrapper")
            pid=article.get("data-content","") or article.get("id","")
            date_node=article.select_one("time")
            if not body or not pid or pid in post_ids or not date_node or not date_node.get("datetime"): raise ValueError(f"missing/duplicate post {tid} {pid}")
            post_ids.add(pid)
            author=article.get("data-author","")
            if not author: raise ValueError(f"missing author in {tid}")
            posts.append({"author":author,"date":date_node["datetime"],"text":convert_post(body,url)})
        following=next_page(soup,url)
        if not following and current<highest: following=first_url.rstrip("/")+"/"+f"page-{current+1}"
        if not following: break
        if thread_id(following)!=tid: raise ValueError(f"next page crossed thread {tid}")
        url=following
    else: raise ValueError(f"too many thread pages {tid}")
    if len(posts)!=thread["posts"]: raise ValueError(f"thread {tid}: collected {len(posts)} posts, listing expected {thread['posts']}")
    # Canonical ID link is stable independent of title.
    source=thread["url"]
    meta={"id":tid,"title":title,"url":source,"forum":thread["forum"],"file":safe_filename(tid,title),"posts":len(posts),"author":posts[0]["author"],"date":posts[0]["date"]}
    if kind=="rules": meta.update(section=SECTION_NAMES.get(thread["forum"],""),kind="rules")
    lines=["# "+title,"",f"- Источник: {source}",f"- Автор: {meta['author']}",f"- Дата: {meta['date']}",f"- Постов: {len(posts)}","","---",""]
    for i,p in enumerate(posts,1):
        lines.extend([(f"## Пост {i} — " if i>1 else "## ")+f"{p['author']} ({p['date']})","",p["text"],""])
    md="\n".join(lines)
    meta["chars"]=len(md)
    return (meta,md)

def collect_snapshot(root,fetch_factory,allow_removed=None):
    result={}; removed=allow_removed or {}
    for key,(kind,host,forums,_,_) in COLLECTIONS.items():
        meta_path,_=collection_paths(root,key)
        prior_items=load_collection(root,key,strict_chars=False)
        prior=[m for m,md in prior_items]
        previous={str(m["id"]):(m,md) for m,md in prior_items}
        fetch=fetch_factory(host)
        listed={}
        for forum in forums:
            group=collect_forum(fetch,host,forum)
            for thread in group:
                if thread["id"] in listed: raise ValueError(f"{key}: duplicate cross-forum thread {thread['id']}")
                listed[thread["id"]]=thread
        missing={str(m["id"]) for m in prior}-set(listed)-set(removed.get(key,[]))
        if missing: raise ValueError(f"{key}: incomplete listing, missing {sorted(missing)}")
        items=[]
        for thread in listed.values():
            print(f"{key} {thread['id']} {thread['title'][:50]}",flush=True)
            item=fetch_thread(fetch,thread,kind)
            old=previous.get(thread["id"])
            if old and (item[0]["posts"]<old[0]["posts"] or (len(old[1])>2000 and len(item[1])<len(old[1])*0.45)):
                raise ValueError(f"{key}: suspicious reduction in {thread['id']}, compare source before updating")
            items.append(item)
        validate_collection(items,key,prior,removed.get(key,[]))
        result[key]=items
    return result

def network_factory(root):
    import requests
    sys.path.insert(0,str(Path(root)/"tools"))
    from ua import UA
    # Read exported cookies only during explicit future refresh, never for offline validation.
    credentials=read_json(Path(root)/"tools"/"cookies.json")
    cache={}
    def factory(host):
        if host in cache: return cache[host]
        session=requests.Session()
        for c in credentials:
            domain=str(c.get("domain","")).lstrip(".")
            if domain and (host==domain or host.endswith("."+domain)):
                session.cookies.set(c["name"],c["value"],domain=c.get("domain"),path=c.get("path") or "/")
        session.headers.update({"User-Agent":UA,"Accept":"text/html,application/xhtml+xml","Accept-Language":"ru-RU,ru;q=0.9,en-US;q=0.8"})
        def fetch(url):
            if urlparse(url).hostname!=host: raise ValueError("cross-host request refused")
            for i in range(4):
                try:
                    res=session.get(url,timeout=45)
                    if res.status_code==200 and urlparse(res.url).hostname==host:
                        time.sleep(.25)
                        return res.text
                    if res.status_code in (404,410): break
                except requests.RequestException: pass
                time.sleep(2+i*3)
            raise RuntimeError(f"cannot fetch complete page: {url}")
        cache[host]=fetch
        return fetch
    return factory

def build_index(items):
    groups=collections.defaultdict(list)
    for m,md in items: groups[str(m["forum"])].append(m)
    lines=["# Законодательная база — Nova RP (Horizon)","",f"Всего документов: {len(items)}.",""]
    for forum,ms in groups.items():
        lines.extend([f"## Форум {forum}","","| # | Документ | Автор | Дата | Постов | Локальный файл |","|---|---|---|---|---|---|"])
        for i,m in enumerate(sorted(ms,key=lambda x:x["title"].casefold()),1):
            title=m["title"].replace("|","\\|")
            lines.append(f"| {i} | [{title}]({m['url']}) | {m['author']} | {m['date'][:10]} | {m['posts']} | `{m['file']}` |")
        lines.append("")
    return "\n".join(lines)

def build_sqlite(items,temp_dir):
    db=Path(temp_dir)/"laws.db"
    con=sqlite3.connect(db)
    try:
        con.execute("CREATE VIRTUAL TABLE laws USING fts5(tid UNINDEXED,title,body,tokenize='unicode61 remove_diacritics 2')")
        con.execute("CREATE TABLE info(tid TEXT PRIMARY KEY,title TEXT,url TEXT,file TEXT,posts INT,author TEXT,date TEXT,chars INT)")
        for m,md in items:
            con.execute("INSERT INTO laws(tid,title,body) VALUES(?,?,?)",(m["id"],m["title"],md.split("\n---\n",1)[-1]))
            con.execute("INSERT INTO info VALUES(?,?,?,?,?,?,?,?)",tuple(m[k] for k in ("id","title","url","file","posts","author","date","chars")))
        con.commit()
    finally: con.close()
    return db.read_bytes()

def safe_target(root,path):
    root=Path(root).resolve()
    candidate=Path(path).absolute()
    resolved=candidate.resolve()
    if resolved==root or root not in resolved.parents: raise ValueError(f"path outside project root: {candidate}")
    if candidate.is_symlink() or any(parent.is_symlink() for parent in candidate.parents if parent!=root):
        raise ValueError(f"refusing symbolic link: {candidate}")
    return resolved

def manifest_obsolete(md_dir,old_meta,new_meta):
    # Only previous manifest members. Unknown files are never removed.
    current={m["file"].casefold() for m in new_meta}
    old_by_id={str(m["id"]):m for m in old_meta}
    new_by_id={str(m["id"]):m for m in new_meta}
    # Historical rename leftovers not in prior filename list: require matching ID AND
    # source header in both old/current manifest. Unknown/manual Markdown is untouched.
    for path in Path(md_dir).glob("*.md"):
        if path.name.casefold() in current or path.is_symlink(): continue
        match=re.match(r"^(\d+) - .+\.md$",path.name)
        if not match or match.group(1) not in old_by_id or match.group(1) not in new_by_id: continue
        tid=match.group(1); old=old_by_id[tid]; new=new_by_id[tid]
        source=old.get("url")
        if source!=new.get("url") or not source: continue
        with path.open("r",encoding="utf-8") as f: header=f.read(2000)
        if f"- Источник: {source}\n" in header:
            yield path
    for old in old_meta:
        fn=old.get("file","")
        if fn and "/" not in fn and "\\" not in fn and fn.endswith(".md") and fn.casefold() not in current:
            yield Path(md_dir)/fn

def prepare_publication(root,snapshots,removed=None):
    writes={}; obsoletes=set()
    timestamp=datetime.now().astimezone().isoformat(timespec="seconds")
    bundles=make_bundles(snapshots,timestamp,removed)
    for key,items in snapshots.items():
        meta_path,md_dir=collection_paths(root,key)
        metadata=[m for m,_ in items]; old_meta=read_json(meta_path)
        targets=[(meta_path,md_dir)]
        if key in ("horizon-laws","nova-rules"):
            kind=COLLECTIONS[key][0]; targets.append((Path(root)/kind/"meta.json",Path(root)/kind/"md"))
        for path,folder in targets:
            previous=read_json(path) if path.exists() else []
            obsoletes.update(manifest_obsolete(folder,previous,metadata))
            for m,md in items: writes[folder/m["file"]]=md.encode("utf-8")
            writes[path]=json_bytes(metadata,pretty=True)
    for project,data in bundles.items():
        payload=json_bytes(data)
        for path in bundle_paths(root,project): writes[path]=payload
    index=build_index(snapshots["horizon-laws"]).encode("utf-8")
    writes[Path(root)/"laws"/"index.md"]=index
    writes[Path(root)/"nova-laws"/"index.md"]=index
    with tempfile.TemporaryDirectory() as td: writes[Path(root)/"laws"/"laws.db"]=build_sqlite(snapshots["horizon-laws"],td)
    return writes,obsoletes-set(writes)

@contextmanager
def update_lock(root):
    lock=Path(root)/".lawbase-update.lock"
    with lock.open("a+b") as stream:
        stream.seek(0); stream.write(b"0"); stream.flush(); stream.seek(0)
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            try: yield
            finally: stream.seek(0); msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try: yield
            finally: fcntl.flock(stream,fcntl.LOCK_UN)

def replace_bytes(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+".lawbase-"+uuid.uuid4().hex+".tmp")
    try:
        with temporary.open("wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(temporary,path)
    finally:
        if temporary.exists(): temporary.unlink()

def recover(root):
    transactions=Path(root)/".lawbase-transactions"
    if not transactions.exists(): return
    for folder in transactions.iterdir():
        if not (folder/"pending.json").is_file(): continue
        records=read_json(folder/"pending.json")
        for record in reversed(records):
            target=safe_target(root,Path(root)/record["path"])
            if record["exists"]: replace_bytes(target,(folder/"original"/record["backup"]).read_bytes())
            elif target.is_file(): target.unlink()
        os.replace(folder/"pending.json",folder/"rolled-back.json")
        print(f"Recovered interrupted publication: {folder.name}")

def publish(root,writes,obsolete=(),after=None):
    """All inputs validated before entering here; backup + per-file atomic replacement + rollback."""
    root=Path(root).resolve()
    writes={safe_target(root,p):v for p,v in writes.items()}
    obsolete={safe_target(root,p) for p in obsolete}-set(writes)
    targets=sorted(set(writes)|obsolete,key=str)
    txn=root/".lawbase-transactions"/(datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:8])
    (txn/"original").mkdir(parents=True)
    records=[]
    for i,path in enumerate(targets):
        backup=str(i)
        if path.is_symlink(): raise ValueError(f"refusing link: {path}")
        if path.exists() and not path.is_file(): raise ValueError(f"not a regular file: {path}")
        existed=path.is_file()
        if existed: shutil.copy2(path,txn/"original"/backup)
        records.append({"path":str(path.relative_to(root)),"exists":existed,"backup":backup})
    replace_bytes(txn/"pending.json",json_bytes(records,pretty=True))
    try:
        for path,data in writes.items(): replace_bytes(path,data)
        for path in obsolete:
            if path.is_file(): path.unlink()  # original is safely archived outside repos
        if after: after()
        os.replace(txn/"pending.json",txn/"committed.json")
    except BaseException:
        recover(root)
        raise
    print(f"Published snapshot; rollback originals: {txn}")
    return txn

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify-existing",action="store_true")
    group.add_argument("--refresh",action="store_true")
    parser.add_argument("--allow-removed",action="append",default=[],metavar="COLLECTION:ID")
    args=parser.parse_args()
    if args.verify_existing:
        verify_existing(ROOT)
        return
    # No mutation until explicitly requested and entire snapshot validates.
    removed=collections.defaultdict(list)
    for spec in args.allow_removed:
        key,sep,tid=spec.partition(":")
        if key not in COLLECTIONS or not sep or not tid.isdigit(): parser.error("invalid --allow-removed")
        previous=read_json(collection_paths(ROOT,key)[0])
        if tid not in {str(m["id"]) for m in previous}: parser.error("removed ID not in prior manifest")
        removed[key].append(tid)
    with update_lock(ROOT):
        recover(ROOT)
        snapshots=collect_snapshot(ROOT,network_factory(ROOT),removed)
        writes,obsolete=prepare_publication(ROOT,snapshots,removed)
        publish(ROOT,writes,obsolete,after=lambda:verify_existing(ROOT))

if __name__=="__main__":
    main()
