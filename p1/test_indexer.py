"""P1 öz-denetim: python p1/test_indexer.py  (chromadb + watchdog gerekir)"""
import shutil
import sys
import tempfile
from pathlib import Path

from indexer import IndexService, watched_path

PY = '''import os

"""module constant"""
MAX = 10

def add(a, b):
    """adds two numbers"""
    return a + b

class Calc:
    def run(self, a, b):
        return add(a, b)

def sub(a, b):
    return a - b
'''


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ioc_test_"))
    try:
        target = tmp / "src"
        write(target / "calc.py", PY)
        write(target / "config" / "settings.yml", "server:\n  port: 8050\nwatch:\n  poll: 10\n")
        write(target / "notes.md", "hello\n\nworld\n")

        svc = IndexService(target, tmp / ".chromadb")
        svc.update_diff()

        st = svc.status()
        per = {f["path"]: f["chunks"] for f in st["files"]}
        # calc.py: module + add + Calc + run metodu + sub ; yml: 2 ; md: 2
        assert per == {"calc.py": 5, "config/settings.yml": 2, "notes.md": 2}, per
        assert st["chunks"] == 9, st["chunks"]

        # değişiklik yok → hiçbir şey yeniden gömülmez
        (target / "calc.py").touch()
        assert svc.update_diff() == []

        # tek dosya değişimi → sadece o dosyanın chunk'ları güncellenir
        (target / "calc.py").write_text(PY + "\ndef mul(a, b):\n    return a * b\n")
        assert svc.update_diff() == ["calc.py"]
        per = {f["path"]: f["chunks"] for f in svc.status()["files"]}
        assert per == {"calc.py": 6, "config/settings.yml": 2, "notes.md": 2}, per

        # retrieval: "adds two numbers" sorgusu add chunk'ını döndürmeli
        q = svc.col.query(query_texts=["adds two numbers"],
                          n_results=3, where={"kind": "function"})
        assert any("def add" in d for d in q["documents"][0]), q["documents"][0]
        rows = svc.col.get(where={"path": "calc.py"}, include=["documents", "metadatas"])
        assert any(d.lstrip().startswith("def run") and m["start"] == 11
                   for d, m in zip(rows["documents"], rows["metadatas"])), rows

        # dosya silinmesi → chunk'ları DB'den silinir
        (target / "config" / "settings.yml").unlink()
        svc.update_diff()
        remaining = {f["path"] for f in svc.status()["files"]}
        assert "config/settings.yml" not in remaining
        assert svc.col.get(where={"path": "config/settings.yml"})["ids"] == []

        # chunk hash + satır aralığı metadata'da duruyor
        meta = svc.col.get(where={"kind": "class"})["metadatas"][0]
        assert meta["path"] == "calc.py" and meta["start"] and meta["end"] and meta["hash"]

        # watcher, indeks dışı dizinlerdeki olayları taramaya dönüştürmez
        assert watched_path(target, target / "calc.py")
        assert not watched_path(target, target / ".git" / "config")
        assert not watched_path(target, target / "node_modules" / "pkg" / "index.js")
        assert not watched_path(target, target / ".hidden" / "x.py")
        assert not watched_path(target, target / "calc.py.ioc.tmp")

        print("OK - all indexer checks passed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
