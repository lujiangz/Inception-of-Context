"""IoC P2: Architect API + RAG (FastAPI).
Watcher ile aynı süreçte yaşar, aynı ChromaDB koleksiyonunu tek klientla paylaşır.
Uçlar: /status /files /file /chunks /context /ask /events (P1 uyumluluğu için /api/* takma adları da açık).
"""
import asyncio
import json
import os
import re
import sys
import threading
from contextlib import nullcontext
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from rank_bm25 import BM25Okapi

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from p1.dashboard import HTML  # 4 sekmeli tam dashboard: Overview, Files, Ask & Retrieve, Patch Loop
from p1.indexer import IndexService, LLM_MODEL

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")  # compose'da: http://ollama:11434
ASK_TIMEOUT = 300.0

# Python dışı sembol regex'leri yalnız bu uzantılarda çalışır (md/yml/json düzyazısı sahte sembol üretmesin)
CODE_EXT = {".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".rs", ".c", ".h", ".cpp", ".cs",
            ".kt", ".swift", ".php", ".scala"}
_patch_busy = threading.Lock()  # aynı anda tek gerçek patch döngüsü (snapshot/rollback yarışmasın)

DEF_RE = re.compile(r"^\s*(?:(?:async\s+)?def\s+(\w+)|class\s+(\w+))")
NON_PY_DEF_RE = re.compile(
    r"^\s*(?:(?:export|default|public|private|protected|static|final|abstract|async|pub)\s+)*"
    r"(?:(?:function|fn)\s+(\w+)|func\s+(?:\([^)]*\)\s*)?(\w+))")
TYPED_DEF_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract|override|suspend)\s+)+"
    r"(?:[\w$<>\[\],.?]+\s+)+(\w+)\s*\(")
STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "by", "from",
    "is", "are", "was", "were", "does", "do", "did", "there", "here", "any", "some",
    "this", "that", "these", "those", "we", "you", "it", "have", "has", "contain",
    "contains", "define", "defined", "include", "includes", "exist", "exists",
    "named", "called", "function", "functions", "method", "methods", "class", "classes",
    "file", "files", "code", "codebase", "project", "repo", "repository", "indexed",
    "bu", "şu", "su", "o", "bir", "herhangi", "böyle", "boyle",
    "fonksiyon", "fonksiyonu", "fonksiyonlar", "metod", "metodu", "metot", "metotlar",
    "sınıf", "sınıfı", "sinif", "sinifi", "sembol", "tanım", "tanim",
    "var", "varmi", "mi", "mı", "mu", "mü", "bulunuyor", "bulunan", "mevcut",
    "adında", "adinda", "adlı", "adli", "isimli", "isminde", "diye", "olarak",
    "ne", "neler", "nelerdir", "hangi", "hangileri", "kac", "kaç",
    "dosya", "dosyada", "dosyasında", "dosyasinda", "dosyadaki", "dosyasındaki",
    "içinde", "icinde", "içerisinde", "için", "icin", "kodda", "kod",
    "projede", "proje", "indekste", "indeksli", "indekslenen", "hedefte", "hedef",
    "uygulamada", "sistemde",
}


def _corpus(svc):
    lock = getattr(svc, "lock", None)
    if lock:
        with lock:
            data = svc.col.get(include=["documents", "metadatas"])
    else:
        data = svc.col.get(include=["documents", "metadatas"])
    return {i: (d, m) for i, d, m in
            zip(data["ids"], data["documents"], data["metadatas"])}


def build_symbols(svc):
    """Deterministik sembol tablosu: fonksiyon/sınıf/metot tanımları → {ad: [konum]}.
    İsim soruları modelden ÖNCE burada çözülür (halüsinasyon koruması)."""
    syms = {}
    for _, (doc, meta) in _corpus(svc).items():
        ext = Path(meta["path"]).suffix.lower()
        if ext != ".py" and ext not in CODE_EXT:
            continue
        for n, line in enumerate(doc.splitlines()):
            m = DEF_RE.match(line) if ext == ".py" else None
            is_class = bool(m and m.group(2))
            if not m and ext != ".py":
                m = NON_PY_DEF_RE.match(line) or TYPED_DEF_RE.match(line)
            if m:
                name = next(g for g in m.groups() if g)
                loc = {"path": meta["path"], "kind": "class" if is_class else "function",
                       "start": meta["start"] + n, "end": meta["start"] + n}
                if loc not in syms.setdefault(name, []):
                    syms[name].append(loc)
    return syms


