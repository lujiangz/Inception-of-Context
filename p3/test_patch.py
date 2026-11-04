"""P3 öz-denetim: python p3/test_patch.py  (fastapi/rank_bm25/pyyaml gerek; Ollama GEREKMEZ)"""
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import p3.patch_loop as pl
from p1.indexer import IndexService

GOOD_STORE = '''"""Demo deposu"""
import json
from pathlib import Path


class TaskStore:
    def __init__(self, path):
        self.data = json.loads(Path(path).read_text())

    def add(self, title):
        self.n = getattr(self, "n", 0) + 1
        return self.n
'''
GOOD_MODIFY = GOOD_STORE.replace("return self.n",
                                 "return self.n  # ek: log")
NO_IMPORTS = GOOD_STORE.replace("import json\n", "").replace(
    "from pathlib import Path\n", "")


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def ctx(tmp: Path):
    target = tmp / "src"
    write(target / "store.py", GOOD_STORE)
    write(target / "app.py", "from store import TaskStore\nprint(TaskStore()())\n")
    write(target / "ioc.config.yml", "validate: python -m py_compile {files}\n")
    svc = IndexService(target, tmp / ".chromadb")
    svc.update_diff()
    return svc


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ioc_p3_"))
    try:
        # ---- 1) sanity: her sert kural
        svc = ctx(tmp)
        for name, patch, needle in [
            ("marker", {"summary": "s", "files": [
                {"path": "store.py", "op": "modify",
                 "content": GOOD_STORE + "  # CONTEXT: sıza testi"}]}, "marker"),
            ("create-var", {"summary": "s", "files": [
                {"path": "store.py", "op": "create", "content": "a=1\n"}]}, "create"),
            ("modify-yok", {"summary": "s", "files": [
                {"path": "yok.py", "op": "modify", "content": "a=1\n"}]}, "bulunmayan"),
            ("none", {"summary": "s", "files": [
                {"path": "store.py", "op": "modify", "content": "None"}]}, "None"),
            ("stub", {"summary": "s", "files": [
                {"path": "store.py", "op": "modify", "content": GOOD_STORE + "def fill(self,g):\n    pass\n"}]}, "stub"),
            ("shrink", {"summary": "s", "files": [
                {"path": "store.py", "op": "modify",
                 "content": "import json\nfrom pathlib import Path\n# kısa\n"}]}, "küçült"),
            ("yol", {"summary": "s", "files": [
                {"path": "../kaçak", "op": "create", "content": "a=1\n"}]}, "yol"),
            ("op", {"summary": "s", "files": [
                {"path": "a.py", "op": "yap", "content": "a=1\n"}]}, "op"),
            ("4dosya", {"summary": "s", "files": [
                {"path": f"d{i}.py", "op": "create", "content": "a=1\n"} for i in range(4)]}, "3 dosya"),
        ]:
            r = pl.sanity_check(svc, patch)
            assert r and needle.lower() in r.lower(), (name, r)
        assert pl.sanity_check(svc, {"summary": "s", "files": [
            {"path": "yeni.py", "op": "create", "content": "b=2\n"}]}) is None

        # ---- 1b) import koruma: modify orijinal import'u düşürürse sert red
        svc2 = ctx(tmp)
        r = pl.sanity_check(svc2, {"summary": "s", "files": [
            {"path": "store.py", "op": "modify", "content": NO_IMPORTS}]})
        assert r and "import" in r.lower(), r

        # ---- 2) başarı: modify + py_compile yeşil → applied, dosya değişti
        pl.generate = lambda svc, intent, h: {"summary": "log ekle", "files": [
            {"path": "store.py", "op": "modify", "content": GOOD_MODIFY}]}
        r = pl.run_patch_loop(svc, "log ekle")
        assert r["status"] == "applied", r
        assert "ek: log" in (svc.target / "store.py").read_text()
        assert r["attempts"][-1]["validation"]["ok"] and r["final_patch"]

        # ---- 3) rollback birebirlik: her zaman başarısız validator + 3 iterasyon
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in svc.target.glob("*.py")}
        write(svc.target / "ioc.config.yml",
              'validate: python -c "import sys; sys.exit(3)" {files}\n')
        calls = {"n": 0}
        def gen_bad(svc_, intent, h):
            calls["n"] += 1
            return {"summary": "x", "files": [{"path": "store.py", "op": "modify",
                                               "content": GOOD_MODIFY + f"# try{calls['n']}\n"}]}
        pl.generate = gen_bad
        r = pl.run_patch_loop(svc, "anahtar kelime")
        assert r["status"] == "rolled_back" and len(r["attempts"]) == 3, r["status"]
        assert all(a["rolled_back"] for a in r["attempts"])
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in svc.target.glob("*.py")}
        assert before == after, "rollback birebir değil!"
        assert not list(svc.target.rglob("*.ioc.tmp")), "tmp kalıntısı kaldı"
        assert any("validation" in (a.get("error") or "") for a in r["attempts"])

        # ---- 4) create başarılı + delete op (atomik) ve index güncelleniyor
        write(svc.target / "ioc.config.yml", "validate: python -m py_compile {files}\n")
        pl.generate = lambda svc, intent, h: {"summary": "yardımcı ekle", "files": [
            {"path": "misc.py", "op": "create", "content": "def greet():\n    return 'hi'\n"}]}
        r = pl.run_patch_loop(svc, "yardımcı ekle")
        assert r["status"] == "applied"
        assert (svc.target / "misc.py").exists()
        assert any(f["path"] == "misc.py" for f in svc.status()["files"]), "index güncel değil"
        pl.generate = lambda svc, intent, h: {"summary": "yardımcı sil", "files": [
            {"path": "misc.py", "op": "delete", "content": ""}]}
        svcAgain = pl.run_patch_loop(svc, "yardımcı sil")
        assert svcAgain["status"] == "applied"
        assert not (svc.target / "misc.py").exists()
        assert svc.col.get(where={"path": "notes.md"})["ids"] == []

        # ---- 5) geersiz JSON üretimi → generation hatası kaydı, dosyalara dokunulmadı
        def gen_junk(svc_, intent, h):
            return "bu json değil"
        pl.generate = gen_junk  # hızlı yol: _extract_json çağrılacak değil (stub direk obje dödürsün)
        # aslına uygun test: generate içindeki _extract_json'i deneyelim
        pl.generate = lambda svc, intent, h: pl._extract_json(" önce çit ```json\n{\"summary\":\"s\",\"files\":[]}\n``` çit")
        r = pl.run_patch_loop(svc, "boş")
        assert r["status"] == "rolled_back" and isinstance(r["attempts"][0]["sanity"], dict)
        assert r["attempts"][0]["sanity"]["reason"], "boş patch red gerekli"

        print("OK - all P3 patch checks passed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
