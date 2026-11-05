"""IoC P2: Architect API + RAG (FastAPI).
Watcher ile aynı süreçte yaşar, aynı ChromaDB koleksiyonunu tek klientla paylaşır.
Uçlar: /status /files /file /chunks /context /ask /events (P1 uyumluluğu için /api/* takma adları da açık).
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from rank_bm25 import BM25Okapi

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from p1.dashboard import HTML  # tek dashboard HTML'i; tab 2 (Ask & Retrieve) burada açılır
from p1.indexer import IndexService, LLM_MODEL

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")  # compose'da: http://ollama:11434
ASK_TIMEOUT = 300.0

DEF_RE = re.compile(r"^\s*(?:(?:async\s+)?def\s+(\w+)|class\s+(\w+))")
NON_PY_DEF_RE = re.compile(
    r"^\s*(?:(?:export|default|public|private|protected|static|final|abstract|async|pub)\s+)*"
    r"(?:(?:function|fn)\s+(\w+)|func\s+(?:\([^)]*\)\s*)?(\w+))")
TYPED_DEF_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract|override|suspend)\s+)+"
    r"(?:[\w$<>\[\],.?]+\s+)+(\w+)\s*\(")
STOPWORDS = {"a", "an", "the", "of", "in", "is", "are", "does", "do", "there", "named",
             "called", "function", "functions", "fonksiyon", "fonksiyonu", "metod",
             "method", "class", "sınıf", "sinif", "var", "mi", "mı", "bir", "adında",
              "isimli", "adli", "diye", "ne", "kac", "kaç", "dosyada", "dosyasında",
              "içinde", "içerisinde", "için"}


def _corpus(svc):
    data = svc.col.get(include=["documents", "metadatas"])
    return {i: (d, m) for i, d, m in
            zip(data["ids"], data["documents"], data["metadatas"])}


def build_symbols(svc):
    """Deterministik sembol tablosu: fonksiyon/sınıf/metod tanımları → {ad: [konum]}.
    İsim soruları modelden ÖNCE burada çözülür (halüsinasyon koruması)."""
    syms = {}
    for _, (doc, meta) in _corpus(svc).items():
        for n, line in enumerate(doc.splitlines()):
            m = DEF_RE.match(line)
            is_class = bool(m and m.group(2))
            if not m:
                m = NON_PY_DEF_RE.match(line) or TYPED_DEF_RE.match(line)
            if m:
                name = next(g for g in m.groups() if g)
                loc = {"path": meta["path"], "kind": "class" if is_class else "function",
                       "start": meta["start"] + n, "end": meta["start"] + n}
                if loc not in syms.setdefault(name, []):
                    syms[name].append(loc)
    return syms


def retrieve(svc, intent: str, k: int):
    """ChromaDB kanonik arama + küçük BM25 re-ranker (in-memory).
    Aday havuzu = chroma top-(4k) + sorgu token'ını birebir içeren tüm chunk'lar
    (identifier aramaları semantik aramada kaybolmasın diye). Seçim BM25, gösterim similarity sırasıyla."""
    corpus = _corpus(svc)
    if not corpus:
        return []
    k = max(1, min(int(k), 20))
    limit = min(len(corpus), max(4 * k, 20))
    q = svc.col.query(query_texts=[intent], n_results=len(corpus))
    cand = q["ids"][0][:limit]
    sim = {i: 1.0 - d for i, d in zip(q["ids"][0], q["distances"][0])}
    toks = re.findall(r"\w+", intent.lower())
    extra = [i for i, (doc, _) in corpus.items()
             if i not in cand and any(t in doc.lower() for t in toks)]
    pool = list(dict.fromkeys(cand + extra[:100]))
    texts = [corpus[i][0] for i in pool]
    metas = [corpus[i][1] for i in pool]
    bow = [re.findall(r"\w+", t.lower()) or ["<empty>"] for t in texts]
    bms = dict(zip(pool, BM25Okapi(bow).get_scores(toks)))
    picked = sorted(pool, key=lambda i: (-bms[i], -sim.get(i, 0.0)))[:k]
    out = []
    for i in picked:
        idx = pool.index(i)
        out.append({"path": metas[idx]["path"], "kind": metas[idx]["kind"],
                    "start": metas[idx]["start"], "end": metas[idx]["end"],
                    "text": texts[idx], "bm25": round(bms[i], 3),
                    "similarity": round(sim.get(i, 0.0), 3)})
    out.sort(key=lambda c: -c["similarity"])
    return out


# --------------------------- deterministik çözücü ---------------------------
PRESENCE_Q = re.compile(r"\b(var ?m[ıi]|varmi|exists?|is there|bulunuyor|isimli)\b", re.I)
LISTING_Q = re.compile(
    r"(?:\b(?:hangi|which|what|neler|listele|list)\b.*"
    r"\b(?:fonksiyon|function|metod|metot|method|sınıf|sinif|class|classes)"
    r"|\b(?:fonksiyon|function|metod|metot|method|sınıf|sinif|class|classes)\w*\b.*"
    r"\b(?:listele|list)\b)", re.I | re.S)
FILE_MENTION = re.compile(r"\b[\w\-./\\]+\.\w+\b")
PRESENCE_TR = re.compile(r"[çğıöşü]|var ?m[ıi]|hangi", re.I)


def _file_matches(path: str, asked: str) -> bool:
    path = path.replace("\\", "/")
    asked = asked.replace("\\", "/")
    asked = asked[2:] if asked.startswith("./") else asked
    return path == asked or ("/" not in asked and Path(path).name == asked)


def resolve_deterministic(svc, query: str, file: str | None = None):
    """Var/yok ve genel/dosya bazlı listeleme soruları model OLMADAN çözülür.
    None dönerse soru RAG'a (retrieve-then-generate) gider."""
    syms = build_symbols(svc)
    low = query.lower()
    tr = bool(PRESENCE_TR.search(low))

    mf = FILE_MENTION.search(query)
    mfile = file or (mf.group(0) if mf else None)
    if LISTING_Q.search(low):
        hits = {}
        for n, locs in syms.items():
            matched = [l for l in locs if not mfile or _file_matches(l["path"], mfile)]
            if matched:
                hits[n] = matched
        flat = [dict(l, name=n) for n, locs in hits.items() for l in locs]
        if hits:
            parts = []
            for n, locs in sorted(hits.items()):
                for loc in locs:
                    parts.append(n + " (" + loc["path"] + ":" + str(loc["start"]) + ")")
            joined = " · ".join(parts)
            ans = (f"{mfile + ' dosyasında' if mfile else 'İndeksli kodda'} şu tanımlar var: {joined}"
                   if tr else f"Definitions in {mfile or 'indexed code'}: {joined}")
        else:
            ans = (f"{mfile + ' dosyasında' if mfile else 'İndeksli kodda'} "
                   "fonksiyon/sınıf doğrudan bulunmuyor." if tr
                   else f"No indexed functions/classes found in {mfile or 'indexed code'}.")
        return {"answer": ans, "sources": flat, "used_model": False, "resolution": "symbol-table"}

    if PRESENCE_Q.search(low):
        symbol_query = FILE_MENTION.sub(" ", query) if mfile else query
        tokens = re.findall(r"\w+", symbol_query)
        for t in tokens:
            if t in syms:
                locs = [l for l in syms[t] if not mfile or _file_matches(l["path"], mfile)]
                if locs:
                    parts = [l["path"] + ":" + str(l["start"]) for l in locs]
                    ans = (f"Evet, `{t}` tanımlı: {', '.join(parts)}" if tr
                           else f"Yes, `{t}` is defined: {', '.join(parts)}")
                    return {"answer": ans, "sources": [dict(l, name=t) for l in locs],
                            "used_model": False, "resolution": "symbol-table"}
                name = t
                break
        else:
            asked = [t for t in tokens
                     if t.lower() not in STOPWORDS and t.lower() not in syms]
            name = asked[0] if asked else "?"
        scope = (f"`{mfile}` dosyasında" if tr else f"in `{mfile}`") if mfile else \
            ("indekslenen dosyalarda" if tr else "in the indexed files")
        ans = (f"Hayır — {scope} `{name}` adında fonksiyon/sınıf yok." if tr
               else f"No — no function/class named `{name}` exists {scope}.")
        return {"answer": ans, "sources": [], "used_model": False, "resolution": "symbol-table"}
    return None


