"""IoC P3: üret → sanity → uygula → valide et → (başarısızsa) rollback döngüsü.
Patch YAPISAL JSON'dır (asla free-text/diff):
    {"summary": str, "files": [{"path": str, "op": "create|modify|delete", "content": str}]}
Apply atomiktir: her dosya önce `*.ioc.tmp`'ye yazılır, hepsi hazır olunca `os.replace`.
Rollback döngü başındaki hedefi **birebir** geri koyar (hedef ağacın tam snapshot'u alınır).
"""
import ast
from collections import Counter
from contextlib import nullcontext
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import httpx
import yaml

from p1.indexer import PATCH_MODEL, find_files

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
MAX_ITER = 3
GEN_TIMEOUT = 300.0
VALIDATE_TIMEOUT = 180.0

# P2/P3 retrieval marker'ları içeriğe sızarsa sert red
MARKERS = ("CONTEXT:", "SEMBOL TABLOSU", "SORU:", "[eşleşen chunk yok]",
           "(eşleşen chunk yok)", "TAM DOSYA ", "İlgili chunk'lar:")
# retrieval chunk başlığı: "--- yol:başlangıç-bitiş (tür)" — çıplak "--- " (YAML/yorum) marker sayılmaz
CHUNK_HEADER_RE = re.compile(r"^--- \S+:\d+-\d+ \(\w+\)", re.M)
NULLISH = {"", "none", "null"}
NON_PY_CODE_EXT = {".js", ".ts", ".jsx", ".tsx", ".go", ".java", ".rs", ".c", ".cpp", ".cs"}
BRACE_STUB_RE = re.compile(
    r"(?:function\s+(\w+)|fn\s+(\w+)|func\s+(?:\([^)]*\)\s*)?(\w+))\s*\([^)]*\)"
    r"(?:\s*[^{;\n]*)?\{\s*(?:return(?:\s+(?:null|nil|undefined))?\s*;?\s*)?\}",
    re.S)


# ----------------------------------------------------------------- sanity
def _inside_target(svc, rel: str) -> bool:
    p = (svc.target / rel).resolve()
    return bool(rel) and not rel.startswith(("/", "\\")) and ".." not in Path(rel).parts \
        and str(p).startswith(str(svc.target) + os.sep)


def _stub_defs(content: str) -> list:
    """Sadece stub gövdeli fonksiyon adları (pass / ... / return / return None)."""
    stubs = []
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            core = [s for s in node.body if not (
                isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                and isinstance(s.value.value, str))]
            stub = all(
                isinstance(s, ast.Pass)
                or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                    and (s.value.value is None or s.value.value is ...))
                or (isinstance(s, ast.Return) and (s.value is None
                    or (isinstance(s.value, ast.Constant) and s.value.value is None)))
                for s in core)
            if stub:
                stubs.append(node.name)
    return stubs


def _non_py_stubs(content: str, ext: str) -> list:
    if ext not in NON_PY_CODE_EXT:
        return []
    return [next(g for g in m.groups() if g) for m in BRACE_STUB_RE.finditer(content)]


def _imported_symbols(code: str) -> set | None:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name.split(".")[0]).strip())
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add((alias.asname or alias.name).strip())
    return names


