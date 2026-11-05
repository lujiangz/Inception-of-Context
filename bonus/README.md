# Bonus kapsamı

## Uygulanan bonuslar

- **Tam yeniden indeksleme:** `POST /reindex` ve `POST /api/reindex` (`reindex.py`).
- **Dry-run:** `POST /patch` isteğinde `{"dry_run": true}`; diske dokunmadan patch ve diff önizlemesi (`dryrun.py`).
- **Visual diff:** dry-run ve başarılı patch yanıtlarında dosya bazlı unified diff (`diffwork.py`).

Testler Ollama gerektirmez:

```bash
make test-bonus
```

## Uygulanmayanlar

Otomatik Git commit, Docker SDK ile crash döngüsü ve canlı validation SSE bu repoda uygulanmamıştır. Dokümantasyondaki bonus ifadeleri yalnızca yukarıdaki üç özelliği kapsar.
