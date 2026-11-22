# IoC — Inception of Context

%100 lokal AI kod asistanı: **indeksle → soru-cevap (RAG) → patch döngüsü**.
Kod tabanı AST bazlı parçalanıp ChromaDB'ye gömülür; sorular lokal Ollama LLM'i ile
cevaplanır; "add a method X" gibi intent'ler yapısal JSON patch'e çevrilip uygulanır,
`ioc.config.yml` validatörüyle doğrulanır, gerektiğinde birebir geri alınır.

## Repo yapısı

```
Inception-of-Context/
├── p1/     indeksleme + senkron + dashboard (Overview + Files) → indexer.py · dashboard.py · test_indexer.py
├── p2/     FastAPI Architect API + RAG + BM25 re-rank          → api.py · server.py · test_api.py
├── p3/     patch döngüsü (üret/sanity/apply/validate/rollback) → patch_loop.py · test_patch.py
├── bonus/  uygulanmış bonuslar + test ([kapsam](bonus/README.md)) → reindex.py · dryrun.py · diffwork.py · test_bonus.py
├── demo/   sistemin hedefi demo uygulama + ioc.config.yml
└── Dockerfile · docker-compose.yml · Makefile · README.md · .gitignore
```

Bağımlılık sırası (gereksinim gereği): **index → retrieval → patch loop**; P3, P2'nin
retrieval/sembol modülünü kullanır (API sunucusunun ayakta olması gerekmez).

---

## 1) Docker ile çalıştırma (izole ortam — önerilen)

```bash
make up           # ioc (8050) + ollama (11435) + model kontrolü/çekimi
make status       # container durumları + port sağlığı + yüklü modeller
make down         # container'ları kapatır (model ve cache volume'ları korunur)
make down-all     # container'ları ve volume'ları (modeller + cache) tamamen siler
```

- İlk `make up` sırasında `Dockerfile` imajı kurulur ve `qwen2.5:3b` ile `qwen2.5-coder:3b`
  modelleri Ollama container'ına çekilir.
- Tarayıcı: **http://localhost:8050** (Overview, Files, Ask & Retrieve, Patch Loop sekmeleri).
- `ioc` container'ı `ollama` servisine Docker iç ağından `http://ollama:11434` ile bağlanır;
  host tarafında `11435` portu kullanılır (bilgisayarda native Ollama `11434`'te açıksa çakışmaz).
- Container kendi indeksini `IOC_DB_PATH=/app/.chromadb-docker` altında tutar.

| Bileşen | Konum |
|---|---|
| LLM ağırlıkları | Docker volume `<proje-adı>_ollama` (container içinde `/root/.ollama`) |
| Embedding cache | Docker volume `<proje-adı>_chroma-cache` (container içinde `/root/.cache/chroma`) |
| Vektör indeks | `.chromadb-docker/` (`.gitignore` kapsamındadır, commit'e girmez) |

---

## 2) Lokal çalıştırma (Python sanal ortam ile)

### Ön gereksinimler

| Araç | Not |
|---|---|
| Python 3.11–3.13 | `brew install python@3.11` |
| Ollama | https://ollama.com/download · lokal model sunucusu |

### Kurulum + model indirme (bir kez)

```bash
cd Inception-of-Context

python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

ollama pull qwen2.5:3b             # ~1.9 GB — soru-cevap
ollama pull qwen2.5-coder:3b       # ~1.9 GB — patch üretimi
```

### Çalıştırma ve Testler

```bash
python p2/server.py demo           # http://localhost:8000 — 4 sekmeli dashboard + tüm API uçları
make test                          # p1 + p2 + p3 + bonus öz-denetimleri (Ollama GEREKMEZ)
make clean                         # demo çalışma zamanı kalıntılarını temizler
```

Tekil testleri doğrudan çalıştırmak için:
```bash
.venv/bin/python p1/test_indexer.py
.venv/bin/python p2/test_api.py
.venv/bin/python p3/test_patch.py
.venv/bin/python bonus/test_bonus.py
```

---

## 3) API uçları (`:8050` Docker / `:8000` lokal)

| Uç | İşlev |
|---|---|
| `GET /status` | indeks durumu, modeller, son event'ler |
| `GET /files` · `GET /chunks?page=&size=&path=` | dosya listesi / sayfalamalı chunk'lar |
| `GET /file?path=` | dosya içeriği (yol kaçışı engelli) |
| `POST /context` | intent → BM25 re-rank'li top-k + similarity |
| `POST /ask` | RAG; isim soruları deterministik (sembol tablosu — model OLMADAN) |
| `GET /events` | SSE dosya etkinlik akışı |
| `POST /patch` | `{"intent", "k", "max_attempts"}` → deneme kayıtları + final patch + diff |
| `POST /reindex` (bonus) | koleksiyonu sıfırlayıp tam yeniden indeksler |

## 4) Hızlı doğrulama

```bash
curl -s http://localhost:8050/status
curl -X POST http://localhost:8050/ask -H 'Content-Type: application/json' \
     -d '{"intent":"add fonksiyonu var mi?"}'
curl -X POST http://localhost:8050/patch -H 'Content-Type: application/json' \
     -d '{"intent":"Add a count() method to TaskStore","dry_run":true}'
# → dry-run: sanity'den geçen önizleme + unified diff; diske DOKUNMAZ
```

## 5) Sık sorunlar

- **"lokal LLM erişilemedi"** → Ollama kapalı: Docker için `make up`, lokal için `ollama serve`.
- **İndeks eksik/şişti** → `POST /reindex`.
- **`make clean` `.venv`'i silmez**; `.venv`, `.chromadb*` ve model ağırlıkları `.gitignore` içindedir, commit'e girmez.
