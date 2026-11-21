"""Demo deposu birim testleri — ioc.config.yml doğrulama zincirinin ikinci halkası.
Çalıştır: python -m unittest discover -s demo -p "test_*.py" """
import tempfile
import unittest
from pathlib import Path

from store import TaskStore


class TaskStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tasks.json"
        self.store = TaskStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_list(self):
        tid = self.store.add("yaz")
        self.assertEqual(self.store.list(), [{"id": tid, "title": "yaz", "done": False}])

    def test_complete_filters_done(self):
        tid = self.store.add("bitir")
        self.store.complete(tid)
        self.assertEqual(len(self.store.list(done=True)), 1)
        self.assertEqual(self.store.list(done=False), [])

    def test_remove_and_unknown_id(self):
        tid = self.store.add("sil")
        self.store.remove(tid)
        self.assertEqual(self.store.list(), [])
        with self.assertRaises(KeyError):
            self.store.complete(tid)

    def test_persistence(self):
        self.store.add("kalıcı")
        again = TaskStore(self.path)
        self.assertEqual([t["title"] for t in again.list()], ["kalıcı"])
        self.assertEqual(again.next_id, 2)


if __name__ == "__main__":
    unittest.main()