def sanity_check(svc, patch: dict) -> str | None:
    """Sert kontroller: her geçersizlik patch'i BÜTÜNÜYLE reddeder (uyarı değil)."""
    if not isinstance(patch, dict):
        return "patch bir JSON objesi olmalı"
    files = patch.get("files")
    if not isinstance(files, list) or not files:
        return "patch'te dosya listesi boş"
    if not isinstance(patch.get("summary"), str) or not patch.get("summary", "").strip():
        return "summary alanı (kısa açıklayıcı) zorunlu"
    if len(files) > 3:
        return f"tek patch en fazla 3 dosyaya dokunur ({len(files)} var)"
    seen_paths = set()
    for f in files:
        if not isinstance(f, dict):
            return "files elemanları obje olmalı"
        path, op = f.get("path"), f.get("op")
        if op not in ("create", "modify", "delete"):
            return f"geçersiz op: {op!r}"
        if not isinstance(path, str) or not _inside_target(svc, path):
            return f"hedef dışı/geçersiz yol: {path!r}"
        norm_rel = Path(path).as_posix()
        if norm_rel in seen_paths:
            return f"aynı dosya patch içinde birden fazla kez geçemez: {path}"
        seen_paths.add(norm_rel)
        if norm_rel == "ioc.config.yml":
            return "ioc.config.yml patch ile değiştirilemez"
        content = f.get("content")
        if op != "delete" and (not isinstance(content, str) or content.strip().lower() in NULLISH):
            return f"{path}: içerik 'None'/'null'/boş olamaz"
        target = svc.target / path
        if op == "create":
            if target.exists() or target.is_symlink():
                return f"zaten var olan dosya create edilemez: {path}"
            if content and not target.parent.is_dir():
                return f"{path}: üst dizin mevcut değil"
        elif op in ("modify", "delete"):
            if not target.is_file():
                return f"bulunmayan dosyaya {op}: {path}"
        old = (target.read_text(encoding="utf-8", errors="replace")
               if op == "modify" and target.is_file() else None)
        if content and (any(m in content for m in MARKERS) or CHUNK_HEADER_RE.search(content)):
            return f"{path}: retrieval marker sızması tespit edildi (sert red)"
        if old and path.endswith(".py"):
            old_names, new_names = _imported_symbols(old), _imported_symbols(content)
            if old_names and new_names is not None:  # yeni içerik derlenmiyorsa validatör yakalar
                missing = sorted(n for n in old_names - new_names
                                 if re.search(r"\b" + re.escape(n) + r"\b", content))
                if missing:
                    return f"{path}: modify orijinal import'u düşürdü: {', '.join(missing)}"
        if content:
            ext = Path(path).suffix.lower()
            find = _stub_defs if ext == ".py" else lambda c: _non_py_stubs(c, ext)
            # yalnız patch'in EKLEDİĞİ stub'lar reddedilir; dosyada önceden var olanlar sayılmaz
            stubs = list((Counter(find(content)) - Counter(find(old or ""))).elements())
            if stubs:
                return f"{path}: stub gövde tanımı yasak ({', '.join(stubs)})"
        if old and len(content) < 0.4 * len(old):
            return f"{path}: dosya %60'tan fazla küçültülmez"
    return None


# ----------------------------------------------------------------- apply
def snapshot_files(svc, patch: dict) -> dict:
    """Dokunulacak her dosyanın loop-başı durumunun birebir kopyası (yoksa None)."""
    snap = {}
    for f in patch["files"]:
        if f["path"] in snap:
            continue
        p = svc.target / f["path"]
        try:
            snap[f["path"]] = p.read_bytes()
        except FileNotFoundError:
            snap[f["path"]] = None
    return snap


def _db_inside_target(svc) -> Path | None:
    db_path = getattr(svc, "db_path", None)
    if db_path and Path(db_path).resolve().is_relative_to(svc.target):
        return Path(db_path).resolve()
    return None


def snapshot_target(svc):
    """Validatör artıkları ve izinler dahil hedefin tamamını geçici dizinde sakla."""
    tmp = tempfile.TemporaryDirectory(prefix="ioc-rollback-")
    backup = Path(tmp.name) / "target"
    db_in = _db_inside_target(svc)
    ignore = (shutil.ignore_patterns(db_in.name) if db_in else None)
    try:
        shutil.copytree(svc.target, backup, symlinks=True, ignore=ignore)
    except Exception:
        tmp.cleanup()
        raise
    return tmp, backup


def _new_tmp(path: Path, data: bytes) -> Path:
    """Önceden yerleştirilmiş symlink'i takip etmeyen güvenli geçici dosya."""
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".ioc.tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        if path.exists():
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def apply_patch(svc, patch: dict):
    """Atomik: create/modify önce benzersiz *.ioc.tmp'lere yazılır, sonra os.replace."""
    tmps = []
    try:
        for f in patch["files"]:
            p = svc.target / f["path"]
            if f["op"] in ("create", "modify"):
                tmps.append((_new_tmp(p, f["content"].encode("utf-8")), p))
        for f in patch["files"]:
            if f["op"] == "delete":
                (svc.target / f["path"]).unlink()
        for tmp, dest in tmps:
            os.replace(tmp, dest)  # aynı diskte atomik
    finally:
        for tmp, _ in tmps:
            tmp.unlink(missing_ok=True)  # kalıntı bırakma


