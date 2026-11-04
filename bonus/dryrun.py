"""Bonus 2 — dry-run mode: diske DOKUNMADAN patch önizleme.
Akış: üret → sanity → (apply yok, validate yok, rollback yok) → unified diff.
Durumlar: `dry_run` (en az bir patch sanity'yi geçti) / `dry_run_failed` (geçmedi).
Üretim/sanity p3 çekirdeğinden gelir — p3/shiml login burada yeniden yazılmaz."""
import time

from p3 import patch_loop as pl  # dinamik referans: pl.generate stub'labilir

from bonus.diffwork import file_diffs


def run_dry_run(svc, intent: str, max_iter: int | None = None) -> dict:
    max_iter = max_iter or pl.MAX_ITER
    attempts = []
    for i in range(1, max_iter + 1):
        t0 = time.time()
        a = {"n": i, "generation": {"ok": False}, "sanity": None,
             "apply": None, "validation": None, "rolled_back": False}
        try:
            patch = pl.generate(svc, intent,
                                [x.get("error", "") for x in attempts if x.get("error")])
            a["generation"] = {"ok": True, "patch": patch, "summary": patch.get("summary")}
        except Exception as exc:
            a["error"] = f"üretim hatası: {exc}"
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue

        reason = pl.sanity_check(svc, patch)
        if reason:
            a["sanity"] = {"ok": False, "reason": reason}
            a["error"] = f"sanity: {reason}"
            a["ms"] = round((time.time() - t0) * 1000)
            attempts.append(a)
            continue
        a["sanity"] = {"ok": True}

        snap = pl.snapshot_files(svc, patch)  # yalnız okuma — disk'e yazım yok
        a["apply"] = {"ok": True, "dry_run": True}
        a["ms"] = round((time.time() - t0) * 1000)
        attempts.append(a)
        return {"intent": intent, "status": "dry_run", "model": pl.PATCH_MODEL,
                "attempts": attempts, "diffs": file_diffs(svc, patch, snap),
                "final_patch": patch}

    return {"intent": intent, "status": "dry_run_failed", "model": pl.PATCH_MODEL,
            "attempts": attempts, "final_patch": None, "diffs": []}
