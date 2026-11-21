# Değişiklik Kaydı

`en.subject.pdf` gereksinimlerine göre yapılan inceleme sonrası uygulanan tüm değişiklikler.
Her madde: **Ne** değişti · **Neden** yapıldı · **Nerede**.

Önce kod, `en.subject.pdf` ile satır satır karşılaştırıldı. Zorunlu gereksinimlerin (P1/P2/P3)
hepsi mevcuttu; bulunan sorunlar "doğruluk/sağlamlık", "eksik/zayıf" ve "gereksiz" olarak
gruplandı ve aşağıda uygulandı. Sonra gerçek Ollama modelleriyle yapılan testlerde ek bir sorun
(modelin dosyayı bozması) çıktı; o da bölüm 4'te çözüldü.

---

## 1) Yanlış / riskli bulunanlar

### 1.1 Sunucu event loop'u bloklanıyordu
- **Ne:** `/status`, `/files`, `/file`, `/chunks`, `/context`, `/ask`, `/patch` ve `/reindex`
  handler'ları `async def` yerine düz `def` yapıldı. Aynı anda yalnız bir gerçek patch döngüsü
  çalışabiliyor (ikincisi `409` döner); dry-run bu kilide takılmaz. `retrieve` içindeki Chroma
  sorgusu `svc.lock` altına alındı.