def rollback(svc, backup: Path):
    """Validatörün eklediği dosyaları sil; içerikleri ve izinleri snapshot'tan geri koy."""
    db_in = _db_inside_target(svc)
    for root, dirs, files in os.walk(svc.target, topdown=False, followlinks=False):
        root_p = Path(root)
        if db_in and (root_p == db_in or root_p.is_relative_to(db_in)):
            continue
        for name in dirs + files:
            p = root_p / name
            if db_in and p == db_in:
                continue
            original = backup / p.relative_to(svc.target)
            if p.is_symlink() or original.is_symlink():
                if p.is_symlink() or p.is_file():
                    p.unlink()
                elif p.is_dir():
                    shutil.rmtree(p)
            elif not original.exists():
                if p.is_file():
                    p.unlink()
                elif p.is_dir():
                    shutil.rmtree(p)
    shutil.copytree(backup, svc.target, symlinks=True, dirs_exist_ok=True)
    shutil.copystat(backup, svc.target)
    svc.update_diff(silent=True)
    svc.log("rollback", "(patch-loop)", "hedef dizin eski durumuna döndü")


# ----------------------------------------------------------------- validate
def load_validator(svc):
    cfg = svc.target / "ioc.config.yml"
    if not cfg.is_file():
        return None, "ioc.config.yml bulunamadı"
    try:
        data = yaml.safe_load(cfg.read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return None, f"ioc.config.yml okunamadı: {exc}"
    if not isinstance(data, dict):
        return None, "ioc.config.yml bir obje içermeli"
    cmd = data.get("validate")
    if not cmd or not isinstance(cmd, str):
        return None, "ioc.config.yml'de 'validate' anahtarı yok"
    return cmd, None


def validate(svc, patch: dict, cmd: str | None = None):
    if cmd is None:
        cmd, err = load_validator(svc)
        if err:
            return False, err
    rel = [f["path"] for f in patch["files"] if f["op"] != "delete"]
    if "py_compile" in cmd and "{files}" in cmd:
        rel = [p for p in rel if p.endswith(".py")]
        if not rel:
            rel = [str(p.relative_to(svc.target)) for p in find_files(svc.target)
                   if p.suffix.lower() == ".py"]
        if not rel:
            return True, "derlenecek .py dosyası yok"
    elif not rel and "{files}" in cmd:
        rel = [str(p.relative_to(svc.target)) for p in find_files(svc.target)
               if p.suffix.lower() == ".py"]
    env = os.environ.copy()
    py_dir = str(Path(sys.executable).parent)
    env["PATH"] = py_dir + os.pathsep + env.get("PATH", "")
    try:
        quoted_files = " ".join(shlex.quote(p) for p in rel)
        cmd2 = cmd.replace("{files}", quoted_files)
        if any(op in cmd for op in ("&&", "||", ";", "|")):
            cmd_shell = re.sub(r"(?<![\w./-])python3?(?=\s|$)",
                               shlex.quote(sys.executable), cmd2)
            r = subprocess.run(cmd_shell, shell=True, cwd=svc.target, env=env,
                               capture_output=True, text=True, timeout=VALIDATE_TIMEOUT)
        else:
            tokens = shlex.split(cmd2)
            if not tokens:
                return False, "validator komutu boş"
            if tokens[0] in ("python", "python3"):  # aynı ortam: mevcut interpreter
                tokens[0] = sys.executable
            r = subprocess.run(tokens, cwd=svc.target, env=env, capture_output=True,
                               text=True, timeout=VALIDATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"validator {VALIDATE_TIMEOUT}s'de bitmedi"
    except (OSError, ValueError) as exc:
        return False, f"validator çalıştırılamadı: {exc}"
    out = (r.stdout + r.stderr).strip()[-2000:]
    return r.returncode == 0, out or f"validator rc={r.returncode}"


# ----------------------------------------------------------------- üretim
def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|```\s*$", "", text)
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("çıktı JSON obje içermiyor")
    body = text[a:b + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        pass
    try:  # küçük modeller string içine ham satır sonu koyar → strict=False bunu kabul eder
        return json.loads(body, strict=False)
    except json.JSONDecodeError:
        pass
    # Onarım 1: klasik hata — docstring'deki """ kaçışsız → '''e çevir
    try:
        return json.loads(body.replace('"""', "'''"), strict=False)
    except json.JSONDecodeError:
        pass
    # Onarım 2: model content'i JSON-string yerine `""" ... """` bloğu olarak açmış
    i = max(body.find('"content"'), body.find('"code"'))
    if i < 0:
        raise ValueError("content/code alanı bulunamadı")
    j = body.find('"""', i)
    k = body.rfind('"""')
    if j >= 0 and k > j:
        middle = body[j + 3:k].strip("\n")
        return json.loads(body[:j] + json.dumps(middle) + body[k + 3:], strict=False)
    # Onarım 3: kod içindeki kaçırılmamış çift tırnaklar (f"{x["id"]}" vb.). Alan nesnedeki son alan
    # ise değeri "son tırnağa kadar" al, içteki çıplak tırnakları kaçır.
    q = body.find('"', body.find(":", i) + 1)
    tail = re.search(r'"(\s*\}[\s\]\}]*)$', body)
    if q < 0 or not tail or tail.start() <= q:
        raise ValueError("onarılabilir JSON kalıbı bulunamadı")
    inner = re.sub(r'(?<!\\)"', r'\\"', body[q + 1:tail.start()])
    try:
        value = json.loads('"' + inner + '"', strict=False)
        return json.loads(body[:q] + json.dumps(value) + body[tail.start() + 1:], strict=False)
    except json.JSONDecodeError:
        raise ValueError("onarılabilir JSON kalıbı bulunamadı")


def _inventory(svc, intent, k=8):
    from p2.api import retrieve, build_symbols  # geç import: döngüsel zincir yok
    chunks = retrieve(svc, intent, k)
    syms = build_symbols(svc)
    return chunks, syms


# ----------------------------------------------------------------- ekleme modu
SELF_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+\w+\(\s*self\b")


def _find_anchor(tree, after: str):
    """`after` = 'ad' ya da 'Sinif.ad' → (ast düğümü, aday adlar)."""
    names, hits = [], []
    want = after.split(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for m in node.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.append(f"{node.name}.{m.name}")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.name == want[-1]:
            hits.append(node)
    if len(want) == 2:  # Sinif.metot: yalnız o sınıfın gövdesindekini kabul et
        cls = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == want[0]]
        hits = [m for c in cls for m in c.body if getattr(m, "name", None) == want[1]]
    return (hits[0] if hits else None), sorted(set(names))


def _norm_anchor(after) -> str:
    """'def remove(self, tid):' / 'class TaskStore:' / 'add()' → 'remove' / 'TaskStore' / 'add'."""
    after = after.strip() if isinstance(after, str) else ""
    m = re.match(r"^(?:async\s+)?(?:def|class)\s+(\w+)", after) \
        or re.match(r"^([\w.]+)\s*(?:\(.*\))?\s*:?\s*$", after)
    return m.group(1) if m else after


def _insert_code(old: str, path: str, after, code: str) -> str:
    """Mevcut dosyaya YALNIZ yeni kod ekler; dosyanın geri kalanı bayt-bayt korunur."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("insert modu: 'code' boş olamaz")
    code = textwrap.dedent(code.strip("\n")).rstrip()
    lines = old.splitlines()
    at, indent, gap = len(lines), 0, 2  # varsayılan: dosya sonu
    raw_after = after.strip() if isinstance(after, str) else ""
    after = raw_after if not path.endswith(".py") else _norm_anchor(after)
    if path.endswith(".py"):
        try:
            tree = ast.parse(old)
        except SyntaxError as exc:
            raise ValueError(f"{path}: mevcut dosya ayrıştırılamıyor ({exc.msg})")
        if after and after.upper() != "END":
            node, names = _find_anchor(tree, after)
            if node is None:
                raise ValueError(f"insert_after bulunamadı: {after!r}; geçerli adlar: "
                                 + ", ".join(names[:30]))
            at, indent = node.end_lineno, node.col_offset
            gap = 1 if indent else 2
            if isinstance(node, ast.ClassDef) and SELF_DEF_RE.match(code.splitlines()[0]):
                indent, gap = node.col_offset + 4, 1  # `self` metodu sınıfın İÇİNE girer
        elif SELF_DEF_RE.match(code.splitlines()[0]):  # `self` metodu → son sınıfın sonuna
            classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
            if classes:
                at, indent, gap = classes[-1].end_lineno, classes[-1].col_offset + 4, 1
    elif after and after.upper() != "END":
        idx = [i for i, l in enumerate(lines) if l.strip() == after]
        if not idx:
            raise ValueError(f"insert_after satırı bulunamadı: {after!r}")
        at, gap = idx[0] + 1, 1
    pad = " " * indent
    block = [(pad + l if l.strip() else "") for l in code.splitlines()]
    new = lines[:at] + [""] * gap + block + lines[at:]
    if at < len(lines) and lines[at].strip():  # sonraki blokla arasında boşluk
        new[at + gap + len(block):at + gap + len(block)] = [""] * gap
    out = "\n".join(new) + "\n"
    if path.endswith(".py"):
        try:
            ast.parse(out)
        except SyntaxError as exc:
            raise ValueError(f"{path}: eklenen kod derlenmiyor: {exc.msg} (satır {exc.lineno})")
    return out


# mevcut kodu DEĞİŞTİRMEYİ gerektiren istekler: yalnız-ekleme "başarılı" görünür ama isteği karşılamaz
REWRITE_INTENT_RE = re.compile(
    r"\b(?:rename|replace|refactor)\w*|yeniden\s+adland\w*|yerine\s+koy\w*|\bdeğiştir\w*", re.I)


def _expand_inserts(svc, patch, intent: str = ""):
    """`modify` + insert_after/code → tam dosya içeriği. Nihai patch yine {path, op, content}."""
    if not isinstance(patch, dict) or not isinstance(patch.get("files"), list):
        return patch
    if intent and REWRITE_INTENT_RE.search(intent) and any(
            isinstance(f, dict) and "code" in f and not f.get("content") for f in patch["files"]):
        raise ValueError("bu istek MEVCUT kodu değiştirmeyi gerektiriyor; insert_after/code yalnız "
                         "ekler ve eski kodu bırakır — op=modify için TAM 'content' ver")
    for f in patch["files"]:
        if isinstance(f, dict) and f.get("op") == "create" and "code" in f \
                and not f.get("content") and isinstance(f["code"], str):
            f["content"] = f.pop("code").strip("\n") + "\n"  # create: code == tam içerik
            f.pop("insert_after", None)
            continue
        if not (isinstance(f, dict) and f.get("op") == "modify" and "code" in f
                and not f.get("content")):
            continue
        path = f.get("path")
        if not isinstance(path, str) or not _inside_target(svc, path):
            continue  # geçersiz yolu sanity reddeder
        if not (svc.target / path).exists() and isinstance(f.get("code"), str):
            # var olmayan dosyaya "ekleme" = yeni dosya oluşturma niyeti
            f["op"], f["content"] = "create", textwrap.dedent(f.pop("code").strip("\n")).rstrip() + "\n"
            f.pop("insert_after", None)
            continue
        if not (svc.target / path).is_file():
            continue
        old = (svc.target / path).read_text(encoding="utf-8", errors="replace")
        f["content"] = _insert_code(old, path, f.get("insert_after"), f["code"])
        f.pop("code", None)
        f.pop("insert_after", None)
    return patch


GEN_PROMPT = """KOD ASİSTANI. Kullanıcı isteği için YAPISAL JSON PATCH üret.
ÇOK ÖNEMLİ: Çıktın TEK OLARAK aşağıdaki şemada geçerli bir JSON objesi olmalı —
markdown yok, açıklama yok, kod çiti yok, diff yok.

ŞEMA:
{{"summary": "<kısa açıklama>", "files": [
  {{"path": "<hedefe göreli yol>", "op": "create|modify|delete", "content": "<TAM dosya içeriği>"}}
]}}
MEVCUT dosyaya YENİ fonksiyon/metot EKLEMEK için "content" yerine şunu ver:
  {{"path": "<yol>", "op": "modify", "insert_after": "<mevcut fonksiyon/metot/sınıf adı ya da END>",
    "code": "<YALNIZCA eklenecek yeni kod>"}}

KURALLAR:
- insert_after + code YALNIZ yeni kod eklemek içindir; yeniden adlandırma/değiştirme/silme için
  KULLANMA (eski kod kalır) — onlarda tam "content" ver.
- Yeni kod eklemek için insert_after + code TERCİH EDİLİR: dosyanın geri kalanını yeniden YAZMA
  (kopyalama hatası yapılır). "code" yalnız yeni bloğu içerir; girintiyi sistem ayarlar.
- op=modify (mevcut satırları DEĞİŞTİRMEN gerekiyorsa): dosyanın TAM yeni içeriğini ver (eskisiyle birleştirilmiş hal).
  "TAM DOSYA" bölümündeki gerçek metinden başla: import'lar ve üst bilgiler
  dosya başından ASLA düşmez; yalnızca istenen değişikliği yap.
- op=create: dosya mevcut OLMAMALI; "content" alanında tam ve işlevsel içerik (insert_after/code KULLANMA).
- op=delete: content "" olsun.
- Stub gövde (pass/.../return None), placeholder, TODO yasaktır.
- En fazla 3 dosya.
- Yalnızca mevcut kod tabanını genişlet/düzelt; UZAK kütüphane ekleme.
- JSON KAÇIŞ KURALLARI (kritik): "content" alanı geçerli bir JSON dizesi olmalı —
  içeride kalan tüm çift tırnak \\" kaçışıyla yazılmalı. Kolaylık için Python
  docstringlerinden kaçın veya üçlü tek tırnak (''') kullan.

Mevcut kod tabanı:
{code}

KULLANICI İSTEĞİ: {intent}
{history}"""


def _ollama_raw(prompt: str) -> str:
    resp = httpx.post(f"{OLLAMA_HOST}/api/generate",
                      json={"model": PATCH_MODEL, "prompt": prompt, "stream": False},
                      timeout=GEN_TIMEOUT)
    resp.raise_for_status()
    return resp.json()["response"]


def generate(svc, intent: str, history: list, k: int = 8) -> dict:
    chunks, syms = _inventory(svc, intent, k=k)
    parts = []
    for c in chunks:
        parts.append("--- " + c["path"] + ":" + str(c["start"]) + "-" + str(c["end"])
                     + " (" + c["kind"] + ")\n" + c["text"])
    body = "\n\n".join(parts) or "(eşleşen chunk yok)"
    # TAM DOSYA bölümü: retrieve edilen dosyaların başı (import'lar) görünmesin diye
    # model dosya başını uydurup düşürüyor — küçük dosyalarda gerçek metni ver.
    seen, fulls = set(), []
    for c in chunks:
        p = c["path"]
        if p in seen or not p.endswith((".py", ".yml", ".yaml")):
            continue
        seen.add(p)
        try:
            t = (svc.target / p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if 0 < len(t) <= 6000:
            fulls.append("TAM DOSYA " + p + ":\n" + t)
        if len(fulls) >= 2:
            break
    sym_lines = [f"- {n}: " + ", ".join(f"{l['path']}:{l['start']}" for l in ls[:2])
                 for n, ls in sorted(syms.items())[:40]]
    code = "DOSYALAR:\n" + "\n".join(f["path"] + f" ({f['chunks']} chunk)"
                                     for f in svc.status()["files"]) + \
        "\n\nİlgili chunk'lar:\n" + body + \
        ("\n\n" + "\n\n".join(fulls) if fulls else "") + \
        "\n\nSemboller:\n" + ("\n".join(sym_lines) or "-")
    notes = ""
    if history:
        notes = "ÖNCEKİ DENEMELER BAŞARISIZ (düzelterek tekrar deneyin):\n" + \
            "\n".join("- " + e for e in history)
    prompt = GEN_PROMPT.format(code=code, intent=intent, history=notes)
    raw = _ollama_raw(prompt)
    try:
        patch = _extract_json(raw)
    except Exception as first_err:
        # JSON kaçış hatası tipik; tek seferlik "sadece JSON'u düzelt" çağrısı
        fix = ("Aşağıdaki çıktı geçersiz JSON: " + str(first_err) +
               "\nYalnızca DÜZELTİLMİŞ geçerli JSON'u döndür (başka hiçbir metin yok):\n" + raw)
        patch = _extract_json(_ollama_raw(fix))
    return _expand_inserts(svc, patch, intent)


# ----------------------------------------------------------------- döngü
def run_patch_loop(svc, intent: str, max_iter: int = MAX_ITER, k: int = 8) -> dict:
    """Zorunlu akış: üret → sanity → atomik apply → validate → sessiz reindex (veya rollback).
    Bonus (dry-run/reindex/visual-diff) bonus/ içinde; çekirdek guarded hook ile değişir."""
    max_iter = max(1, min(int(max_iter), MAX_ITER))
    k = max(1, min(int(k), 20))
    attempts = []
    diff_snap = {}
    lock = getattr(svc, "lock", None) or nullcontext()
    dirty = getattr(svc, "dirty", None)
    with lock:
        tmp, backup = snapshot_target(svc)
    try:
        for i in range(1, max_iter + 1):
            t0 = time.time()
            a = {"n": i, "generation": {"ok": False}, "sanity": None,
                 "apply": None, "validation": None, "rolled_back": False}
            try:
                patch = generate(
                    svc, intent,
                    [x.get("error", "") for x in attempts if x.get("error")], k)
                a["generation"] = {"ok": True, "patch": patch, "summary": patch.get("summary")}
            except Exception as exc:
                a["error"] = f"üretim hatası: {exc}"
                a["ms"] = round((time.time() - t0) * 1000)
                attempts.append(a)
                continue

            with lock:
                reason = sanity_check(svc, patch)
                if reason:
                    a["sanity"] = {"ok": False, "reason": reason}
                    a["error"] = f"sanity: {reason}"
                    a["ms"] = round((time.time() - t0) * 1000)
                    attempts.append(a)
                    continue
                a["sanity"] = {"ok": True}

                # Komut apply'dan önce sabitlenir; patch kendi validatörünü değiştiremez.
                cmd, config_error = load_validator(svc)
                if config_error:
                    a["validation"] = {"ok": False, "output": config_error}
                    a["error"] = f"validation: {config_error}"
                    a["ms"] = round((time.time() - t0) * 1000)
                    attempts.append(a)
                    continue

                diff_snap.update({r: v for r, v in snapshot_files(svc, patch).items()
                                  if r not in diff_snap})
                try:
                    apply_patch(svc, patch)
                    a["apply"] = {"ok": True}
                except Exception as exc:
                    a["apply"] = {"ok": False, "error": str(exc)}
                    a["error"] = f"apply hatası: {exc}"
                    rollback(svc, backup)
                    if dirty:
                        dirty.clear()
                    a["rolled_back"] = True
                    a["ms"] = round((time.time() - t0) * 1000)
                    attempts.append(a)
                    continue

                try:
                    ok, out = validate(svc, patch, cmd)
                except Exception as exc:  # her validatör hatası rollback yolundan geçer
                    ok, out = False, f"validator hatası: {exc}"
                a["validation"] = {"ok": ok, "output": out}
                if ok:
                    svc.update_diff(silent=True)  # başarıda sessiz reindex
                    if dirty:
                        dirty.clear()
                    a["ms"] = round((time.time() - t0) * 1000)
                    attempts.append(a)
                    res = {"intent": intent, "status": "applied", "model": PATCH_MODEL,
                           "attempts": attempts, "final_patch": patch}
                    try:  # bonus/diffwork varsa applied yanıta visual-diff verisi eklenir
                        from bonus.diffwork import attach_diffs
                        attach_diffs(res, svc, patch, diff_snap)
                    except ImportError:
                        pass
                    return res
                a["error"] = f"validation rc!=0: {out[:300]}"
                rollback(svc, backup)
                if dirty:
                    dirty.clear()
                a["rolled_back"] = True
                a["ms"] = round((time.time() - t0) * 1000)
                attempts.append(a)

        with lock:
            rollback(svc, backup)  # final garanti: birebir eski hedef
            if dirty:
                dirty.clear()
        return {"intent": intent, "status": "rolled_back", "model": PATCH_MODEL,
                "attempts": attempts, "final_patch": None}
    finally:
        tmp.cleanup()
