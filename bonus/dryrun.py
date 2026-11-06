"""Bonus 2 — dry-run mode: diske DOKUNMADAN patch önizleme.
Akış: üret → sanity → (apply yok, validate yok, rollback yok) → unified diff.
Durumlar: `dry_run` (en az bir patch sanity'yi geçti) / `dry_run_failed` (geçmedi).
Üretim/sanity p3 çekirdeğinden gelir — p3 mantığı burada yeniden yazılmaz."""
from contextlib import nullcontext
import time

from p3 import patch_loop as pl  # dinamik referans: pl.generate stub'lanabilir

from bonus.diffwork import file_diffs


def run_dry_run(svc, intent: str, max_iter: int | None = None, k: int = 8) -> dict:
    max_iter = max(1, min(int(max_iter or pl.MAX_ITER), pl.MAX_ITER))
    k = max(1, min(int(k), 20))
    lock = getattr(svc, "lock", None) or nullcontext()
    attempts = []
    for i in range(1, max_iter + 1):
        t0 = time.time()
        a = {"n": i, "generation": {"ok": False}, "sanity": None,
             "apply": None, "validation": None, "rolled_back": False}
        try:
            patch = pl._call_generate(
                svc, intent, [x.get("error", "") for x in attempts if x.get("error")], k)
            a["generation"] = {"ok": True, "patch": patch, "summary": patch.get("summary")}
        except Exception as exc:
            a["error"] = f"üretim hatası: {exc}"
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue

        with lock:
            reason = pl.sanity_check(svc, patch)
            if reason:
                a["sanity"] = {"ok": False, "reason": reason}
                a["error"] = f"sanity: {reason}"
                a["ms"] = round((time.time() - t0) * 1000)
                attempts.append(a)
                continue
            a["sanity"] = {"ok": True}
            snap = pl.snapshot_files(svc, patch)  # yalnız okuma — diske yazım yok

        a["apply"] = {"ok": True, "dry_run": True}
        a["ms"] = round((time.time() - t0) * 1000)
        attempts.append(a)
        return {"intent": intent, "status": "dry_run", "model": pl.PATCH_MODEL,
                "attempts": attempts, "diffs": file_diffs(svc, patch, snap),
                "final_patch": patch}

    return {"intent": intent, "status": "dry_run_failed", "model": pl.PATCH_MODEL,
            "attempts": attempts, "final_patch": None, "diffs": []}
