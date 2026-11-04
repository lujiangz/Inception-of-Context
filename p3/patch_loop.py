"""IoC P3: üret → sanity → uygula → valide et → (başarısızsa) rollback döngüsü.
Patch YAPISAL JSON'dır (asla free-text/diff):
    {"summary": str, "files": [{"path": str, "op": "create|modify|delete", "content": str}]}
Apply atomiktir: her dosya önce `*.ioc.tmp`'ye yazılır, hepsi hazır olunca `os.replace`.
Rollback döngü başındaki hedefi **birebir** geri koyar (her dokunulan dosyanın snapshot'u alınır).
"""
import ast
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
PATCH_MODEL = os.environ.get("IOC_PATCH_MODEL", "qwen2.5-coder:3b")
MAX_ITER = 3
GEN_TIMEOUT = 300.0
VALIDATE_TIMEOUT = 180.0

# P2 retrieval marker'ları içeriğe sızaarsan sert red
MARKERS = ("CONTEXT:", "SEMBOL TABLOSU", "SORU:", "[eşleşen chunk yok]", "--- ")
NULLISH = {"", "none", "null"}


# ----------------------------------------------------------------- sanity
def _inside_target(svc, rel: str) -> bool:
    p = (svc.target / rel).resolve()
    return rel and not rel.startswith(("/", "\\")) and ".." not in Path(rel).parts \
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


def _import_names(line: str) -> list:
    """Bir import satırının kodda kullanılabilecek isimlerini çıkarır (simple-CSS değil)."""
    m = re.match(r"from\s+(\S+)\s+import\s+(.+)$", line)
    if m:
        return [p.strip().split(" as ")[-1].strip() for p in m.group(2).split(",")
                if p.strip()]
    rhs = (line.split("import", 1)[-1]).strip()
    out = []
    for p in rhs.split(","):
        p = p.strip()
        if not p:
            continue
        out.append(p.split(" as ")[-1].split(".")[0].strip())  # modl.sub → sadece ana isim
    return out


def sanity_check(svc, patch: dict) -> str | None:
    """Sert kontroller: her geçersizlik patch'i BÜTÜNÜYLE reddeder (uyarı değil)."""
    files = (patch or {}).get("files")
    if not files:
        return "patch'te dosya listesi boş"
    if not isinstance((patch or {}).get("summary"), str) or not patch.get("summary", "").strip():
        return "summary alanı (kısa açıklayıcı) zorunlu"
    if len(files) > 3:
        return f"tek patch en fazla 3 dosyaya dokunur ({len(files)} var)"
    for f in files:
        path, op = f.get("path"), f.get("op")
        if op not in ("create", "modify", "delete"):
            return f"geçersiz op: {op!r}"
        if not path or not _inside_target(svc, path):
            return f"hedef dışı/geçersiz yol: {path!r}"
        content = f.get("content")
        if op != "delete" and (not isinstance(content, str) or content.strip().lower() in NULLISH):
            return f"{path}: içerik 'None'/'null'/boş olamaz"
        target = svc.target / path
        if op == "create":
            if target.exists():
                return f"zaten var olan dosya create edilemez: {path}"
            if content and not target.parent.is_dir():
                return f"{path}: üst dizin mevcut değil"
        elif op in ("modify", "delete"):
            if not target.is_file():
                return f"bulunmayan dosyaya {op}: {path}"
        old = (target.read_text(encoding="utf-8", errors="replace")
               if op == "modify" and target.is_file() else None)
        if content and any(m in content for m in MARKERS):
            return f"{path}: retrieval marker sızaşı tespit edildi (sert red)"
        if old and path.endswith(".py"):
            # modify dosya başını kırmamalı: KULLANILAN import'lar içerikte kalmalı
            # (eşleşme: import'un tanımladığı isimler yeni içerikte geçiyorsa satır
            # bununla birlikte korunmalı; kullanılmayan import'un düşmesine izin.)
            for imp in re.findall(r"^\s*(?:import\s+\S+|from\s+\S+\s+import\s+[^\n]+)",
                                  old, re.M):
                stripped = imp.strip()
                names = _import_names(stripped)
                alive = [n for n in names if n and re.search(
                    r"\b" + re.escape(n) + r"\b", content)]
                if alive and stripped not in content:  # kullanılan import düşürülemez
                    return f"{path}: modify orijinal import'u düşürdü: {stripped}"
        if content and path.endswith(".py"):
            stubs = _stub_defs(content)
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


