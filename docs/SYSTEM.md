# TheSecretCodex: sistem dokümanı

Otomatik İngilizce "çözülmemiş gizem" Shorts/Reels kanalı. Her gün bir video üretir,
YouTube, Instagram ve Facebook'a yükler, sonuçları analiz eder ve ertesi günü buna
göre iyileştirir. Tamamı ücretsiz planlarla çalışır: GitHub Actions (public repo),
Gemini free, Pexels free, Make free, Facebook Graph API.

Son güncelleme: 2026-12-17

---

## 1. Günlük akış

| Saat (TR) | UTC | İş | Dosya |
|---|---|---|---|
| 23:00 → **04:00** | 20:00 → 01:00 | Video 23:00'te üretilir, **tam 04:00'te yayınlanır** (ABD: 20:00 New York / 17:00 LA). GitHub gecikmesine karşı 02:00'de yedek tetikleme var, son 14 saatte video çıktıysa tekrar yayınlamaz. Üretim: konu, senaryo (Gemini), klipler (Pexels), seslendirme, render, release. Ardından Make webhook'u çağrılır. | `.github/workflows/daily.yml`, `scripts/generate.py` |
| ~04:05 | | Make 2. senaryo ("TSC — Publish") videoyu YouTube, Instagram ve Facebook'a yükler. | Make |
| 08:00 | 05:00 | Günlük analiz: sağlık kontrolü, metrikler, Gemini değerlendirmesi, dersler, konu kuyruğu, rapor. | `.github/workflows/daily-report.yml`, `scripts/daily_report.py` |
| 10:15, 21:15 | 07:15, 18:15 | Facebook yorumlarına yanıt verir ve yorumları beğenir. | `.github/workflows/comments.yml`, `scripts/reply_comments.py` |
| Haftalık | | YouTube/Facebook raporu ve prompt önerisi (PR). YouTube OAuth girilene kadar kısmi çalışır. | `.github/workflows/weekly-optimize.yml` |

## 2. Kendi kendini iyileştiren döngü

```
Facebook + YouTube verisi ──► Gemini analizi (08:00)
                                 │
          ┌──────────────────────┼───────────────────────┐
          ▼                      ▼                       ▼
 prompts/learnings.txt   state/topic_queue.txt    "Günlük rapor" issue
 (en fazla 8 ders +      (sıradaki 7 gerçek,      (Türkçe rapor, e-posta)
  1 deney)                tekrarsız konu)
          │                      │
          └──────────► generate.py (03:40) ◄─────┘
                       senaryo bu dersler ve bu konuyla yazılır
```

- **Ana ölçüt Facebook:** oynatma, ortalama izlenme süresi, yeni takipçi. YouTube ikincil sinyal.
- **Konu kuyruğu:** Yaklaşık 3'te 2'si kazanan türden (insan kalıntısı, kayboluş, su/buz/çöl), 3'te 1'i yeni tür denemesi. Konu satırlarında sayı ya da iddia yok, gerçek rakamları senaryo yazarı verir. Kullanılan konular `prompts/topics.txt` dosyasına eklenir ve tekrar seçilmez.
- **Değiştirilemez kurallar:** `prompts/gemini_prompt.txt` içindeki `<<<LOCKED … LOCKED>>>` blokları. Bunlar doğruluk, JSON formatı ve kapanış sorusu kuralları. Dersler bu kuralları ezemez.

## 3. Veri ve durum dosyaları (`state/`)

| Dosya | İçerik |
|---|---|
| `used_clips.txt` | Kullanılmış Pexels klip ID'leri (aynı klip tekrar kullanılmaz) |
| `history.jsonl` | Üretilen her videonun tarihi, konusu, başlığı ve klipleri |
| `metrics.jsonl` | Her sabahki YouTube izlenme ve beğeni anlık görüntüsü (büyüme ve 24 saatlik izlenme bundan hesaplanır) |
| `videos.json` | YouTube video ID'si ile senaryo eşleşmesi |
| `topic_queue.txt` | Sıradaki konular |
| `replied_comments.txt` | Yanıtlanmış ya da atlanmış Facebook yorumları |

## 4. Ayarlar (GitHub → Settings → Secrets and variables → Actions)

**Secrets**

| Ad | Ne işe yarar |
|---|---|
| `GEMINI_API_KEY` | Senaryo, analiz ve yorum yanıtları |
| `PEXELS_API` | Stok klipler |
| `MAKE_CALLBACK_URL` | Make 2. senaryonun webhook adresi (yükleme) |
| `FB_PAGE_ID` | Thesecretcodex01 sayfası (1245967438596507) |
| `FB_PAGE_TOKEN` | Süresiz sayfa token'ı (okuma, yorum yanıtlama) |

**Variables**

