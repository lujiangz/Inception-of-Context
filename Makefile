.PHONY: up down down-all status index watch dashboard api patch test tests test-p1 test-p2 test-p3 test-bonus ollama clean

# .venv varsa otomatik kullan (elle PYTHON=... geçmeye gerek yok)
VENV_PY := $(wildcard .venv/bin/python)
PYTHON ?= $(if $(VENV_PY),$(VENV_PY),python3)

up: 
	docker compose up -d --build
	$(MAKE) ollama
	@echo ""
	@echo "========================================================"
	@echo " Dashboard + API : http://localhost:8050"
	@echo " Ollama (host)   : localhost:11435  (docker ağı içi: ollama:11434)"
	@echo " durum/ports     : make status"
	@echo "========================================================"

status: ## container durumu + port sağlık kontrolü
	docker compose ps
	@curl -s -m 5 localhost:8050/api/status -o /dev/null -w " API   :8050  → HTTP %{http_code}\n" || true
	@docker compose exec -T ollama ollama list 2>/dev/null | tail -n +2 | awk '{print " model : "$$1" ("$$2")"}'

ollama:
	@for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do docker compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 1; done
	docker compose exec -T ollama sh -c 'ollama list | grep -q "^qwen2.5:3b" || ollama pull qwen2.5:3b'
	docker compose exec -T ollama sh -c 'ollama list | grep -q "^qwen2.5-coder:3b" || ollama pull qwen2.5-coder:3b'

down:
	docker compose down -v

test:
	$(PYTHON) p1/test_indexer.py
	$(PYTHON) p2/test_api.py
	$(PYTHON) p3/test_patch.py
	$(PYTHON) bonus/test_bonus.py

clean: 
	rm -rf demo/tasks.json demo/*.ioc.del demo/*.ioc.tmp