# --------------------------- lokal LLM ---------------------------
def _ollama_generate(prompt: str) -> str:
    resp = httpx.post(f"{OLLAMA_HOST}/api/generate",
                      json={"model": LLM_MODEL, "prompt": prompt, "stream": False},
                      timeout=ASK_TIMEOUT)
    resp.raise_for_status()
    return resp.json()["response"].strip()


RAG_PROMPT = """KOD TABANI SORU-CEVAP KURALLARI:
- Yalnızca aşağıdaki CONTEXT içindeki bilgiyi kullan.
- CONTEXT'te cevap yoksa uydurma: "Bu sorunun cevabı indekslenen kodda bulunmuyor." de.
- Kod sembollerinin adlarını CONTEXT'in dışından uydurma.
- Kısa cevap ver; dosya isimlerini ve satır aralıklarını zikret.

SORU: {question}

SEMBOL TABLOSU (doğrulanmış tanımlar; bunların dışını uydurma):
{symbols}

CONTEXT:
{context}
"""


def make_context(svc, intent: str, k: int):
    chunks = retrieve(svc, intent, k)
    syms = build_symbols(svc)
    fact_lines = []
    for n, ls in sorted(syms.items())[:40]:
        locs = ", ".join(l["path"] + ":" + str(l["start"]) for l in ls[:2])
        fact_lines.append("- " + n + " (" + locs + ")")
    facts = "\n".join(fact_lines) or "(boş)"
    parts = ["--- " + c["path"] + ":" + str(c["start"]) + "-" + str(c["end"]) +
             " (" + c["kind"] + ")\n" + c["text"] for c in chunks]
    ctx = "\n\n".join(parts) or "(eşleşen chunk yok)"
    return chunks, RAG_PROMPT.format(question=intent, symbols=facts, context=ctx)


