"""Bonus 3/4 — diff üretimi ve visual-diff verisi.
p3 çekirdeği başarı yanıtına guarded hook ile `diffs` ekler; dry-run da buradan diff alır."""
import difflib
from pathlib import Path


def file_diffs(patch: dict, base_dir: Path) -> list:
    """Final patch'in dosya-başına unified diff'i (base_dir'deki eski içerik ↔ yeni içerik)."""
    out = []
    for f in patch["files"]:
        rel, op = f["path"], f["op"]
        old_path = Path(base_dir) / rel
        old = old_path.read_text(encoding="utf-8", errors="replace") if old_path.is_file() else ""
        new = (f.get("content") or "") if op != "delete" else ""
        diff = "\n".join(difflib.unified_diff(
            old.splitlines(), new.splitlines(),
            fromfile="a/" + rel, tofile="b/" + rel, lineterm=""))
        out.append({"path": rel, "op": op, "diff": diff})
    return out


def attach_diffs(result: dict, patch: dict, base_dir: Path) -> dict:
    result["diffs"] = file_diffs(patch, base_dir)
    return result
