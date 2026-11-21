"""Bonus 1 — POST /reindex: koleksiyonu boşaltıp TÜM dosyaları sıfırdan geç.
Watcher bir event kaçırdıysa indeks gerçekliğe senkronlanır (talep üzerine tam reindex).
Kullanım: p2/api.py build_app() sonunda register_reindex(app, svc) (guarded hook)."""
from contextlib import nullcontext
import json


def reindex(svc) -> list:
    """IndexService'in indeksini baştan kurar; dokunulan dosya listesini döndürür."""
    lock = getattr(svc, "lock", None) or nullcontext()
    with lock:
        all_ids = svc.col.get()["ids"]
        if all_ids:
            svc.col.delete(ids=all_ids)  # chromadb 1.x: delete_all yok
        svc.state.clear()
        svc.state_path.write_text(json.dumps(svc.state, indent=1, ensure_ascii=False))
        svc.log("reindex-start", "(all)", "koleksiyon boşaltıldı")
        touched = svc.update_diff()
        svc.log("reindex-end", "(all)", f"{svc.col.count()} chunk")
        return touched


def register_reindex(app, svc):
    def reindex_route():  # threadpool: tam reindex event loop'u bloklamaz
        return {"reindexed": True, "touched": reindex(svc),
                "chunks": svc.col.count(), "status": svc.status()}

    for path in ("/reindex", "/api/reindex"):
        app.post(path)(reindex_route)