# --------------------------- FastAPI uygulaması ---------------------------
class Q(BaseModel):
    intent: str
    k: int = 5
    file: str | None = None


class PatchReq(BaseModel):
    intent: str
    dry_run: bool = False


def build_app(svc: IndexService) -> FastAPI:
    app = FastAPI(title="IoC Architect API", docs_url="/docs")

    async def index():
        return HTMLResponse(HTML)

    async def status():
        return svc.status()

    async def files():
        return {"target": str(svc.target),
                "files": [{"path": r, "chunks": v["chunks"]}
                          for r, v in sorted(svc.state.items()) if v.get("chunks")]}

    async def file_content(path: str):
        p = (svc.target / path).resolve()
        if not str(p).startswith(str(svc.target) + os.sep) or not p.is_file():
            raise HTTPException(400, "geçersiz dosya yolu")
        return {"path": path, "content": p.read_text(encoding="utf-8", errors="replace")}

    async def chunks(page: int = 1, size: int = 20, path: str | None = None):
        if path:
            data = svc.col.get(where={"path": path}, include=["documents", "metadatas"])
        else:
            data = svc.col.get(include=["documents", "metadatas"])
        rows = sorted(zip(data["ids"], data["documents"], data["metadatas"]),
                      key=lambda r: (r[2]["path"], r[2]["start"]))
        total = len(rows)
        start = max(0, (page - 1) * size)
        sel = rows[start:start + size]
        return {"total": total, "page": page, "size": size,
                "has_more": start + size < total,
                "chunks": [{"id": i, "path": m["path"], "kind": m["kind"],
                            "start": m["start"], "end": m["end"], "text": d}
                           for i, d, m in sel]}

    async def context(q: Q):
        return {"query": q.intent, "k": q.k, "results": retrieve(svc, q.intent, q.k)}

    async def ask(q: Q):
        det = resolve_deterministic(svc, q.intent, q.file)
        if det:
            return det
        chunks_list, prompt = make_context(svc, q.intent, q.k)
        try:
            answer = _ollama_generate(prompt)
        except Exception as exc:  # ollama kapalıysa net hata
            raise HTTPException(503, f"lokal LLM erişilemedi ({OLLAMA_HOST}): {exc}")
        return {"answer": answer, "sources": chunks_list,
                "used_model": True, "model": LLM_MODEL, "resolution": "rag"}

    async def events():
        def gen():
            last = 0
            while True:
                evs = svc.events_since(last)
                if evs:
                    for e in evs:
                        yield "data: " + json.dumps(e) + "\n\n"
                    last = evs[-1]["id"]
                time.sleep(0.4)
        return StreamingResponse(gen(), media_type="text/event-stream")

    async def patch_run(q: PatchReq):  # P3: üret → sanity → apply → validate → rollback
        from p3.patch_loop import run_patch_loop
        if q.dry_run:  # bonus 2: diske dokunmadan önizleme (bonus/dryrun.py)
            try:
                from bonus.dryrun import run_dry_run
            except ImportError:
                raise HTTPException(503, "dry-run bonus'u kurulu değil (bonus/dryrun.py yok)")
            return run_dry_run(svc, q.intent)
        return run_patch_loop(svc, q.intent)

    # kanonik adlar + P1 uyumlu /api/* takma adları
    for get in [(index, "/", "/"), (status, "/status", "/api/status"),
                (files, "/files", "/api/files"), (file_content, "/file", "/api/file"),
                (chunks, "/chunks", "/api/chunks"), (events, "/events", "/api/events")]:
        fn, p1, p2 = get
        app.get(p1)(fn)
        app.get(p2)(fn)
    for post in [(context, "/context", "/api/context"), (ask, "/ask", "/api/ask"),
                 (patch_run, "/patch", "/api/patch")]:
        fn, p1, p2 = post
        app.post(p1)(fn)
        app.post(p2)(fn)
    try:  # bonus 1: /reindex (+takma ad) — bonus/reindex.py'den gelir
        from bonus.reindex import register_reindex
        register_reindex(app, svc)
    except ImportError:
        pass
    return app