- **Neden:** `async def` içinde dakikalarca süren senkron çağrılar (LLM isteği, patch döngüsü)
  event loop'u tutuyordu; patch/ask sürerken dashboard, `/status` ve `/events` (SSE) donuyordu.
  Handler'lar artık FastAPI'nin threadpool'unda koşuyor. Eşzamanlı istekler artık mümkün olduğu için
  patch kilidi ve Chroma kilidi eklendi (iki patch döngüsünün snapshot/rollback'i çakışmasın).
- **Nerede:** `p2/api.py`, `bonus/reindex.py`
- **Doğrulama:** Patch sürerken `/status` 0,01 sn'de yanıt verdi; ikinci patch `409` döndü.

### 1.2 API ağa açıktı ve kimlik doğrulaması yok
- **Ne:** Sunucular varsayılan olarak `127.0.0.1`'de dinliyor (`--host` parametresi eklendi).
  Docker portları `127.0.0.1:8050` ve `127.0.0.1:11435` olarak yayınlanıyor. Container içinde
  `CMD` `--host 0.0.0.0` kullanıyor (container içi dinleme gerekli; dışarı açılış yalnız compose
  eşlemesiyle).
- **Neden:** `0.0.0.0`'a bağlı, kimlik doğrulamasız `POST /patch` aynı ağdaki herkesin diske
  yazdırmasına ve `GET /file` ile dosya okumasına izin veriyordu.
- **Nerede:** `p2/server.py`, `p1/index.py`, `p1/dashboard.py`, `docker-compose.yml`, `Dockerfile`

### 1.3 `--- ` marker'ı meşru kodu reddediyordu
- **Ne:** Çıplak `--- ` artık "retrieval marker sızması" sayılmıyor; yalnızca gerçek retrieval
  chunk başlığı (`--- yol:başlangıç-bitiş (tür)`) reddediliyor.
- **Neden:** `# --- yardımcılar ---` gibi yorumlar veya YAML ayırıcıları yanlışlıkla sert red
  alıyordu. PDF "retrieval marker'larını reddet" der; bunların hepsini değil.
- **Nerede:** `p3/patch_loop.py` (`MARKERS`, `CHUNK_HEADER_RE`)

### 1.4 Stub kuralı dosyadaki eski kodu da cezalandırıyordu
- **Ne:** Stub kontrolü artık yalnızca patch'in **eklediği** stub'ları sayıyor (yeni içerikteki
  stub'lar − eski içerikteki stub'lar).
- **Neden:** Dosyada zaten `pass` gövdeli bir fonksiyon (soyut metot, boş `__init__`) varsa, o
  dosyaya yapılan her `modify` reddediliyordu.
- **Nerede:** `p3/patch_loop.py` (`sanity_check`)

### 1.5 Sembol tablosu düzyazıdan sahte sembol üretiyordu
- **Ne:** Sembol çıkarma yalnızca `.py` ve kod uzantılarında (`.js`, `.ts`, `.go`, `.java`,
  `.rs`, `.c`, `.cpp`, `.cs`, `.kt`, `.swift`, `.php`, `.scala` …) çalışıyor.
- **Neden:** `.md`/`.yml`/`.json` içindeki "function returns the total" gibi satırlar `returns`
  sembolünü üretiyordu. PDF `/ask`'ın uydurma sembol söylememesini (doğruluğunu) istiyor.
- **Nerede:** `p2/api.py` (`CODE_EXT`, `build_symbols`)

### 1.6 Bağımlılıklar sabitlenmemişti
- **Ne:** `requirements.txt` üst sınırlı sürüm aralıklarına çevrildi (ör. `chromadb>=1.0,<2`).
- **Neden:** Sürümsüz paketler, değerlendiricinin makinesinde sonradan çıkan major sürümle
  projeyi kırabilir. Kesin sürüm sabitlemedim; test edemediğim bir kombinasyonu sabitlemek riskliydi.
- **Nerede:** `requirements.txt`

### 1.7 Dockerfile'da kaynak kodu yoktu
- **Ne:** `COPY . .` eklendi; README'deki "ONNX Dockerfile'da iniyor" ifadesi düzeltildi
  (embedding modeli ilk indekslemede inip volume'da kalır).
- **Neden:** İmaj yalnızca `requirements.txt`'i içeriyordu, kod bind-mount ile geliyordu; tek
  başına `docker run` çalışmazdı. README'deki açıklama da gerçeği yansıtmıyordu.
- **Nerede:** `Dockerfile`, `README.md`

### 1.8 Model gösterimi tutarsızdı
- **Ne:** `IOC_LLM_MODEL` ortam değişkeni eklendi (soru-cevap modeli). `PATCH_MODEL` artık tek
  yerde (`p1/indexer.py`) tanımlı, `IOC_PATCH_MODEL` ile değişebilir. `/status` `patch_model`
  döndürüyor, Overview'da iki model ayrı gösteriliyor.
- **Neden:** Overview yalnız `qwen2.5:3b` gösteriyordu; patch'te kullanılan `qwen2.5-coder:3b`
  görünmüyordu. PDF Overview'da "kullanılan LLM"yi ister. Soru-cevap modeli env ile değişemezken
  patch modeli değişebiliyordu.
- **Nerede:** `p1/indexer.py`, `p1/dashboard.py`, `p3/patch_loop.py`

---

## 2) Eksik / zayıf bulunanlar

### 2.1 Doğrulama komutu çok zayıftı
- **Ne:** `demo/ioc.config.yml` artık `python -m py_compile {files} && python -m unittest
  discover -s . -p "test_*.py"` çalıştırıyor. Yeni `demo/test_store.py` (4 birim testi) eklendi.
- **Neden:** Yalnız `py_compile` sözdizimini kontrol eder; mantığı bozan patch geçerdi. PDF,
  "non-trivial validation hook" için daha zengin bir doğrulama önerir. Gerçek test: `add()`
  içinde `next_id`'yi bozunca zincir `FAILED` döndü.
- **Nerede:** `demo/ioc.config.yml`, `demo/test_store.py`

### 2.2 Chunk hash'i kullanılmıyordu
- **Ne:** Chunk id'leri içerik hash'inden türüyor (`yol:hash:sıra`). Dosya değişince değişmeyen
  chunk'lar yeniden gömülmüyor (yalnız satır aralığı metadata'sı güncelleniyor); yeni olanlar
  ekleniyor, kaybolanlar siliniyor.
- **Neden:** PDF "chunk'ları hash'le ki gerçek değişikliği tespit edebil" der. Önceden hash
  metadata'ya yazılıyor ama kullanılmıyordu; dosya değişince tüm chunk'lar silinip yeniden
  gömülüyordu. Eski id formatlı indeksler ilgili dosya değişince kendiliğinden yenilenir.
- **Nerede:** `p1/indexer.py` (`sync_file`)

### 2.3 README yalnızca Türkçeydi, Windows iddiası yanlıştı
- **Ne:** İngilizce "Quick start" bölümü eklendi. "Windows" ifadesi "WSL2 veya Docker" olarak
  düzeltildi. Yerel bağlama, ortam değişkenleri, doğrulama zinciri ve patch protokolü belgelendi.
- **Neden:** Konu İngilizce; Türkçe bilmeyen bir değerlendirici README'den başlatamazdı.
  Makefile `.venv/bin/python` ve POSIX araçlarına dayandığı için "Windows desteği" doğru değildi.
- **Nerede:** `README.md`

---

## 3) Gereksiz / temizlik

| Ne | Neden | Nerede |
|---|---|---|
| `demo/store.py`: `TITLE_HELP`, `count`, `clear`, `todo_ids` silindi, dosya sonu düzeltildi | Hiçbir yerde kullanılmıyordu; patch denemelerinden kalma, bozuk çeviri docstring'li kod. `count`/`clear` ayrıca README ve dashboard'daki örnek intent'lerle çakışıyordu (örnek "count() ekle" anlamsız oluyordu) | `demo/store.py` |
| `.dockerignore`: var olmayan `eksikler.md` kaldırıldı, `en.subject.pdf` eklendi | Ölü satır; PDF imaja girmemeli | `.dockerignore` |
| `Makefile`: `.PHONY` içindeki olmayan `tests` hedefi kaldırıldı | Tanımsız hedef | `Makefile` |
| `docker-compose.yml`: tekrarlanan `command:` kaldırıldı | Dockerfile `CMD`'siyle aynıydı | `docker-compose.yml` |
| `p3/patch_loop.py`: `_call_generate` (imza yansıtması) ve `_import_names` (regex import ayrıştırıcı) kaldırıldı | Yalnız test stub'larına uyum için yazılmış yansıtma hilesi; aynı işi yapan iki import ayrıştırıcı. Tek AST yolu kaldı; test stub'ları `k=8` alacak şekilde güncellendi | `p3/patch_loop.py`, `bonus/dryrun.py`, testler |
| `en.subject.pdf` `.gitignore`'a eklendi | Kökte izlenmeyen 2,5 MB dosya; silinmedi, yalnızca commit dışı bırakıldı | `.gitignore` |

---

## 4) Gerçek modelle testte çıkan sorun: P3 "ekleme modu"

- **Ne:** Model, mevcut dosyaya **yeni kod** eklerken artık tam dosyayı yeniden yazmıyor; yalnızca
  `{"op":"modify","insert_after":"<fonksiyon/metot/sınıf adı|END>","code":"…"}` veriyor. Tam dosya
  içeriğini sistem birleştiriyor (dosyanın kalanı bayt-bayt korunur, girinti ayarlanır, sonuç
  derlenmiyorsa hata mesajı modele geri beslenir). **Nihai patch yine PDF'teki
  `{summary, files:[{path, op, content}]}` biçimindedir**; mevcut satırları değiştirmek için model
  hâlâ tam `content` verir.
- **Neden:** Gerçek `qwen2.5-coder:3b` ile `modify` intent'i ~1/4 başarılıydı. Ham çıktılar,
  modelin yeni metodu doğru yazdığını, ama dosyanın geri kalanını yeniden yazarken kopyalama
  hataları yaptığını gösterdi (kapanış parantezini ve `Path` import'unu düşürüyor, docstring'i
  bozuyor). Ekleme modu bu hata sınıfını ortadan kaldırdı: `modify`/ekleme 5/5, yeni dosya
  oluşturma 4/5 (gerçek model, ilk denemelerde).
- **Küçük modele tolerans (aynı testlerden çıkan bulgular):**
  - Çapa imza olarak gelebilir (`def add(self, t):`, `add()`, `Sinif.metot`) → ada indirgenir.
  - JSON string'inde ham satır sonu (`strict=False`) ve kaçırılmamış iç çift tırnak (`task["id"]`)
    onarılır.
  - Var olmayan dosyaya "ekleme" yeni dosya oluşturma sayılır; `create` işleminde `code` alanı
    içerik olarak kabul edilir.
  - Sınıf çapası + `self` metodu → sınıfın içine girer.
- **Koruma:** İstek `rename`/`replace`/`refactor`/"yeniden adlandır"/"değiştir" gerektiriyorsa
  ekleme modu reddedilir ve model tam `content` vermeye yönlendirilir. Aksi halde model yeni metodu
  ekleyip eskisini bırakıyor, doğrulama yeşil çıkıyor ama istek karşılanmamış oluyordu (yanlış
  "başarı"). Şimdi bu tür isteklerde dürüstçe rollback oluyor.
- **Nerede:** `p3/patch_loop.py` (`_insert_code`, `_expand_inserts`, `_norm_anchor`,
  `REWRITE_INTENT_RE`, `_extract_json`, `GEN_PROMPT`), `README.md`

---

## 5) Eklenen / güncellenen testler

| Dosya | Eklenen kontrol |
|---|---|
| `p1/test_indexer.py` | Değişmeyen chunk'ın id'si korunur; yeni fonksiyon eklenince yalnız 1 chunk eklenir |
| `p2/test_api.py` | `.md` düzyazısı sahte sembol üretmez |
| `p3/test_patch.py` | Yorumdaki `---` marker değil; önceden var olan stub'a izin, yeni stub'a red; ekleme modu (çapa türleri, girinti, sınıf içi, hata durumları, bayt-bayt koruma); ham satır sonlu ve iç tırnaklı JSON onarımı; rename isteğinde ekleme reddi; `create`+`code`; var olmayan dosya → create |
| `p3/test_patch.py`, `bonus/test_bonus.py` | `generate` stub'ları `k=8` parametresini alıyor |
| `demo/test_store.py` (yeni) | Demo deposu birim testleri; doğrulama zincirinin ikinci halkası |

---

## 6) Doğrulama özeti

- `make test`: P1, P2, P3 ve bonus testlerinin hepsi geçti.
- Sahte Ollama ile canlı sunucu testi (24 kontrol): watcher oluşturma/değiştirme/silme, SSE,
  `/ask` doğruluğu, patch başarısı, 3 deneme sonra byte-byte rollback, dry-run, `/reindex`,
  patch sürerken `/status`'un bloklanmaması — hepsi geçti.
- Gerçek Ollama ile: `/ask` (RAG), `modify`/ekleme 5/5, yeni dosya 4/5, doğru üretilen kod
  çalıştırılarak kontrol edildi (`list_pending()` ve `format_task` beklenen çıktıyı verdi).
- `make up` / `make status` / `make down` ve Docker'da dashboard + `/ask` + `/context` çalıştırıldı.
- `make api` ve `make patch` yerel modda çalıştırıldı.

## 7) Bilinen sınırlar

- 3B model, mevcut kodu **değiştiren** (rename vb.) isteklerde genelde başarısız olur; sistem
  bunu 3 denemeden sonra birebir rollback ile sonlandırır (PDF'in öngördüğü davranış).
- Docker'daki Ollama bazı makinelerde (ör. macOS + VM) çok yavaştır (bu makinede ~0,34 token/sn);
  patch üretimi zaman aşımına düşebilir. Yerel Ollama (`make api`) hızlıdır.
- Otomatik Git commit, Docker SDK ile crash döngüsü ve canlı validation SSE bonusları
  uygulanmamıştır (bkz. `bonus/README.md`).
- Docker imajının temiz bir makinede sıfırdan indirmesi (~4 GB model) test edilmedi; modeller
  önceden volume'daydı.
