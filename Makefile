.PHONY: up down down-all status index watch dashboard api patch test tests test-p1 test-p2 test-p3 test-bonus ollama clean

# .venv varsa otomatik kullan (elle PYTHON=... geçmeye gerek yok)
VENV_PY := $(wildcard .venv/bin/python)
PYTHON ?= $(if $(VENV_PY),$(VENV_PY),python3)

up: ## ayağa kaldır + ağırlık çekimi (başka bilgisayarda tek komut: make up)
	docker compose up -d --build
	$(MAKE) ollama
	@echo ""
	@echo "========================================================"
	@echo " Dashboard + API : http://localhost:8050"
	@echo " Ollama (host)   : localhost:11435  (iç: ollama:11434)"
	@echo " durum/ports     : make status"
	@echo " kapatmak        : make down  (ağırlık korunur)"
	@echo "========================================================"

status: ## container durumu + port sağlık kontrolü
	docker compose ps
	@curl -s -m 5 localhost:8050/api/status -o /dev/null -w " API   :8050  → HTTP %{http_code}\n" || true
	@docker compose exec -T ollama ollama list 2>/dev/null | tail -n +2 | awk '{print " model : "$$1" ("$$2")"}'

ollama: ## container içi ollama'ya ağırlıkları çek (varsa offline da geçer)
	@for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do docker compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 1; done
	docker compose exec -T ollama sh -c 'ollama list | grep -q "^qwen2.5:3b" || ollama pull qwen2.5:3b'
	docker compose exec -T ollama sh -c 'ollama list | grep -q "^qwen2.5-coder:3b" || ollama pull qwen2.5-coder:3b'

down: ## sök (volume'lar korunur; tam silme için: docker compose down -v)
	docker compose down

down-all: ## tam sökme — volume'lar da silinir (ağırlıklar+cache dahil!)
	docker compose down -v

index: ## demo hedefini tek geçişte indeksle
	$(PYTHON) p1/index.py demo

watch: ## demo hedefini canlı izle (yalnız P1)
	$(PYTHON) p1/index.py demo --watch

dashboard: ## P1: Overview + Files dashboard (http://localhost:8050)
	$(PYTHON) p1/index.py demo --serve

api: ## P2+P3: Architect API + RAG + PATCH + 4 sekmeli dashboard (http://localhost:8000)
	$(PYTHON) p2/server.py demo

patch: ## PATCH döngüsünü komut satırından koş (örnek intent)
	$(PYTHON) -c "import sys; sys.path.insert(0,'p3'); sys.path.insert(0,'.'); from p1.indexer import IndexService; from p3.patch_loop import run_patch_loop; import json; svc=IndexService('demo',None); svc.update_diff(); print(json.dumps(run_patch_loop(svc,'Add a list_pending() method to TaskStore that returns only not-done tasks'),ensure_ascii=False,indent=2))"

test: ## tüm öz-denetimler (p1+p2+p3+bonus)
	$(PYTHON) p1/test_indexer.py
	$(PYTHON) p2/test_api.py
	$(PYTHON) p3/test_patch.py
	$(PYTHON) bonus/test_bonus.py

test-p1: ## yalnız P1 öz-denetimi
	$(PYTHON) p1/test_indexer.py

test-p2: ## yalnız P2 öz-denetimi (LLM stub'lı)
	$(PYTHON) p2/test_api.py

test-p3: ## yalnız P3 öz-denetimi (LLM stub'lı)
	$(PYTHON) p3/test_patch.py

test-bonus: ## yalnız bonus öz-denetimi (Ollama GEREKMEZ)
	$(PYTHON) bonus/test_bonus.py

clean: ## çalışma kalıntılarını temizle (.venv KORUNUR — kullanmak istersen elle: rm -rf .venv)
	rm -rf demo/tasks.json demo/*.ioc.del demo/*.ioc.tmp