def _file_matches(path: str, asked: str) -> bool:
    path = path.replace("\\", "/")
    asked = asked.replace("\\", "/")
    asked = asked[2:] if asked.startswith("./") else asked
    return path == asked or ("/" not in asked and Path(path).name == asked)


def retrieve(svc, intent: str, k: int, file: str | None = None):
    """ChromaDB kanonik arama + küçük BM25 re-ranker (in-memory).
    Aday havuzu = chroma top-(4k) + sorgu token'ını birebir içeren tüm chunk'lar
    (identifier aramaları semantik aramada kaybolmasın diye). Seçim BM25, gösterim similarity sırasıyla."""
    full_corpus = _corpus(svc)
    if not full_corpus:
        return []
    corpus = ({i: v for i, v in full_corpus.items() if _file_matches(v[1]["path"], file)}
              if file else full_corpus)
    if not corpus:
        return []
    k = max(1, min(int(k), 20))
    limit = min(len(corpus), max(4 * k, 20))
    with (getattr(svc, "lock", None) or nullcontext()):  # eşzamanlı istek/watcher yazımıyla çakışmasın
        q = svc.col.query(query_texts=[intent], n_results=len(full_corpus))
    cand = [i for i in q["ids"][0] if i in corpus][:limit]
    sim = {i: 1.0 - d for i, d in zip(q["ids"][0], q["distances"][0]) if i in corpus}
    toks = re.findall(r"\w+", intent.lower())
    extra = [i for i, (doc, _) in corpus.items()
             if i not in cand and any(t in doc.lower() for t in toks)]
    pool = list(dict.fromkeys(cand + extra[:100]))
    if not pool:
        return []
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
TR_CHARS_RE = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
TR_WORDS_RE = re.compile(
    r"\b(var|varmi|hangi|hangileri|neler\w*|listele\w*|dosya\w*|fonksiyon\w*|"
    r"metot\w*|metod\w*|sinif\w*|adinda|adli|isimli|isminde|bulunuyor|mevcut)\b", re.I)
PRESENCE_Q = re.compile(
    r"(?:\b(?:var\s*m[ıi]|varmi|bulunuyor\s*mu|mevcut\s*mu|exists?|is\s+there|are\s+there)\b"
    r"|\b(?:does|do)\b.*\b(?:have|contain|define|include|exist)\b)", re.I | re.S)
LISTING_Q = re.compile(
    r"(?:\b(?:hangi|which|what|neler\w*|hangileri\w*|listele)\b.*"
    r"\b(?:fonksiyon|function|metod|metot|method|sınıf|sinif|class|classes|sembol|tanım)"
    r"|\b(?:fonksiyon|function|metod|metot|method|sınıf|sinif|class|classes|sembol|tanım)\w*\b.*"
    r"\b(?:neler\w*|hangileri\w*|listele\w*)\b"
    r"|(?:^\s*(?:please\s+|can\s+you\s+)?|\b)list\s+(?:all\s+|the\s+|every\s+)?"
    r"(?:functions?|methods?|classes|symbols?|definitions?)\b)", re.I | re.S)
FILE_MENTION = re.compile(r"\b[\w\-./\\]+\.\w+\b")
EXPLICIT_SYM_PATTERNS = [
    re.compile(r"[`'\"]([A-Za-z_]\w*)[`'\"]"),
    re.compile(r"\b([A-Za-z_]\w*)\s+(?:adında|adinda|adlı|adli|isimli|isminde|diye)\b", re.I),
    re.compile(r"\b(?:named|called)\s+([A-Za-z_]\w*)\b", re.I),
    re.compile(r"\b([A-Za-z_]\w*)\s+(?:fonksiyonu?|metodu?|metot|metod|sınıfı?|sinifi?|"
               r"function|method|class)\b", re.I),
    re.compile(r"\b(?:fonksiyon|metot|metod|sınıf|sinif|function|method|class)\s+"
               r"([A-Za-z_]\w*)\b", re.I),
]


def _is_tr(query: str) -> bool:
    return bool(TR_CHARS_RE.search(query) or TR_WORDS_RE.search(query))


def _extract_symbol_name(symbol_query: str, syms: dict) -> str:
    for pat in EXPLICIT_SYM_PATTERNS:
        for m in pat.finditer(symbol_query):
            cand = m.group(1)
            if cand.lower() not in STOPWORDS:
                return cand
    tokens = [t for t in re.findall(r"[A-Za-z_]\w*", symbol_query)
              if t.lower() not in STOPWORDS]
    for t in tokens:
        if t in syms:
            return t
    return tokens[0] if tokens else "?"


