"""Bonus öz-denetim: python bonus/test_bonus.py  (Ollama GEREKMEZ; p1/p2/p3 testlerinden bağımsız)"""
import hashlib
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "p3"))
sys.path.insert(0, str(ROOT))

import p3.patch_loop as pl
from fastapi.testclient import TestClient
import p2.api as p2api
from p1.indexer import IndexService
from bonus.diffwork import file_diffs
from bonus.reindex import reindex as reindex_fn
from bonus.dryrun import run_dry_run

PY = ('import json\nfrom pathlib import Path\n\n\n'
      'class TaskStore:\n'
      '    def add(self, title):\n'
      '        self.tasks = getattr(self, "tasks", {})\n'
      '        self.tasks[title] = True\n'
      '        return len(self.tasks)\n')


def write(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ioc_bonus_"))
    try:
        write(tmp / "src" / "store.py", PY)
        write(tmp / "src" / "ioc.config.yml", "validate: python -m py_compile {files}\n")
        svc = IndexService(tmp / "src", tmp / ".chromadb")
        svc.update_diff()
        n0 = svc.col.count()

        # ---- bonus 1: /reindex — koleksiyon sıfırdan, chunk sayısı korunur
        touched = reindex_fn(svc)  # modül fonksiyonu (bonus/reindex.py)
        assert touched and svc.col.count() == n0
        app = p2api.build_app(svc)
        c = TestClient(app)
        r = c.post("/reindex")
        assert r.status_code == 200 and r.json()["reindexed"] is True, r.json()
        assert r.json()["chunks"] == n0
        r = c.post("/api/reindex")
        assert r.status_code == 200  # takma ad
        print("bonus 1 OK — /reindex")

        # ---- bonus 2: dry-run (bonus/dryrun.py) — disk byte-birebir korunur, diff üretir
        h0 = hashlib.sha256((tmp / "src" / "store.py").read_bytes()).hexdigest()
        pl.generate = lambda svc_, i, h, k=8: {"summary": "s", "files": [
            {"path": "store.py", "op": "modify",
             "content": PY + "\n    def count(self):\n        return len(self.tasks)\n"}]}
        r = run_dry_run(svc, "count ekler")
        assert r["status"] == "dry_run" and r["final_patch"], r["status"]
        assert h0 == hashlib.sha256((tmp / "src" / "store.py").read_bytes()).hexdigest(), \
            "dry-run diske dokundu!"
        assert not list((tmp / "src").rglob("*.ioc.tmp")), "tmp kalıntısı"
        d = r["diffs"][0]
        assert d["path"] == "store.py" and "+    def count(self):" in d["diff"], d["diff"]
        # API yolu: POST /patch {"dry_run": true} — hook bonus modülüne bağlanmalı
        r = c.post("/patch", json={"intent": "count ekler", "dry_run": True})
        assert r.status_code == 200 and r.json()["status"] == "dry_run", r.status_code
        # başarısızlık hali: sanity red → dry_run_failed, yine dokunulmadı
        pl.generate = lambda svc_, i, h, k=8: {"summary": "s", "files": [
            {"path": "yoks.py", "op": "modify", "content": "a=1\n"}]}
        r = run_dry_run(svc, "fail")
        assert r["status"] == "dry_run_failed" and r["diffs"] == [] and r["final_patch"] is None
        assert h0 == hashlib.sha256((tmp / "src" / "store.py").read_bytes()).hexdigest()
        print("bonus 2 OK — dry-run (dokunulmazlık + diff + API + hata hali)")

        # ---- bonus 3: applied yanıtta da diff (bonus/diffwork + p3 guarded hook)
        pl.generate = lambda svc_, i, h, k=8: {"summary": "new", "files": [
            {"path": "extra.py", "op": "create", "content": "print('hi')\n"}]}
        r = pl.run_patch_loop(svc, "create")
        assert r["status"] == "applied" and r["diffs"][0]["op"] == "create"
        assert "+print('hi')" in r["diffs"][0]["diff"], r["diffs"][0]["diff"]
        assert (tmp / "src" / "extra.py").read_text() == "print('hi')\n"
        assert file_diffs(svc, r["final_patch"], {}) and True  # direct fonksiyon da canlı
        print("bonus 3 OK — applied yanıtı da diff taşır")

        # ---- bonus 4: API'de dry_run alanı şemada yerleşik
        assert p2api.PatchReq.model_fields["dry_run"].default is False
        print("bonus 4 OK — PatchReq.dry_run varsayılan False")

        print("OK - all bonus checks passed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
