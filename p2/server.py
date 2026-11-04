#!/usr/bin/env python3
"""P2 başlatma: watcher + Architect API + dashboard — tek süreç, tek ChromaDB klientı.
  python p2/server.py <hedef> [--port 8000] [--db <yol>]
Ortam değişkeni OLLAMA_HOST varsayılan http://localhost:11434 (compose'da http://ollama:11434)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from p1.indexer import IndexService, start_observer
from p2.api import build_app


def main():
    ap = argparse.ArgumentParser(description="IoC P2: Architect API + RAG + dashboard")
    ap.add_argument("target", help="hedef dizin")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default=None, help="chromadb konumu (varsayılan: hedefin kardeşi .chromadb)")
    a = ap.parse_args()

    svc = IndexService(a.target, a.db)
    start_observer(svc.target, svc.dirty.set)
    svc.watch()
    print(f"Architect API + dashboard: http://localhost:{a.port}")
    import uvicorn
    uvicorn.run(build_app(svc), host="0.0.0.0", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