def resolve_deterministic(svc, query: str, file: str | None = None):
    """Var/yok ve genel/dosya bazlı listeleme soruları model OLMADAN çözülür.
    None dönerse soru RAG'a (retrieve-then-generate) gider."""
    syms = build_symbols(svc)
    low = query.lower()
    tr = _is_tr(query)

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
        name = _extract_symbol_name(symbol_query, syms)
        if name in syms:
            locs = [l for l in syms[name] if not mfile or _file_matches(l["path"], mfile)]
            if locs:
                parts = [l["path"] + ":" + str(l["start"]) for l in locs]
                ans = (f"Evet, `{name}` tanımlı: {', '.join(parts)}" if tr
                       else f"Yes, `{name}` is defined: {', '.join(parts)}")
                return {"answer": ans, "sources": [dict(l, name=name) for l in locs],
                        "used_model": False, "resolution": "symbol-table"}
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


def make_context(svc, intent: str, k: int, file: str | None = None):
    chunks = retrieve(svc, intent, k, file=file)
    syms = build_symbols(svc)
    fact_lines = []
    for n, ls in sorted(syms.items()):
        filtered = [l for l in ls if not file or _file_matches(l["path"], file)]
        if filtered:
            locs = ", ".join(l["path"] + ":" + str(l["start"]) for l in filtered[:2])
            fact_lines.append("- " + n + " (" + locs + ")")
        if len(fact_lines) >= 40:
            break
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
    k: int = 8
    max_attempts: int = 3
    dry_run: bool = False


def build_app(svc: IndexService) -> FastAPI:
    app = FastAPI(title="IoC Architect API", docs_url="/docs")

    async def index():
        return HTMLResponse(HTML)

    def status():
        return svc.status()

    def files():
        st = svc.status()
        return {"target": st["target"], "files": st["files"]}

    def file_content(path: str):
        try:
            content = svc.read_file(path)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"path": path, "content": content}

    def chunks(page: int = 1, size: int = 20, path: str | None = None):
        return svc.list_chunks(page=page, size=size, path=path)

    def context(q: Q):
        return {"query": q.intent, "k": q.k,
                "results": retrieve(svc, q.intent, q.k, file=q.file)}

    def ask(q: Q):
        det = resolve_deterministic(svc, q.intent, q.file)
        if det:
            return det
        chunks_list, prompt = make_context(svc, q.intent, q.k, file=q.file)
        try:
            answer = _ollama_generate(prompt)
        except Exception as exc:  # ollama kapalıysa net hata
            raise HTTPException(503, f"lokal LLM erişilemedi ({OLLAMA_HOST}): {exc}")
        return {"answer": answer, "sources": chunks_list,
                "used_model": True, "model": LLM_MODEL, "resolution": "rag"}

    async def events(request: Request):
        async def gen():
            yield ": connected\n\n"
            last = 0
            ticks = 0
            while not await request.is_disconnected():
                evs = svc.events_since(last)
                if evs:
                    for e in evs:
                        yield "data: " + json.dumps(e) + "\n\n"
                    last = evs[-1]["id"]
                    ticks = 0
                else:
                    ticks += 1
                    if ticks >= 25:
                        yield ": keepalive\n\n"
                        ticks = 0
                await asyncio.sleep(0.4)
        return StreamingResponse(
            gen(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def patch_run(q: PatchReq):  # P3: üret → sanity → apply → validate → rollback
        from p3.patch_loop import run_patch_loop
        # `def` handler: FastAPI threadpool'unda koşar → dakikalarca süren üretim event loop'u
        # (SSE, dashboard, /status) bloklamaz.
        k = max(1, min(int(q.k), 20))
        max_iter = max(1, min(int(q.max_attempts), 3))
        if q.dry_run:  # bonus 2: diske dokunmadan önizleme (bonus/dryrun.py)
            try:
                from bonus.dryrun import run_dry_run
            except ImportError:
                raise HTTPException(503, "dry-run bonus'u kurulu değil (bonus/dryrun.py yok)")
            return run_dry_run(svc, q.intent, max_iter=max_iter, k=k)
        if not _patch_busy.acquire(blocking=False):
            raise HTTPException(409, "başka bir patch döngüsü çalışıyor; bitmesini bekleyin")
        try:
            return run_patch_loop(svc, q.intent, max_iter=max_iter, k=k)
        finally:
            _patch_busy.release()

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
