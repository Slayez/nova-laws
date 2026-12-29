"""Offline and synthetic transactional updater tests. No live requests or exported sessions."""
import copy, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import lawbase_pipeline as p

HOST=p.NOVA
FORUM=f"https://{HOST}/forums/1478/"
THREAD=f"https://{HOST}/threads/411130/"

def listing(items, next_url="", canonical=FORUM):
    links=f'<a class="pageNav-jump--next" href="{next_url}">Next</a>' if next_url else ""
    rows="".join(f'<div class="structItem--thread"><div class="structItem-title"><a href="/threads/{tid}/">Документ {tid}</a></div><div class="structItem-cell--meta"><dl><dt>Ответы</dt><dd>{replies}</dd></dl></div></div>' for tid,replies in items)
    return f'<html><head><link rel="canonical" href="{canonical}"></head><body>{rows}{links}</body></html>'

def thread(posts,next_url="",canonical=THREAD):
    links=f'<a class="pageNav-jump--next" href="{next_url}">Next</a>' if next_url else ""
    rows="".join(f'<article class="message" data-content="post-{pid}" data-author="Test"><time datetime="2026-01-01T00:00:00+00:00"></time><div class="message-body"><div class="bbWrapper">{body}</div></div></article>' for pid,body in posts)
    return f'<html><head><link rel="canonical" href="{canonical}"></head><body><h1 class="p-title-value">Документ</h1>{rows}{links}</body></html>'

def fetch_fixture(pages):
    def fetch(url):
        if url not in pages: raise RuntimeError("fixture page missing")
        return pages[url]
    return fetch

