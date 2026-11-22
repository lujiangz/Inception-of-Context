"""IoC P1 çekirdeği: mantıksal chunking + kalıcı ChromaDB indeksi + artımlı diff."""
import ast
import hashlib
import json
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

import chromadb
from chromadb.config import Settings
import yaml

EMBEDDING_MODEL = "all-MiniLM-L6-v2 (chromadb default ONNX)"  # yerel; ilk indirmeden sonra offline
LLM_MODEL = "qwen2.5:3b"  # Ollama üzerinden lokal; soru-cevap (P2)
CODE_MODEL = os.environ.get("IOC_PATCH_MODEL", "qwen2.5-coder:3b")  # patch üretimi (P3)

SKIP_DIRS = {"node_modules", ".git", "dist", "build", "venv", ".venv", "__pycache__",
             ".chromadb", ".pytest_cache", ".mypy_cache", ".idea", ".vscode", "target"}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp", ".pdf", ".zip",
              ".gz", ".tgz", ".tar", ".rar", ".7z", ".so", ".dylib", ".dll", ".exe", ".bin",
              ".pyc", ".class", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4",
              ".mov", ".avi", ".sqlite", ".db", ".onnx", ".safetensors", ".gguf"}
CONFIG_EXT = {".yml", ".yaml", ".toml", ".ini", ".cfg", ".json"}
# Python dışı kod dosyalarında fonksiyon/sınıf başlangıçlarını yakalayan fallback regex
CODE_HEADER_RE = re.compile(
    r"^\s*((?:async\s+)?def\s|class\s|fn\s|func\s|function\s|public\s|static\s|export\s)")


# Verilen byte verisinin SHA-256 özetini alıp ilk 16 karakterlik kısa hash'ini döndürür (değişiklik tespiti için).
def sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


# Python kodunu AST (soyut sözdizimi ağacı) ile analiz edip modül, sınıf, fonksiyon ve sınıf içi metot chunk'larına ayırır.
def python_chunks(text: str):
    """AST bazlı: fonksiyon/sınıf/metot chunk'ları (dekoratörler dahil) + modül chunk'ı."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return regex_chunks(text, ".py")
    lines = text.splitlines()
    blocks = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            deco = getattr(node, "decorator_list", [])
            start = min([d.lineno for d in deco] + [node.lineno])
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            blocks.append((start, node.end_lineno, kind))
    blocks.sort()
    chunks = []
    pos = 0
    for start, end, kind in blocks:
        if start - 1 > pos:
            header = "\n".join(lines[pos:start - 1])
            if header.strip():
                chunks.append(("module", pos + 1, start - 1, header))
        chunks.append((kind, start, end, "\n".join(lines[start - 1:end])))
        pos = end
    rest = "\n".join(lines[pos:])
    if rest.strip():
        chunks.append(("module", pos + 1, len(lines), rest))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    deco = [d.lineno for d in method.decorator_list]
                    start = min(deco + [method.lineno])
                    chunks.append(("function", start, method.end_lineno,
                                   "\n".join(lines[start - 1:method.end_lineno])))
    return sorted(chunks, key=lambda c: (c[1], c[2]))


# Python dışı dosyaları (config, JS/Go vb. veya syntax hatalı Python) regex ve girinti/paragraf kurallarıyla mantıksal bloklara böler.
def regex_chunks(text: str, ext: str):
    """Fallback: config top-level blokları / fonksiyon-sınıf header'ları / boş satır paragrafları."""
    lines = text.splitlines()
    if ext in CONFIG_EXT:
        top = [i for i, l in enumerate(lines) if l.strip() and not l[0].isspace()]
        if not top:
            return []
        starts = top + [len(lines)]
        return [("config", top[i] + 1, starts[i + 1],
                 "\n".join(lines[top[i]:starts[i + 1]])) for i in range(len(top))]
    headers = [i for i, l in enumerate(lines) if CODE_HEADER_RE.match(l)]
    if not headers:
        out, pos = [], 0
        while pos < len(lines):
            if not lines[pos].strip():
                pos += 1
                continue
            j = pos
            while j < len(lines) and lines[j].strip():
                j += 1
            out.append(("block", pos + 1, j, "\n".join(lines[pos:j])))
            pos = j
        return out
    out = []
    if headers[0] > 0:
        pre = "\n".join(lines[:headers[0]])
        if pre.strip():
            out.append(("module", 1, headers[0], pre))
    for k, i in enumerate(headers):
        nxt = headers[k + 1] if k + 1 < len(headers) else len(lines)
        out.append(("function", i + 1, nxt, "\n".join(lines[i:nxt])))
    return out


# Dosya uzantısına göre hangi chunker'ın (Python için AST, diğerleri için regex) kullanılacağını seçer.
def chunk_text(text: str, ext: str):
    if ext == ".py":
        return python_chunks(text)
    return regex_chunks(text, ext)


