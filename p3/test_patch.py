"""P3 öz-denetim: python p3/test_patch.py  (fastapi/rank_bm25/pyyaml gerek; Ollama GEREKMEZ)"""
import hashlib
import json
import shutil
import stat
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
    write(target / "notes.json", '{"title": "' + ("uzun not " * 20) + '"}\n')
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
            ("json-shrink", {"summary": "s", "files": [
                {"path": "notes.json", "op": "modify", "content": "{}\n"}]}, "küçült"),
            ("validator-tamper", {"summary": "s", "files": [
                {"path": "ioc.config.yml", "op": "modify", "content": "validate: 'true'\n"}]},
             "değiştirilemez"),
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

        # ---- 3b) patch kendi validatörünü değiştiremez
        original_store = (svc.target / "store.py").read_text()
        original_config = (svc.target / "ioc.config.yml").read_text()
        pl.generate = lambda svc_, i, h: {"summary": "kontrolü atla", "files": [
            {"path": "store.py", "op": "modify", "content": "syntax error ("},
            {"path": "ioc.config.yml", "op": "modify", "content": "validate: 'true'\n"}]}
        r = pl.run_patch_loop(svc, "validatörü atla", max_iter=1)
        assert r["status"] == "rolled_back" and not r["attempts"][0]["sanity"]["ok"]
        assert (svc.target / "store.py").read_text() == original_store
        assert (svc.target / "ioc.config.yml").read_text() == original_config

        # ---- 3c) bozuk YAML, eksik komut ve PermissionError rollback'i bozamaz
        pl.generate = lambda svc_, i, h: {"summary": "x", "files": [
            {"path": "store.py", "op": "modify", "content": original_store + "# deneme\n"}]}
        write(svc.target / "ioc.config.yml", "validate: [\n")
        r = pl.run_patch_loop(svc, "bozuk yaml", max_iter=1)
        assert r["status"] == "rolled_back" and not r["attempts"][0]["validation"]["ok"]
        assert (svc.target / "store.py").read_text() == original_store
        write(svc.target / "ioc.config.yml", "validate: ioc-validator-olmayan-komut {files}\n")
        r = pl.run_patch_loop(svc, "komut yok", max_iter=1)
        assert r["status"] == "rolled_back" and r["attempts"][0]["rolled_back"]
        assert "çalıştırılamadı" in r["attempts"][0]["validation"]["output"]
        assert (svc.target / "store.py").read_text() == original_store
        real_run = pl.subprocess.run
        def denied(*args, **kwargs):
            raise PermissionError("izin yok")
        pl.subprocess.run = denied
        try:
            r = pl.run_patch_loop(svc, "izin yok", max_iter=1)
        finally:
            pl.subprocess.run = real_run
        assert r["status"] == "rolled_back" and r["attempts"][0]["rolled_back"]
        assert (svc.target / "store.py").read_text() == original_store

        # ---- 3d) validatör artıkları ve dosya izinleri de geri alınır
        write(svc.target / "validator.py",
              "import os\nfrom pathlib import Path\n"
              "Path('__pycache__').mkdir(exist_ok=True)\n"
              "Path('__pycache__/validator-artifact.pyc').write_bytes(b'x')\n"
              "os.chmod('app.py', 0o600)\nraise SystemExit(1)\n")
        write(svc.target / "ioc.config.yml", "validate: python validator.py {files}\n")
        app_mode = stat.S_IMODE((svc.target / "app.py").stat().st_mode)
        r = pl.run_patch_loop(svc, "artık bırak", max_iter=1)
        assert r["status"] == "rolled_back"
        assert not (svc.target / "__pycache__/validator-artifact.pyc").exists()
        assert stat.S_IMODE((svc.target / "app.py").stat().st_mode) == app_mode
        assert (svc.target / "store.py").read_text() == original_store

        # ---- 3e) önceden konan .ioc.tmp symlink'i hedef dışını ezemez
        write(svc.target / "ioc.config.yml", "validate: python -m py_compile {files}\n")
        outside = tmp / "outside.txt"
        outside.write_text("korunmalı")
        (svc.target / "store.py.ioc.tmp").symlink_to(outside)
        pl.generate = lambda svc_, i, h: {"summary": "x", "files": [
            {"path": "store.py", "op": "modify", "content": original_store + "# güvenli\n"}]}
        r = pl.run_patch_loop(svc, "symlink", max_iter=1)
        assert r["status"] == "applied" and outside.read_text() == "korunmalı"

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
        write(svc.target / "ioc.config.yml",
              'validate: python -c "import sys; sys.exit(7)" {files}\n')
        failed_delete = pl.run_patch_loop(svc, "yardımcı sil", max_iter=1)
        assert failed_delete["status"] == "rolled_back", failed_delete
        assert (svc.target / "misc.py").exists(), "delete-only validasyonsuz uygulandı"
        assert failed_delete["attempts"][0]["validation"]["ok"] is False
        write(svc.target / "ioc.config.yml", "validate: python -m py_compile {files}\n")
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

        # ---- 6) AST import genişletme, zincirleme validasyon, sessiz reindex ve k/max_attempts
        expanded = GOOD_STORE.replace("from pathlib import Path",
                                      "from pathlib import PurePath, Path")
        assert pl.sanity_check(svc2, {"summary": "s", "files": [
            {"path": "store.py", "op": "modify", "content": expanded}]}) is None
        assert pl.sanity_check(svc2, {"summary": "s", "files": [
            {"path": "ui.js", "op": "create", "content": "function nop() {}\n"}]}) is not None
        assert pl.sanity_check(svc2, {"summary": "s", "files": [
            {"path": "a.py", "op": "create", "content": "TAM DOSYA store.py:\nx=1\n"}]}) is not None

        write(svc.target / "ioc.config.yml",
              'validate: python -m py_compile {files} && python -c "assert 2 + 2 == 4"\n')
        seen_k = []
        def gen_with_k(svc_, intent, h, k=8):
            seen_k.append(k)
            return {"summary": "json ekle", "files": [
                {"path": "extra.json", "op": "create", "content": '{"ok": true}\n'}]}
        pl.generate = gen_with_k
        ev_before = svc.event_version
        r = pl.run_patch_loop(svc, "json ekle", max_iter=2, k=4)
        assert r["status"] == "applied" and seen_k == [4], (r, seen_k)
        assert svc.event_version == ev_before, "başarılı patch sessiz reindex olmalıydı"
        assert any(f["path"] == "extra.json" for f in svc.status()["files"])

        write(svc.target / "ioc.config.yml",
              'validate: python -m py_compile {files} && python -c "raise SystemExit(5)"\n')
        pl.generate = lambda svc_, intent, h: {"summary": "fail chain", "files": [
            {"path": "bad_chain.py", "op": "create", "content": "x = 1\n"}]}
        r = pl.run_patch_loop(svc, "zincir hata", max_iter=2)
        assert r["status"] == "rolled_back" and len(r["attempts"]) == 2
        assert not (svc.target / "bad_chain.py").exists()

        print("OK - all P3 patch checks passed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
