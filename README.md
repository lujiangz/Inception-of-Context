# IoC — Inception of Context

%100 yerel AI kod asistanı: **indeksle → soru-cevap (RAG) → patch döngüsü**.
Kod tabanı AST bazlı parçalara ayrılıp ChromaDB'ye gömülür; sorular yerel Ollama LLM'i ile
cevaplanır; "add a method X" gibi intent'ler yapısal JSON patch'e çevrilip uygulanır,
`ioc.config.yml` doğrulayıcısıyla (validator) kontrol edilir, gerektiğinde birebir geri alınır.

## Repo yapısı

```
Inception-of-Context/
├── p1/     indeksleme + senkronizasyon + dashboard (Overview + Files) → index.py · indexer.py · dashboard.py · test_indexer.py
├── p2/     FastAPI Architect API + RAG + BM25 yeniden sıralama        → api.py · server.py · test_api.py
├── p3/     patch döngüsü (üret/sanity/uygula/doğrula/geri al)         → patch_loop.py · test_patch.py
├── bonus/  uygulanan bonuslar + test ([kapsam](bonus/README.md))      → reindex.py · dryrun.py · diffwork.py · test_bonus.py
├── demo/   sistemin hedef aldığı demo uygulama + ioc.config.yml
└── Dockerfile · docker-compose.yml · Makefile · README.md · .gitignore
```

Bağımlılık sırası (gereksinimler gereği): **index → retrieval → patch loop**. P3, P2'nin
retrieval/sembol modülünü kullanır (API sunucusunun açık olması gerekmez).

---

## 1) Yerel çalıştırma (macOS / Linux / Windows)

### Ön gereksinimler

| Araç | Not |
|---|---|
| Python 3.11–3.13 | `brew install python@3.11` |
| Ollama | https://ollama.com/download · yerel model sunucusu |

### Kurulum + model indirme (bir kez)

```bash
cd Inception-of-Context

# 1a. sanal ortam
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1b. LLM ağırlıkları (~3.8 GB toplam)
ollama pull qwen2.5:3b             # 1.9 GB — soru-cevap
ollama pull qwen2.5-coder:3b       # 1.9 GB — patch üretimi
```

İndirilenler nerede (bir kez iner, sonrasında çevrimdışı çalışır):