# Dosyanın ilk 4 KB'ında null byte (\0) arayarak binary (ikili) dosya olup olmadığını tespit eder.
def is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return b"\0" in f.read(4096)
    except OSError:
        return True


# Hedef projedeki ioc.config.yml dosyasını okuyup varsa "skip" listesindeki hariç tutulacak dosya adlarını döndürür.
def _target_skips(target: Path) -> set:
    cfg = target / "ioc.config.yml"
    if not cfg.is_file():
        return set()
    try:
        data = yaml.safe_load(cfg.read_text(encoding="utf-8", errors="replace")) or {}
    except Exception:
        return set()
    if not isinstance(data, dict) or not isinstance(data.get("skip"), list):
        return set()
    return {str(x).replace("\\", "/").strip("/") for x in data["skip"] if isinstance(x, str)}


# Hedef dizini tarayarak yasaklı klasörleri, gizli/geçici dosyaları ve binary dosyaları eleyip indekslenecek dosyaları üretir.
def find_files(target: Path):
    skips = _target_skips(target)
    for root, dirs, names in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for n in sorted(names):
            p = Path(root) / n
            rel_posix = p.relative_to(target).as_posix()
            if p.name.startswith(".") or p.name.endswith(".ioc.tmp"):
                continue
            if rel_posix in skips or p.name in skips:
                continue
            if p.suffix.lower() in BINARY_EXT:
                continue
            if is_binary(p):
                continue
            yield p


class IndexService:
    """Kalıcı indeks; her güncelleme dosya-başına artımlı (chunk hash + dosya hash)."""

    # ChromaDB bağlantısını, state.json durum dosyasını, olay kuyruğunu ve thread kilidini başlatır.
    def __init__(self, target, db_path=None):
        self.target = Path(target).resolve()
        self.db_path = Path(db_path or os.environ.get("IOC_DB_PATH")
                            or self.target.parent / ".chromadb").resolve()
        self.db_path.mkdir(parents=True, exist_ok=True)
        # .chromadb her koşulda indeks dışı: hedefin içinde olsa bile klasör hariç tutulur
        SKIP_DIRS.add(self.db_path.name)
        self.lock = threading.RLock()
        self.client = chromadb.PersistentClient(
            path=str(self.db_path), settings=Settings(anonymized_telemetry=False))
        self.col = self.client.get_or_create_collection("ioc", metadata={"hnsw:space": "cosine"})
        self.state_path = self.db_path / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.events = deque(maxlen=200)
        self.event_version = 0
        self.dirty = threading.Event()

    # İndeksleme/silme olaylarını artan bir ID ve saat bilgisiyle canlı aktivite kuyruğuna (self.events) ekler.
    def log(self, kind, path, detail=""):
        self.event_version += 1
        self.events.append({"id": self.event_version, "t": time.strftime("%H:%M:%S"),
                            "kind": kind, "path": path, "detail": detail})

    # SSE (canlı aktivite akışı) için verilen son olay ID'sinden sonra gerçekleşen yeni olayları döndürür.
    def events_since(self, last: int) -> list:
        return [e for e in self.events if e["id"] > last]

    # Tek bir dosyanın hash'ini kontrol eder; dosya değiştiyse sadece o dosyanın eski chunk'larını silip yenilerini ChromaDB'ye ekler.
    def sync_file(self, rel: str, path: Path, silent: bool = False) -> bool:
        with self.lock:
            old = self.state.get(rel)
            data = path.read_bytes()
            h = sha16(data)
            if old and old.get("hash") == h:
                return False  # içerik birebir aynı → dokunma
            text = data.decode("utf-8", "replace")
            chunks = chunk_text(text, path.suffix.lower())
            self.col.delete(where={"path": rel})
            if chunks:
                self.col.add(
                    ids=[f"{rel}:{i}" for i in range(len(chunks))],
                    documents=[c[3] for c in chunks],
                    metadatas=[{"path": rel, "kind": c[0], "start": c[1], "end": c[2],
                                "hash": sha16(c[3].encode())} for c in chunks])
            was = (old or {}).get("chunks", 0)
            self.state[rel] = {"hash": h, "chunks": len(chunks)}
            if not silent and (old is None or was or chunks):
                self.log("indexed" if old is None or was == 0 else "updated", rel,
                         f"{was} -> {len(chunks)} chunk")
            return True

    # Hedef dizindeki tüm dosyaları gezip yalnızca eklenen/değişenleri günceller, silinenleri ChromaDB'den kaldırır (incremental reindex).
    def update_diff(self, silent: bool = False) -> list:
        """Tek artımlı geçir: yalnız değişen/eklenen dosyalar; silinen dosyanın chunk'ları DB'den düşer."""
        with self.lock:
            files = list(find_files(self.target))
            seen = set()
            changed = []
            for p in files:
                rel = str(p.relative_to(self.target))
                seen.add(rel)
                if self.sync_file(rel, p, silent=silent):
                    changed.append(rel)
            for rel in sorted(set(self.state) - seen):
                self.col.delete(where={"path": rel})
                del self.state[rel]
                if not silent:
                    self.log("deleted", rel, "removed from index")
                changed.append(f"- {rel}")
            if changed:
                self.state_path.write_text(json.dumps(self.state, indent=1, ensure_ascii=False))
            return changed

    # İstenen dosyanın hedef dizin dışına çıkmadığını (path traversal koruması) doğrulayarak metin içeriğini okur.
    def read_file(self, path: str) -> str:
        if not path:
            raise ValueError("geçersiz dosya yolu")
        p = (self.target / path).resolve()
        if not str(p).startswith(str(self.target) + os.sep) or not p.is_file():
            raise ValueError("geçersiz dosya yolu")
        return p.read_text(encoding="utf-8", errors="replace")

    # ChromaDB'deki chunk'ları (isteğe bağlı dosya filtreli ve sayfalamalı olarak) satır sırasına göre döndürür.
    def list_chunks(self, page: int = 1, size: int = 20, path: str | None = None) -> dict:
        with self.lock:
            if path:
                data = self.col.get(where={"path": path}, include=["documents", "metadatas"])
            else:
                data = self.col.get(include=["documents", "metadatas"])
        rows = sorted(zip(data["ids"], data["documents"], data["metadatas"]),
                      key=lambda r: (r[2]["path"], r[2]["start"], r[2]["end"]))
        total = len(rows)
        start = max(0, (page - 1) * size)
        sel = rows[start:start + size]
        return {"total": total, "page": page, "size": size,
                "has_more": start + size < total,
                "chunks": [{"id": i, "path": m["path"], "kind": m["kind"],
                            "start": m["start"], "end": m["end"], "text": d}
                           for i, d, m in sel]}

    # Dashboard Overview ve /status ucu için toplam chunk sayısı, dosyalar, modeller ve son olayların özetini üretir.
    def status(self) -> dict:
        with self.lock:
            files = [{"path": r, "chunks": v["chunks"]}
                     for r, v in sorted(self.state.items())]
            count = self.col.count()
        return {
            "target": str(self.target),
            "chunks": count,
            "files": files,
            "embedding_model": EMBEDDING_MODEL,
            "llm_model": LLM_MODEL,
            "code_model": CODE_MODEL,
            "events": list(self.events)[-50:][::-1],
        }

    # Arka planda hem dosya sistemi sinyaliyle (self.dirty) anında hem de 2 saniyede bir polling fallback ile update_diff çalıştırır.
    def watch(self, poll_seconds: float = 2.0):
        """İzleme döngüsü: fs event'i sinyalinde anında, aksi halde periyodik tarama.
        polling fallback aynı döngüde: Docker bind-mount event düşse bile hash-diff yakalar."""
        self.update_diff()

        def loop():
            while True:
                self.dirty.wait(poll_seconds)  # event ya da timeout → her iki yoldan da diff
                self.dirty.clear()
                try:
                    self.update_diff()
                except Exception as exc:  # poller asla ölmesin
                    self.log("error", "(watcher)", str(exc))

        t = threading.Thread(target=loop, daemon=True, name="ioc-watcher")
        t.start()
        return t