class SnapshotTest(unittest.TestCase):
    def test_readonly_real_bundles(self):
        data=p.verify_existing(p.ROOT)
        self.assertEqual({k:len(v) for k,v in data.items()},{"horizon-laws":37,"nova-rules":39,"mirage-laws":28,"newera-laws":33,"rmrp-laws":31,"rmrp-rules":27})

    def test_listing_pagination_pinned_overlap(self):
        pages={FORUM:listing([("411130",1)],FORUM+"page-2"),FORUM+"page-2":listing([("411130",1),("411131",0)],canonical=FORUM+"page-2")}
        result=p.collect_forum(fetch_fixture(pages),HOST,"1478")
        self.assertEqual([x["id"] for x in result],["411130","411131"])
        self.assertEqual(result[0]["posts"],2)

    def test_listing_missing_page_fails(self):
        with self.assertRaises(RuntimeError): p.collect_forum(fetch_fixture({FORUM:listing([("411130",0)],FORUM+"page-2")}),HOST,"1478")

    def test_listing_wrong_forum_rejected(self):
        with self.assertRaises(ValueError): p.collect_forum(fetch_fixture({FORUM:listing([("411130",0)],canonical=f"https://{HOST}/forums/929/")}),HOST,"1478")

    def test_listing_repeated_page_fails(self):
        f=fetch_fixture({FORUM:listing([("411130",0)],FORUM+"page-2"),FORUM+"page-2":listing([("411130",0)],canonical=FORUM+"page-2")})
        with self.assertRaises(ValueError): p.collect_forum(f,HOST,"1478")

    def test_listing_empty_or_wrong_reply_fails(self):
        for html in (listing([]),listing([("411130","1 тыс.")]),"<html>Checking your browser</html>"):
            with self.subTest(html=html), self.assertRaises(ValueError): p.collect_forum(fetch_fixture({FORUM:html}),HOST,"1478")

    def test_complete_posts_and_remote_image_ref(self):
        info={"id":"411130","forum":"1478","url":THREAD,"href":THREAD,"title":"Документ","posts":2}
        first=thread([(1,"A long original post about the law. <img data-src='/data/map.png' src='placeholder.jpg' />")],THREAD+"page-2")
        second=thread([(2,"A second substantive post containing an appendix.")])
        meta,md=p.fetch_thread(fetch_fixture({THREAD:first,THREAD+"page-2":second}),info,"laws")
        self.assertEqual(meta["posts"],2)
        self.assertEqual(meta["chars"],len(md))
        self.assertIn(f"https://{HOST}/data/map.png",md)
        self.assertIn("second substantive post",md)
        p.validate_document(meta,md,"horizon-laws")

    def test_truncated_thread_rejected(self):
        info={"id":"411130","forum":"1478","url":THREAD,"href":THREAD,"title":"Документ","posts":2}
        first=thread([(1,"A long original post about the law.")])
        with self.assertRaisesRegex(ValueError,"expected 2"): p.fetch_thread(fetch_fixture({THREAD:first}),info,"laws")

    def test_lost_thread_page_rejected(self):
        info={"id":"411130","forum":"1478","url":THREAD,"href":THREAD,"title":"Документ","posts":2}
        first=thread([(1,"Original text")],THREAD+"page-2")
        with self.assertRaises(RuntimeError): p.fetch_thread(fetch_fixture({THREAD:first}),info,"laws")

    def test_duplicate_post_rejected(self):
        info={"id":"411130","forum":"1478","url":THREAD,"href":THREAD,"title":"Документ","posts":2}
        first=thread([(1,"Original text")],THREAD+"page-2")
        with self.assertRaisesRegex(ValueError,"duplicate post"): p.fetch_thread(fetch_fixture({THREAD:first,THREAD+"page-2":thread([(1,"Original text")])}),info,"laws")

    def test_photo_missing_source_rejected(self):
        from bs4 import BeautifulSoup
        with self.assertRaises(ValueError): p.convert_post(BeautifulSoup("<div><img /></div>","html.parser").div,THREAD)

    def test_manifest_duplicate_foreign_missing(self):
        items=p.load_collection(p.ROOT,"horizon-laws",strict_chars=False)
        for mutated in (items[:-1],items+[items[0]],[(dict(items[0][0],forum=929),items[0][1])]+items[1:]):
            with self.assertRaises(ValueError): p.validate_collection(mutated,"horizon-laws")

    def test_same_count_missing_prior_id(self):
        items=p.load_collection(p.ROOT,"horizon-laws",strict_chars=False)
        old,md=items[0]; new=copy.deepcopy(old)
        new_id="99999999"
        new["id"]=new_id;new["file"]=new["file"].replace(old["id"],new_id);new["url"]=new["url"].replace(old["id"],new_id)
        new_md=md.replace(old["url"],new["url"]);new["chars"]=len(new_md)
        mutated=[(new,new_md)]+items[1:]
        with self.assertRaisesRegex(ValueError,"missing previous"): p.validate_collection(mutated,"horizon-laws",[m for m,_ in items])

    def test_new_manifest_from_snapshots(self):
        snapshots={k:[(dict(m,chars=len(md),forum=p.norm_forum(m["forum"])),md) for m,md in p.load_collection(p.ROOT,k,strict_chars=False)] for k in p.COLLECTIONS}
        bundles=p.make_bundles(snapshots,"2026-12-29T00:00:00+03:00")
        self.assertEqual({k:b["count"] for k,b in bundles.items()},{"nova-sa":76,"nova-mirage":67,"nova-newera":72,"rmrp":58})
        for b in bundles.values():
            self.assertEqual(len(b["integrity"]["docs"]),b["count"])
            self.assertEqual(b["integrity"]["docs"][0]["sha256"],p.text_sha(b["docs"][0]["markdown"]))

    def test_manifest_rename_only_archives_known_sources(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td); known=folder/"1 - Previously named.md"; stray=folder/"1 - Personal notes.md"; unknown=folder/"2 - Other.md"
            source="https://forum.nova-rp.com/threads/1/"
            known.write_text(f"# old\n- Источник: {source}\n",encoding="utf8");stray.write_text("personal notes",encoding="utf8");unknown.write_text("something else",encoding="utf8")
            old=[{"file":"1 - Previously named.md","id":"1","url":source}]; new=[{"file":"1 - New name.md","id":"1","url":source}]
            self.assertEqual(set(p.manifest_obsolete(folder,old,new)),{known})

    def test_atomic_publish_and_archive(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); a=root/"a.json";old=root/"renamed.md";a.write_bytes(b"old");old.write_bytes(b"old md")
            txn=p.publish(root,{a:b"new"},[old])
            self.assertEqual(a.read_bytes(),b"new");self.assertFalse(old.exists());self.assertTrue((txn/"committed.json").exists())
            self.assertIn(b"old md",[f.read_bytes() for f in (txn/"original").iterdir()])

    def test_publish_rollback_on_validation_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); a=root/"a.json"; b=root/"new.json"; old=root/"old.md"; a.write_bytes(b"before"); old.write_bytes(b"old")
            def fail(): raise ValueError("simulated final validation failed")
            with self.assertRaises(ValueError): p.publish(root,{a:b"after",b:b"new"},[old],after=fail)
            self.assertEqual(a.read_bytes(),b"before");self.assertEqual(old.read_bytes(),b"old");self.assertFalse(b.exists())

    def test_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with self.assertRaises(ValueError): p.publish(root,{root/".."/"not-allowed":b"x"})

if __name__=="__main__":
    unittest.main()
