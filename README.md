# IoC — Inception of Context

%100 lokal AI kod asistanı: **indeksle → soru-cevap (RAG) → patch döngüsü**.
Kod tabanı AST bazlı parçalanıp ChromaDB'ye gömülür; sorular lokal Ollama LLM'i ile
cevaplanır; "add a method X" gibi intent'ler yapısal JSON patch'e çevrilip uygulanır,
`ioc.config.yml` validatörüyle doğrulanır, gerektiğinde birebir geri alınır.

## Repo yapısı

```
Inception-of-Context/
├── p1/   indeksleme + senkron + dashboard (Overview + Files) → index.py · indexer.py · dashboard.py
├── p2/   FastAPI Architect API + RAG + BM25 re-rank         → api.py · server.py · test_api.py
├── p3/   patch döngüsü (üret/sanity/apply/validate/rollback) → patch_loop.py · test_patch.py
├── bonus/  uygulanmış bonuslar + test ([kapsam](bonus/README.md)) → reindex.py · dryrun.py · diffwork.py · test_bonus.py
├── demo/   sistemin hedefi demo uygulama + ioc.config.yml
└──  Dockerfile · docker-compose.yml · Makefile · README.md · .gitignore
```

Bağımlılık sırası (gereksinim gereği): **index → retrieval → patch loop**; P3, P2'nin
retrieval/sembol modülünü kullanır (API sunucusunun ayakta olması gerekmez).

---

## 1) Lokal çalıştırma (macOS / Linux / Windows)

### Ön gereksinimler

| Araç | Not |
|---|---|
| Python 3.11–3.13 |: `brew install python@3.11` |
| Ollama | https://ollama.com/download · lokal model sunucusu |

### Kurulum + model indirme (bir kez)

```bash
cd Inception-of-Context

# 1a. sanal ortam
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1b. LLM ağırlıkları (~3.8 GB toplam)
ollama pull qwen2.5:3b             # 1.9 GB — soru-cevap
ollama pull qwen2.5-coder:3b      # 1.9 GB — patch üretimi
```

Indirilenler nerede (bir kez iner, sonrasında offline):

| Ne | Konum | Boyut |
|---|---|---|
| LLM ağırlıkları | `~/.ollama/models` (`ollama list` ile görünür) | 2 × 1.9 GB |
| Embedding modeli (ChromaDB otomatik indirir, ilk indekslemede) | `~/.cache/chroma/onnx_models/all-MiniLM-L6-v2` | ~170 MB |
| Vektör indeks | `.chromadb/` | commit'e girmez |
| Docker'da ağırlıklar | volume (aşağı) | ~4 GB |

### Çalıştırma

```bash
make api          # http://localhost:8000 — dashboard 4 sekme + PATCH uçları
make test         # p1+p2+p3+bonus öz-denetimleri (Ollama GEREKMEZ)
make patch        # CLI: tek intent koşusu, JSON sonucu yazdır
```

Makefile `.venv`'i otomatik bulur — elle `PYTHON=` vermek gerekmez.
Ollama farklı adresteyse: `OLLAMA_HOST=http://host:port make api`.
Sunucu Ctrl+C ile durur; `.chromadb` kalıcıdır (yeniden açılışta sıfırdan indekslenmez).

---

## 2) Docker ile çalıştırma (izole ortam — gereksinim)

```bash
make up           # ioc (8050) + ollama (11435) + auto model pull — otomatik/idempotent
make status       # container durumları + port sağlığı + yüklü modeller
make down         # container'ları siler (volume'lar korunur)
make down-all     # tam silme: volume'lar da silinir → ağırlıklar yeniden indirilir
```

- İlk `make up` ~1-2 dk (`Dockerfile` imaj kurulumu + ONNX indirimi; imaj ve volume cache'de kalır),
  sonraki açılışlar hızlıdır ve ağırlıklar indikten sonra tamamen offline çalışır.
- Tarayıcı: **http://localhost:8050** (lokal koşudaki 8000'den farklı).
- ioc container ollama'ya iç ağdan `http://ollama:11434` ile bağlanır; host tarafı 11435'te
  yayınlanır (native Ollama 11434'te çalışıyorsa çakışmaz).
- Container kendi indeksini `IOC_DB_PATH=/app/.chromadb-docker` altında tutar — host
  `.chromadb` ile çakışmaz, iki mod aynı anda koşabilir.

Docker'da neler nereye iner:

| Ne | Konum |
|---|---|
| LLM ağırlıkları | Docker volume `<proje-adı>_ollama` (containerda `/root/.ollama`) |
| Embedding cache | volume `<proje-adı>_chroma-cache` (containerda `/root/.cache/chroma`) |
| Vektör indeks | repo içi `.chromadb-docker/` |

Volume adlarını görmek: `docker volume ls | grep ollama` (ad, klasör adından üretir).

---

## 3) Part-başına çalıştırma

| İstek | Komut | Sonuç |
|---|---|---|
| Sadece P1 gösterim | `make dashboard` | :8050 (Overview + Files sekmeleri; Q&A ve üretim yok) |
| Sadece P1 (dashboard'suz) | `make index` · `make watch` | tek geçiş indeks / canlı izleme |
| Sadece P2 | `make api` → Ask & Retrieve sekmesi | :8000 |
| Sadece P3 | `make patch` | CLI'da tek intent, sunucusuz |
| Sadece bonus | `make test-bonus` (Ollama'sız); canlı: `POST /reindex`, `POST /patch {"dry_run":true}` | bağımsız modül testi |
| Tüm sistem | `make api` | :8000 — 4 sekme + [uygulanmış bonuslar](bonus/README.md) |
| Docker (izole) | `make up` | :8050 |

Test: `make test` (hepsi) · `make test-p1` · `make test-p2` · `make test-p3` · `make test-bonus`.

---

## 4) API uçları (P2+P3, :8000 lokal / :8050 docker)

| Uç | İşlev |
|---|---|
| `GET /status` (+`/api/*` takma adları) | indeks durumu, modeller, son event'ler |
| `GET /files` · `GET /chunks?page=&size=&path=` | dosya listesi / sayfalamalı chunk'lar |
| `GET /file?path=` | dosya içeriği (yol kaçışı engelli) |
| `POST /context` | intent → BM25 re-rank'li top-k + similarity |
| `POST /ask` | RAG; isim soruları deterministik (sembol tablosu — model OLMADAN) |
| `GET /events` | SSE dosya etkinlik akışı |
| `POST /patch` | `{"intent", "k", "max_attempts"}` → deneme kayıtları + final patch + diff |
| `POST /reindex` (bonus) | koleksiyonu sıfırlayıp tam yeniden indeksler |

## 5) Hızlı doğrulama

```bash
curl -s :PORT/status
curl -X POST :PORT/ask    -H 'Content-Type: application/json' -d '{"intent":"add fonksiyonu var mi?"}'
curl -X POST :PORT/patch  -H 'Content-Type: application/json' \
     -d '{"intent":"Add a count() method to TaskStore","dry_run":true}'
# → dry-run: sanity'den geçen önizleme + unified diff; diske DOKUNMAZ
```

## 6) Sık sorunlar

- **"lokal LLM erişilemedi"** → Ollama kapalı: `ollama serve` ya da Docker'da `make up`.
- **pip/chromadb 3.14'te patlıyorsa** → venv'i 3.11 ile yeniden aç.
- **İndeks eksik/şişti** → `POST /reindex`.
- **`make clean` venv'i silmez**; `.venv`/`.chromadb*` commite girmez (`.gitignore`).