# Watchdog bir dosya olayı yakaladığında bu yolun izlenmesi gereken geçerli bir hedef dosya olup olmadığını kontrol eder.
def watched_path(target: Path, path) -> bool:
    try:
        rel = Path(path).relative_to(target)
    except ValueError:
        return False
    skips = _target_skips(target)
    rel_posix = rel.as_posix()
    return (not any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts)
            and not rel.name.endswith(".ioc.tmp")
            and rel.suffix.lower() not in BINARY_EXT
            and rel_posix not in skips and rel.name not in skips)


# Watchdog Observer'ı başlatır; hedef dizinde geçerli bir dosya değiştiğinde anında nudge (self.dirty.set) tetikler.
def start_observer(target: Path, nudge):
    """watchdog: fs event'lerini anında nudge'a çevirir. Yoksa saf polling devam eder."""
    try:
        from watchdog.observers import Observer
        from watchdog.events import FileSystemEventHandler
    except ImportError:
        return None
    import logging
    logging.getLogger("watchdog").setLevel(logging.ERROR)

    class Nudge(FileSystemEventHandler):
        def on_any_event(self, event):
            if getattr(event, "is_directory", False):
                return
            paths = [event.src_path]
            if hasattr(event, "dest_path"):
                paths.append(event.dest_path)
            if any(watched_path(target, p) for p in paths):
                nudge()

    obs = Observer(timeout=1)
    obs.schedule(Nudge(), str(target), recursive=True)
    obs.daemon = True
    obs.start()
    return obs
