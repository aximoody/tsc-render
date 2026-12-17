# Büyüme planı (17 Aralık 2026)

İki strateji ajanının (YouTube Shorts ve Facebook Reels) önerileri bir eleştirmen ajan tarafından süzüldü.
Amaç en yüksek izlenme. Her değişiklik ayrı bir metrikle ölçülüyor ki neyin işe yaradığını ayırt edebilelim.

## Başlangıç durumu (Facebook, son 28 gün, 17 Aralık)
- 25.568 görüntüleme. Etkileşim oranı %0,6 (148 etkileşim).
- 3 saniye izlenme oranı %52, yani izleyenlerin yaklaşık yarısı ilk 3 saniyede geçiyor.
- Öne çıkan iki video: Mary Celeste (4.125) ve Dyatlov (4.284). Geri kalanlar 200 ile 270 arasında.
- Tutan iki videonun ortak noktası: ünlü vaka, kaybolan ya da kaçan insanlar, sade başlık.
  Yalnızca 2 videoya dayandığı için kesin sonuç değil, test edilecek bir hipotez.

## Hemen canlıya alınanlar
| Değişiklik | Nerede | Ölçülen metrik |
|---|---|---|
| Kapanış sorusu açık uçlu, sonunda "Tell me in the comments." | prompt, render | Etkileşim oranı |
| Kırmızı SUBSCRIBE kutusu kaldırıldı | render.py | 3 saniye izlenme oranı |
| İlk sahnenin altyazısı ilk kareden itibaren ekranda, büyük ve beyaz | render.py | 3 saniye izlenme oranı |
| Altyazılar platform düğmelerinin üstüne taşındı (MarginV 260 → 500) | render.py | 3 saniye izlenme oranı |
| Seslendirmenin başındaki sessizlik kırpıldı | tts.py | 3 saniye izlenme oranı |
| 14 günlük konu sırası: ünlü kaybolma vakaları öne alındı; doğruluğu şüpheli 4 konu çıkarıldı (kristal kafatasları, Torino Kefeni, çığlık atan kafatasları, Octavius) | Make formülü (`docs/make_gemini_field.txt`) | Reel başına medyan izlenme |

## 14 günlük değerlendirme (18–31 Aralık arası 14 video)
1. **3 saniye izlenme oranı**: şu an %52, hedef %60 ve üzeri.
   %55'in altında kalırsa altyazı konumu geri alınır ve üstte ayrı bir kanca yazısı test edilir.
2. **Reel başına medyan izlenme**: şu an yaklaşık 250, hedef 1.000 ve üzeri.
   Ayrıca 14 videodan en az 3'ünün 3.000'i geçmesi hedefleniyor.
3. **Etkileşim oranı**: şu an %0,6, hedef %1 ve üzeri. 14 videodan en az 10'una yorum gelmesi hedefleniyor.

## Veri gelince yapılacaklar
- **8. günden sonra, prompt'ta:**
  - Altyazılarda sayılar rakamla yazılacak.
  - Klip arama kelimelerinin ilki, birinci sahnede adı geçen nesne olacak.
  - Ünlü vakanın adı 2. sahneye ve açıklamanın ilk cümlesine yazılacak, başlığa yazılmayacak.
- **Pexels klip seçimi GitHub'a taşınacak.** Hazır `fetch_clips.py` dosyası kullanılacak, daha önce kullanılan klipler tekrar seçilmeyecek. Bu Make'in işlem sayısını da düşürür.
- **Sonra karar verilecekler:** video süresini 15–17 saniyeye indirmek ve sonu başa bağlamak. Kapanış sorusunun 10 videoluk verisi gelince bakılacak.
- **Hafif yakınlaşma efekti (push-in):** yalnızca 3 saniye oranı %58'in altında kalırsa denenecek.

## Reddedilenler
- **Konu listesini Make'in GitHub'dan okuması:** ayda 30 işlem ekliyor, oysa tek bir yapıştırmayla bedavaya yapılabiliyor.
- **Başlığa vakanın adını koymak / başlıkta 100'den büyük sayı kullanmamak:** 30 videonun verisi bunu desteklemiyor.
- **"Başlık A, The ya da In ile başlamasın" kuralı:** tutan iki videonun başlığı da bu kuralı çiğniyordu.
