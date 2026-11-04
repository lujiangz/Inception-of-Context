"""Bonus 3/4 — diff üretimi ve visual-diff verisi.
p3 çekirdeği başarı yanıtına guarded hook ile `diffs` ekler; dry-run da buradan diff alır."""
import difflib


def file_diffs(svc, patch: dict, snap: dict) -> list:
    """Final patch'in dosya-başına unified diff'i (snapshot(s) eski içerik ↔ yeni içerik)."""
    out = []
    for f in patch["files"]:
        rel, op = f["path"], f["op"]
        old = (snap.get(rel) or b"").decode("utf-8", errors="replace")
        new = (f.get("content") or "") if op != "delete" else ""
        diff = "\n".join(difflib.unified_diff(
            old.splitlines(), new.splitlines(),
            fromfile="a/" + rel, tofile="b/" + rel, lineterm=""))
        out.append({"path": rel, "op": op, "diff": diff})
    return out


def attach_diffs(result: dict, svc, patch: dict, snap: dict) -> dict:
    result["diffs"] = file_diffs(svc, patch, snap)
    return result
