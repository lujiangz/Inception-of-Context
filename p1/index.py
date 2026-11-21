#!/usr/bin/env python3
"""IoC P1 giriş noktası:
  python p1/index.py <hedef>             tek geçiş indeks
  python p1/index.py <hedef> --watch     canlı izleme (fs event + polling fallback)
  python p1/index.py <hedef> --serve     izleme + Overview dashboard (localhost:8050)
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from indexer import IndexService, start_observer


def main():
    ap = argparse.ArgumentParser(description="IoC P1: indeksleme + senkronizasyon")
    ap.add_argument("target", help="hedef dizin")
    ap.add_argument("--watch", action="store_true", help="koleksiyonu canlı tut")
    ap.add_argument("--serve", action="store_true", help="watch + dashboard")
    ap.add_argument("--db", default=None, help="chromadb konumu (varsayılan: hedefin kardeşi .chromadb)")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--host", default="127.0.0.1", help="dinlenen adres (varsayılan: yalnız yerel)")
    a = ap.parse_args()

    svc = IndexService(a.target, a.db)
    start = time.time()
    changed = svc.update_diff()
    s = svc.status()
    print(f"Index ready | target={s['target']} | chunks={s['chunks']} | "
          f"files={len(s['files'])} | touched={len(changed)} | {time.time() - start:.1f}s")

    if a.serve:
        from dashboard import serve
        serve(svc, a.port, a.host)
        return
    if a.watch:
        start_observer(svc.target, svc.dirty.set)
        svc.watch()
        print("Watching... (Ctrl+C to quit)")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            print("bye")


if __name__ == "__main__":
    main()