def apply_patch(svc, patch: dict):
    """Atomik: create/modify önce *.ioc.tmp'e yazılır; tüm tmp'ler hazırsa os.replace."""
    tmps = []
    try:
        for f in patch["files"]:
            p = svc.target / f["path"]
            if f["op"] in ("create", "modify"):
                tmp = p.with_name(p.name + ".ioc.tmp")
                tmp.write_text(f["content"], encoding="utf-8")
                tmps.append((tmp, p))
            else:
                p.unlink()
        for tmp, dest in tmps:
            os.replace(tmp, dest)  # aynı diskte atomik
    finally:
        for tmp, _ in tmps:
            tmp.unlink(missing_ok=True)  # kranda tmp kalıntısı bırakma
    svc.update_diff()


def rollback(svc, snap: dict):
    for rel, data in snap.items():
        p = svc.target / rel
        if data is None:
            p.unlink(missing_ok=True)
        elif p.is_file():
            tmp = p.with_name(p.name + ".ioc.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, p)
        else:
            tmp = p.with_name(p.name + ".ioc.tmp")
            tmp.write_bytes(data)
            p.write_bytes(data)  # silinmiş dosya geri gelir (replace hedefi yok)
            tmp.unlink(missing_ok=True)
    svc.update_diff()
    svc.log("rollback", "(patch-loop)", f"{len(snap)} dosya eski durumuna döndü")


# ----------------------------------------------------------------- validate
def load_validator(svc):
    cfg = svc.target / "ioc.config.yml"
    if not cfg.is_file():
        return None, "ioc.config.yml bulunamadı"
    data = yaml.safe_load(cfg.read_text()) or {}
    cmd = data.get("validate")
    if not cmd or not isinstance(cmd, str):
        return None, "ioc.config.yml'de 'validate' anahtarı yok"
    return cmd, None


def validate(svc, patch: dict):
    cmd, err = load_validator(svc)
    if err:
        return False, err
    rel = [f["path"] for f in patch["files"] if f["op"] != "delete"]
    if not rel:
        return True, "valide edilecek dosya yok"
    cmd2 = cmd.replace("{files}", " ".join(shlex.quote(p) for p in rel))
    tokens = shlex.split(cmd2)
    if tokens and tokens[0] in ("python", "python3"):  # peer aynı ortamda çalışabilsin: mevcut interpreter
        tokens[0] = sys.executable
    try:
        r = subprocess.run(tokens, cwd=svc.target, capture_output=True,
                           text=True, timeout=VALIDATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"validator {VALIDATE_TIMEOUT}s'de bitmedi"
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
    # Onarım 1: klasik hata — docstring'deki """ kaçışsız → '''e çevir
    try:
        return json.loads(body.replace('"""', "'''"))
    except json.JSONDecodeError:
        pass
    # Onarım 2: model content'i JSON-string yerine `""" ... """` bloğu olarak açmış
    i = body.find('"content"')
    if i < 0:
        raise ValueError("content alanı bulunamadı")
    j = body.find('"""', i)
    k = body.rfind('"""')
    if j < 0 or k <= j:
        raise ValueError("onarılabilir JSON kalıbı bulunamadı")
    middle = body[j + 3:k].strip("\n")
    return json.loads(body[:j] + json.dumps(middle) + body[k + 3:])


def _inventory(svc, intent, k=8):
    from p2.api import retrieve, build_symbols  # geç import: döngüsel zincir yok
    chunks = retrieve(svc, intent, k)
    syms = build_symbols(svc)
    return chunks, syms


GEN_PROMPT = """KOD ACTANI. Kullanıcı isteği için YAPISAL JSON PATCH üret.
ÇOK ÖNEMLİ: Çıktın TEK OLARAK aşağıdaki şemada geçerli bir JSON objesi olmalı —
markdown yok, açıklama yok, kod çit yok, diff yok.

ŞEMA:
{{"summary": "<kısa açıklama>", "files": [
  {{"path": "<hedefe göreli yol>", "op": "create|modify|delete", "content": "<TAM dosya içeriği>"}}
]}}

KURALLAR:
- op=modify: dosyanın TAM yeni içeriğini ver (eskisiyle birleştirilmiş hal).
  "TAM DOSYA" bölümündeki gerçek metinten başla: import'lar ve üst bilgiler
  dosya başından ASLA düşmez; yalnızca istenen değişikliği yap.
- op=create: dosya mevcut OLMAMALI; tam ve işlevsel içerik.
- op=delete: content "" olsun.
- Stub gövde (pass/.../return None), placeholder, TODO yasaktır.
- En fazla 3 dosya.
- Yalnızca mevcut kod tabanını genişlet/düzelt; UZAK kütüphane ekleme.
- JSON KAÇIŞ KURALLARI (kritik): "content" alanı geçerli bir JSON dizesi olmalı —
  içeride kalan tüm çift tırnak \\" kaçışıyla yazılmalı. Kolaylık için Python
  docstringlerinden kaçın veya üçlü tırnak (''') kullan.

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


def generate(svc, intent: str, history: list) -> dict:
    chunks, syms = _inventory(svc, intent)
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
        return _extract_json(raw)
    except Exception as first_err:
        # JSON kaçış hatası tipik; tek seferlik "sadece JSON'u düzelt" çağrısı
        fix = ("Aşağıdaki çıktı geçersiz JSON: " + str(first_err) +
               "\nYalnızca DÜZELTİLMİŞ geçerli JSON'u döndür (başka hiçbir metin yok):\n" + raw)
        raw2 = _ollama_raw(fix)
        return _extract_json(raw2)


# ----------------------------------------------------------------- döngü
def run_patch_loop(svc, intent: str, max_iter: int = MAX_ITER) -> dict:
    """Zorunlu akış: üret → sanity → atomik apply → validate → (başarısızsa) rollback.
    Bonus (dry-run/reindex/visual-diff) bonus/ içinde; çekirdek guarded hook ile değişir."""
    attempts = []
    snap = {}
    for i in range(1, max_iter + 1):
        t0 = time.time()
        a = {"n": i, "generation": {"ok": False}, "sanity": None,
             "apply": None, "validation": None, "rolled_back": False}
        try:
            patch = generate(svc, intent,
                             [x.get("error", "") for x in attempts if x.get("error")])
            a["generation"] = {"ok": True, "patch": patch, "summary": patch.get("summary")}
        except Exception as exc:
            a["error"] = f"üretim hatası: {exc}"
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue

        reason = sanity_check(svc, patch)
        if reason:
            a["sanity"] = {"ok": False, "reason": reason}
            a["error"] = f"sanity: {reason}"
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue
        a["sanity"] = {"ok": True}

        snap.update({r: v for r, v in snapshot_files(svc, patch).items() if r not in snap})
        try:
            apply_patch(svc, patch)
            a["apply"] = {"ok": True}
        except Exception as exc:
            a["apply"] = {"ok": False, "error": str(exc)}
            a["error"] = f"apply hatası: {exc}"
            rollback(svc, snap)
            a["rolled_back"] = True
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue

        ok, out = validate(svc, patch)
        a["validation"] = {"ok": ok, "output": out}
        if ok:
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            res = {"intent": intent, "status": "applied", "model": PATCH_MODEL,
                   "attempts": attempts, "final_patch": patch}
            try:  # bonus/diffwork varsa applied yanıta visual-diff verisi eklenir
                from bonus.diffwork import attach_diffs
                attach_diffs(res, svc, patch, snap)
            except ImportError:
                pass
            return res
        a["error"] = f"validation rc!=0: {out[:300]}"
        rollback(svc, snap)
        a["rolled_back"] = True
        a["ms"] = round((time.time() - t0) * 1000)
        attempts.append(a)

    rollback(svc, snap)  # final garanti: birebir eski hedef
    return {"intent": intent, "status": "rolled_back", "model": PATCH_MODEL,
            "attempts": attempts, "final_patch": None}
