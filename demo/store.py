from pathlib import Path
import json

DEFAULTS = {"tasks": {}, "next_id": 1}
TITLE_HELP = "usage: python app.py [list|add <title>|done <id>]"


class TaskStore:
    """Küçük bellek-içi görev deposu, json kalıcılığı ile."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.tasks = {}
        self.next_id = 1
        if self.path.exists():
            self.load()

    def load(self):
        data = {**DEFAULTS, **json.loads(self.path.read_text())}
        self.tasks = {int(k): v for k, v in data["tasks"].items()}
        self.next_id = data["next_id"]

    def save(self):
        self.path.write_text(json.dumps(
            {"tasks": self.tasks, "next_id": self.next_id}, indent=2))

    def add(self, title: str) -> int:
        tid = self.next_id
        self.tasks[tid] = {"title": title, "done": False}
        self.next_id += 1
        self.save()
        return tid

    def complete(self, tid: int):
        if tid not in self.tasks:
            raise KeyError(f"no task #{tid}")
        self.tasks[tid]["done"] = True
        self.save()

    def remove(self, tid: int):
        if tid not in self.tasks:
            raise KeyError(f"no task #{tid}")
        del self.tasks[tid]
        self.save()

    def list(self, done=None):
        return [{"id": i, **t} for i, t in self.tasks.items()
                if done is None or t["done"] == done]

    def count(self) -> int:
        return len(self.tasks)

    def clear(self):
        '''Tüm görevleri temizler ve dosyayı kaydeder.'''
        self.tasks.clear()
        self.next_id = 1
        self.save()

    def todo_ids(self) -> list:
        """Görev idsini bir listeye dönüştürün."""
        return list(self.tasks.keys())

    def mehmet(self):
        return