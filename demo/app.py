"""Demo uygulama giriş noktası: python demo/app.py [list|add <title>|done <id>]"""
import sys
from pathlib import Path

from store import TaskStore

USAGE = "usage: python app.py [list|add <title>|done <id>]"


def main():
    path = Path(__file__).with_name("tasks.json")
    store = TaskStore(path)
    args = sys.argv[1:]
    cmd = args[0] if args else "list"
    if cmd == "add" and len(args) >= 2:
        tid = store.add(args[1])
        print(f"added #{tid}: {args[1]}")
    elif cmd == "done" and len(args) >= 2:
        store.complete(int(args[1]))
        print(f"#{args[1]} completed")
    elif cmd == "list":
        for t in store.list():
            mark = "x" if t["done"] else " "
            print(f"[{mark}] {t['id']}: {t['title']}")
        if not store.list():
            print("(no tasks)")
    else:
        print(USAGE)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