| Ne | Konum | Boyut |
|---|---|---|
| LLM ağırlıkları | `~/.ollama/models` (`ollama list` ile görünür) | 2 × 1.9 GB |
| Embedding modeli (ChromaDB ilk indekslemede otomatik indirir) | `~/.cache/chroma/onnx_models/all-MiniLM-L6-v2` | ~170 MB |
| Vektör indeksi | `.chromadb/` (commit'e girmez) | — |
| Docker'da ağırlıklar | volume (aşağıya bakın) | ~4 GB |

### Çalıştırma

```bash
make api          # http://localhost:8000 — 4 sekmeli dashboard + PATCH uçları
make test         # p1+p2+p3+bonus öz-denetimleri (Ollama GEREKMEZ)
make patch        # CLI: tek intent çalıştırır, JSON sonucunu yazdırır
make clean        # demo çalışma zamanı kalıntılarını temizler
```

Tekil testleri doğrudan çalıştırmak için:
```bash
.venv/bin/python p1/test_indexer.py
.venv/bin/python p2/test_api.py
.venv/bin/python p3/test_patch.py
.venv/bin/python bonus/test_bonus.py
```

Makefile `.venv`'i otomatik bulur; elle `PYTHON=` vermek gerekmez.
Ollama farklı bir adresteyse: `OLLAMA_HOST=http://host:port make api`.
Sunucu Ctrl+C ile durur; `.chromadb` kalıcıdır (yeniden açılışta sıfırdan indekslenmez).

---

## 2) Docker ile çalıştırma (izole ortam — gereksinimlerde isteniyor)

```bash
make up           # ioc (8050) + ollama (11435) + otomatik model indirme — otomatik/idempotent
make status       # container durumları + port sağlığı + yüklü modeller
make down         # container'ları siler (volume'lar korunur)
make down-all     # tam silme: volume'lar da silinir → ağırlıklar yeniden indirilir
```

- İlk `make up` ~1-2 dk sürer (`Dockerfile` imaj kurulumu + ONNX indirmesi; imaj ve volume'lar cache'de kalır).
  Sonraki açılışlar hızlıdır ve ağırlıklar indirildikten sonra sistem tamamen çevrimdışı çalışır.
- Tarayıcı: **http://localhost:8050** (yerel çalıştırmadaki 8000'den farklıdır).
- ioc container'ı Ollama'ya iç ağdan `http://ollama:11434` ile bağlanır; host tarafı 11435'te
  yayınlanır (yerel Ollama 11434'te çalışıyorsa çakışma olmaz).
- Container kendi indeksini `IOC_DB_PATH=/app/.chromadb-docker` altında tutar; host'taki
  `.chromadb` ile çakışmaz, böylece iki mod aynı anda çalışabilir.

Docker'da neler nereye iner:

| Ne | Konum |
|---|---|
| LLM ağırlıkları | Docker volume `<proje-adı>_ollama` (container'da `/root/.ollama`) |
| Embedding cache'i | Docker volume `<proje-adı>_chroma-cache` (container'da `/root/.cache/chroma`) |
| Vektör indeksi | repo içindeki `.chromadb-docker/` |

Volume adlarını görmek için: `docker volume ls | grep ollama` (ad, klasör adından üretilir).

---

## 3) Part başına çalıştırma

| İstek | Komut | Sonuç |
|---|---|---|
| Yalnızca P1 gösterimi | `make dashboard` | :8050 (Overview + Files sekmeleri; soru-cevap ve üretim yok) |
| Yalnızca P1 (dashboard'suz) | `make index` · `make watch` | tek geçişlik indeksleme / canlı izleme |
| Yalnızca P2 | `make api` → Ask & Retrieve sekmesi | :8000 |
| Yalnızca P3 | `make patch` | CLI'da tek intent, sunucusuz |
| Yalnızca bonus | `make test-bonus` (Ollama'sız); canlı: `POST /reindex`, `POST /patch {"dry_run":true}` | bağımsız modül testi |
| Tüm sistem | `make api` | :8000 — 4 sekme + [uygulanan bonuslar](bonus/README.md) |
| Docker (izole) | `make up` | :8050 |

Testler: `make test` (hepsi) · `make test-p1` · `make test-p2` · `make test-p3` · `make test-bonus`.

---

## 4) API uçları (P2+P3, :8000 yerel / :8050 Docker)

| Uç | İşlev |
|---|---|
| `GET /status` (+`/api/*` takma adları) | indeks durumu, modeller, son event'ler |
| `GET /files` · `GET /chunks?page=&size=&path=` | dosya listesi / sayfalanmış chunk'lar |
| `GET /file?path=` | dosya içeriği (path traversal engellenir) |
| `POST /context` | intent → BM25 ile yeniden sıralanmış top-k + similarity |
| `POST /ask` | RAG; isim soruları deterministik yanıtlanır (sembol tablosu — model OLMADAN) |
| `GET /events` | SSE dosya etkinlik akışı |
| `POST /patch` | `{"intent", "k", "max_attempts"}` → deneme kayıtları + final patch + diff |
| `POST /reindex` (bonus) | koleksiyonu sıfırlayıp tam yeniden indeksler |

## 5) Hızlı doğrulama

```bash
curl -s http://localhost:8050/status
curl -X POST http://localhost:8050/ask -H 'Content-Type: application/json' \
     -d '{"intent":"add fonksiyonu var mi?"}'
curl -X POST http://localhost:8050/patch -H 'Content-Type: application/json' \
     -d '{"intent":"Add a count() method to TaskStore","dry_run":true}'
# → dry-run: sanity kontrolünden geçen önizleme + unified diff; diske DOKUNMAZ
```

## 6) Sık karşılaşılan sorunlar

- **"yerel LLM'e erişilemedi"** → Ollama kapalı: `ollama serve` çalıştırın ya da Docker'da `make up` kullanın.
- **pip/chromadb Python 3.14'te hata veriyorsa** → venv'i Python 3.11 ile yeniden oluşturun.
- **İndeks eksik veya şişmişse** → `POST /reindex`.
- **`make clean` venv'i silmez**; `.venv` ve `.chromadb*` commit'e girmez (`.gitignore`).
