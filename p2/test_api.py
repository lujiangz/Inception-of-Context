"""P2 öz-denetim: python p2/test_api.py  (fastapi + rank_bm25 gerek; Ollama GEREKMEZ — stub'lanır)"""
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import api as p2api
from fastapi.testclient import TestClient
from p1.indexer import IndexService

PY = '''def add(a, b):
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
    tmp = Path(tempfile.mkdtemp(prefix="ioc_p2_"))
    try:
        target = tmp / "src"
        write(target / "calc.py", PY)
        write(target / "config" / "settings.yml", "server:\n  port: 8050\nwatch:\n  poll: 10\n")
        svc = IndexService(target, tmp / ".chromadb")
        svc.update_diff()
        app = p2api.build_app(svc)
        c = TestClient(app)

        r = c.get("/status")
        assert r.status_code == 200 and r.json()["chunks"] == 6, r.json()  # calc 4 + yml 2
        assert c.get("/api/status").status_code == 200  # takma ad

        r = c.get("/files")
        assert {f["path"]: f["chunks"] for f in r.json()["files"]} == \
            {"calc.py": 4, "config/settings.yml": 2}

        r = c.get("/file", params={"path": "calc.py"})
        assert "def add" in r.json()["content"]
        assert c.get("/file", params={"path": "../etc/passwd"}).status_code == 400

        r = c.get("/chunks", params={"size": 3})
        j = r.json()
        assert j["total"] == 6 and len(j["chunks"]) == 3 and j["has_more"]
        r = c.get("/chunks", params={"size": 3, "page": 2})
        assert len(r.json()["chunks"]) == 3 and not r.json()["has_more"]

        r = c.post("/context", json={"intent": "adds two numbers", "k": 2})
        res = r.json()["results"]
        assert len(res) == 2 and "bm25" in res[0] and "similarity" in res[0]
        sims = [x["similarity"] for x in res]
        assert sims == sorted(sims, reverse=True), sims  # benzerlik sırası

        # BM25 ile 21. sıradan eklenen adayın da gerçek similarity'si korunur
        class FakeCollection:
            def get(self, include):
                return {"ids": [f"c{i}" for i in range(21)],
                        "documents": ["ordinary words"] * 20 + ["needle_unique"],
                        "metadatas": [{"path": f"f{i}.py", "kind": "block", "start": 1, "end": 1}
                                      for i in range(21)]}
            def query(self, query_texts, n_results):
                assert n_results == 21
                return {"ids": [[f"c{i}" for i in range(21)]],
                        "distances": [[0.9] * 20 + [0.25]]}
        ranked = p2api.retrieve(SimpleNamespace(col=FakeCollection()), "needle_unique", 1)
        assert ranked[0]["path"] == "f20.py" and ranked[0]["similarity"] == 0.75, ranked

        # deterministik A: mevcut sembol → model YOK
        calls = []
        p2api._ollama_generate = lambda p: (calls.append(p), "should-not-be-used")[1]
        r = c.post("/ask", json={"intent": "add adında bir fonksiyon var mı?"})
        j = r.json()
        assert j["used_model"] is False and "add" in j["answer"], j
        assert not calls, "model çağrılmamalıydı!"

        # deterministik A: olmayan sembol → kesin "yok", model YOK
        r = c.post("/ask", json={"intent": "deleteEverything adında fonksiyon var mı?"})
        j = r.json()
        assert j["used_model"] is False and "yok" in j["answer"].lower(), j
        assert not calls

        # deterministik B: dosya fonksiyon listesi → model YOK
        r = c.post("/ask", json={"intent": "calc.py dosyasında hangi fonksiyonlar var?"})
        j = r.json()
        assert j["used_model"] is False, j
        for name in ("add", "run", "sub"):
            assert name in j["answer"], j["answer"]
        assert not calls

        # RAG yolu: model devrede, prompt'ta CONTEXT + semboller, top-k kaynaklar similaty sıralı
        ok = [None]
        def fake_gen(prompt):
            ok[0] = prompt
            return "stub answer"
        p2api._ollama_generate = fake_gen
        r = c.post("/ask", json={"intent": "görev nasıl eklenir?", "k": 2})
        j = r.json()
        assert j["used_model"] is True and j["answer"] == "stub answer" and "model" in j, j
        assert "CONTEXT" in ok[0] and "SEMBOL TABLOSU" in ok[0]
        assert len(j["sources"]) == 2
        # yalnızca retrieval uçları model dokunmaz (kontrol amaçlı)
        c.post("/ask", json={"intent": "nonexistent_topic_xxx"})
        assert "CONTEXT" in ok[0]

        # SSE
        with c.stream("GET", "/events") as resp:
            assert resp.status_code == 200
        first = svc.event_version
        for n in range(205):
            svc.log("indexed", f"event-{n}.py")
        batch = svc.events_since(first + 199)
        assert len(svc.events) == 200 and len(batch) == 6
        assert [e["id"] for e in batch] == list(range(first + 200, first + 206))

        # bonus /reindex: koleksiyon boşaltıp sıfırdan; chunk sayısı korunur
        before = c.get("/status").json()["chunks"]
        r = c.post("/reindex")
        assert r.status_code == 200 and r.json()["reindexed"] is True, r.json()
        assert r.json()["chunks"] == before == 6
        files_after = {f["path"]: f["chunks"] for f in c.get("/files").json()["files"]}
        assert files_after == {"calc.py": 4, "config/settings.yml": 2}
        r = c.post("/api/reindex")  # takma ad
        assert r.status_code == 200 and r.json()["chunks"] == before

        # aynı isimli dosyalar karışmaz; dosya kapsamlı var/yok soruları da deterministiktir
        write(target / "a" / "util.py", "def alpha():\n    return 'a'\n")
        write(target / "b" / "util.py", "def beta():\n    return 'b'\n")
        write(target / "script.js", "function greet(name) {\n  return `Hello ${name}`;\n}\n")
        write(target / "test.py", "def new_function():\n    print('hello world')\n")
        svc.update_diff()
        r = c.post("/ask", json={"intent": "a/util.py dosyasında hangi fonksiyonlar var?"})
        assert r.json()["used_model"] is False and "alpha" in r.json()["answer"]
        assert "beta" not in r.json()["answer"], r.json()
        r = c.post("/ask", json={"intent": "a/util.py dosyasında beta fonksiyonu var mı?"})
        assert r.json()["used_model"] is False and "yok" in r.json()["answer"].lower(), r.json()
        assert r.json()["sources"] == []
        r = c.post("/ask", json={"intent": "alpha fonksiyonu var mı?", "file": "a/util.py"})
        assert r.json()["used_model"] is False and r.json()["sources"][0]["path"] == "a/util.py"
        r = c.post("/ask", json={"intent": "greet fonksiyonu var mı?"})
        assert r.json()["used_model"] is False and "script.js" in r.json()["answer"], r.json()
        r = c.post("/ask", json={"intent": "tüm fonksiyonları listele"})
        j = r.json()
        assert j["used_model"] is False and j["resolution"] == "symbol-table", j
        for name in ("add", "run", "sub", "alpha", "beta", "greet", "new_function"):
            assert name in j["answer"], j["answer"]
        assert any(s["path"] == "test.py" and s["name"] == "new_function" for s in j["sources"]), j

        # doğal Türkçe/İngilizce soru kalıpları ve dosya filtresi
        r = c.post("/ask", json={"intent": "Bu dosyada foo adında bir fonksiyon var mı?", "file": "calc.py"})
        assert r.json()["used_model"] is False and "`foo`" in r.json()["answer"], r.json()
        r = c.post("/ask", json={"intent": "Projede foo adlı bir fonksiyon var mı?"})
        assert r.json()["used_model"] is False and "`foo`" in r.json()["answer"], r.json()
        r = c.post("/ask", json={"intent": "calc.py dosyasındaki fonksiyonlar nelerdir?"})
        assert r.json()["used_model"] is False and "add" in r.json()["answer"], r.json()
        write(target / "list_mod.py", "def list():\n    return []\n")
        svc.update_diff()
        r = c.post("/ask", json={"intent": "In the task list, is there a delete_all function?"})
        assert r.json()["used_model"] is False and "No —" in r.json()["answer"]
        assert "`delete_all`" in r.json()["answer"], r.json()
        r = c.post("/ask", json={"intent": "Does demo have a whisper function?"})
        assert r.json()["used_model"] is False and "`whisper`" in r.json()["answer"], r.json()
        # md/yml düzyazısı sahte sembol üretmez
        write(target / "prose.md", "function returns the total\n\nclass diagram below\n")
        svc.update_diff()
        r = c.post("/ask", json={"intent": "returns fonksiyonu var mı?"})
        assert r.json()["used_model"] is False and "Hayır" in r.json()["answer"], r.json()
        r = c.post("/context", json={"intent": "return", "k": 5, "file": "a/util.py"})
        assert all(x["path"] == "a/util.py" for x in r.json()["results"]), r.json()

        print("OK - all P2 API checks passed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