| Ad | Değer | Anlamı |
|---|---|---|
| `PIPELINE_MODE` | `live` | `off` yapılırsa gece video üretimi durur |
| `REPLY_MODE` | `live` | `dry` yapılırsa yorum yanıtları paylaşılmaz, sadece loglanır |
| `PUBLISH_UTC` | (boş = `01:00`) | Yayın saati, UTC. 04:00 TR = `01:00` |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Ana model. Yoğunlukta `gemini-3.5-flash-lite`'a otomatik geçer. |

## 5. Dış hizmetler

- **Make (eu1.make.com):**
  - 1. senaryo "TSC — Render Dispatch" **kapalı** (artık GitHub üretiyor).
  - 2. senaryo "TSC — Publish (Webhook→YouTube)" **açık**, yüklemeyi bu yapıyor.
  - Make'te **"Run once"a basmayın**, fazladan video yükler.
- **Meta for Developers:** `tsc-insights` uygulaması (ID 1169132075981864), geliştirme modunda. İzinler: `pages_show_list`, `pages_read_engagement`, `read_insights`, `pages_read_user_content`, `pages_manage_engagement`, `business_management`. CSGlobal sayfasına izin **verilmedi**.
- **YouTube kanalı:** UC0WcqjpqDsea0NlWDqfsuxg (veri herkese açık RSS'ten okunuyor).
- **Facebook sayfası:** Thesecretcodex01. **Instagram:** @thesecretcodex01.

## 6. Durdurma ve acil durum

| İstek | Yapılacak |
|---|---|
| Video üretimini durdur | Variables → `PIPELINE_MODE` = `off` |
| Yorum yanıtlarını durdur | Variables → `REPLY_MODE` = `dry` |
| Tek bir işi durdur | Actions → ilgili workflow → "…" → Disable workflow |
| Bir dersi ya da konuyu iptal et | `prompts/learnings.txt` veya `state/topic_queue.txt` dosyasını düzenle |
| Eski Make düzenine dön | `PIPELINE_MODE=off`, sonra Make'te 1. senaryoyu tekrar aç |

## 7. Sorun giderme

| Rapordaki belirti | Olası neden | Çözüm |
|---|---|---|
| ❌ `daily-short` başarısız | Gemini/Pexels hatası | Actions logu. Yedek model ve 3 yeniden deneme zaten var. |
| ❌ Release var ama YouTube/Facebook'ta yok | Make 2. senaryo ya da webhook | Make → senaryo → History |
| ⚠️ Facebook verisi alınamadı | `FB_PAGE_TOKEN` geçersiz | Token'ı yenile (WEEKLY_SETUP.md, Facebook bölümü) |
| "Kullanıcı Erişim Jetonu Desteklenmiyor" | Secret'a kullanıcı token'ı girilmiş | `me/accounts` sonucundaki **sayfa** token'ını gir |
| Gemini 404 "no longer available" | Model kapatıldı | `GEMINI_MODEL` değişkenini güncel modele çevir |

## 8. Açık işler

1. **Güvenlik:** Make webhook adresi ve Gemini anahtarı bir sohbette açıkça geçti. Make'te webhook adresini yenileyip `MAKE_CALLBACK_URL`'i güncelleyin. AI Studio'da yeni bir anahtar oluşturup `GEMINI_API_KEY`'i güncelleyin, eskisini silin.
2. **YouTube Analytics (OAuth):** "Kaydırıp geçme" ve izlenme süresi verisi için gerekli. YouTube'da aynı videolar Facebook'tan çok daha az dağıtılıyor (adımlar WEEKLY_SETUP.md'de).
3. ~~Para kazanma takibi~~ ✔ (her sabahki raporda; Facebook "İçeriklerden Para Kazanma" şartları: 10.000 takipçi + 28 günde 150.000 görüntüleme)
4. ~~Instagram açıklaması~~ ✔ (etiketler artık `#Etiket` biçiminde; Make'e dokunulmadı)
5. ~~Facebook "Yapılacaklar"~~ ✔ (yalnızca mesaj/yorumlar; yorumlar otomatik yanıtlanıyor)

## 9. 29 Aralık 2026 değişiklikleri

- **Make kotası:** Ücretsiz plan ayda 512 MB veri taşır, her video kendi boyutu kadar harcar. Kota 29 Aralık'ta doldu, 1 Ocak 10:51 TR'de sıfırlanır. Videolar en fazla 14 MB (`MAX_MB`, daily.yml).
- **Günde tek video (04:00 TR).** Meta'nın 17 Aralık 2026 tarihli kuralı, şablonla seri üretilen içeriği para kazanma dışında bırakıyor.
- **Klip kontrolü:** Gemini aday kliplerin karelerine bakar, uymayanı eler (`vet_clips`, generate.py).
- **Tekrar engeli:** Son 14 videoya benzeyen konu ertelenir, son 30 başlığa benzeyen başlık reddedilir.
- **Facebook ve Instagram artık GitHub'dan yükleniyor** (`scripts/publish_meta.py`), Make yalnızca YouTube'a yüklüyor. İzin kontrolü: Actions → `meta-check` (hiçbir şey paylaşmaz).
- `tsc-insights` uygulaması yayında (Live). Ek izinler: `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`.
