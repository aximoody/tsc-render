# Haftalık otomatik iyileştirme: kurulum

Her pazartesi 08:17'de (Türkiye saati) `weekly-optimize` workflow'u çalışır:
YouTube verisini çeker, Gemini'ye analiz ettirir ve bir **Pull Request** açar.
Sen merge etmeden canlı akışta hiçbir şey değişmez.

Gereken secret'lar:
- `GEMINI_API_KEY` (zorunlu)
- YouTube için: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`
- Facebook için: `FB_PAGE_ID`, `FB_PAGE_TOKEN`

YouTube ya da Facebook'tan biri bağlı olsa da çalışır.

> Şifreleri ve token'ları sohbete yapıştırma. Hepsi doğrudan GitHub secrets'a girilecek.

---

## A. Google Cloud projesi ve API'ler (bir kez)

1. **console.cloud.google.com** adresine YouTube kanalının sahibi olan Google hesabıyla gir.
2. Üst çubuktaki proje seçiciye tıkla, ardından **New Project**'e bas.
   Ad olarak `tsc-analytics` yaz ve **Create**'e bas. Proje oluşunca onu seç.
3. Sol menüden **APIs & Services**, ardından **Library**'yi aç.
4. Arama kutusuna `YouTube Data API v3` yaz, sonuca tıkla ve **Enable**'a bas.
5. Library'ye geri dön. `YouTube Analytics API` yaz, sonuca tıkla ve **Enable**'a bas.

## B. OAuth izin ekranı

1. **APIs & Services**, ardından **OAuth consent screen**'e gir (yeni arayüzde adı **Google Auth Platform**).
2. **Get started** ya da **Configure**'a bas.
   - App name: `tsc-analytics`
   - User support email: kendi e-postan
   - Audience: **External**
   - Contact email: kendi e-postan
   - Sonra **Create**'e bas.
3. **Audience** sekmesinde **Test users** bölümüne gir, **Add users**'a bas, kanalın Google hesabını ekle ve kaydet.
4. **Önemli:** Aynı sekmede **Publish app** düğmesine bas ve **In production**'a al.
   *Testing* modunda kalırsa refresh token 7 günde ölür ve döngü durur.
   Google uygulamayı doğrulamadığı için uyarı gösterir. Uygulamayı sadece sen kullanacağın için bunun bir sakıncası yok.

## C. Client ID ve Client Secret

1. **APIs & Services**, ardından **Credentials**'a gir. **+ Create credentials**'tan **OAuth client ID**'yi seç.
2. Application type: **Web application**. Name: `tsc-weekly`.
3. **Authorized redirect URIs** altında **+ Add URI**'ye bas ve tam olarak şunu yaz:
   `https://developers.google.com/oauthplayground`
4. **Create**'e bas. Açılan pencerede **Client ID** ve **Client secret** görünür.
   İkisini de bir kenara kopyala (sonra **Download JSON** ile de alabilirsin).

## D. Refresh token (tarayıcıdan, telefondan da olur)

1. **developers.google.com/oauthplayground** adresini aç.
2. Sağ üstteki ⚙️ (OAuth 2.0 configuration) simgesine bas:
   - **Use your own OAuth credentials** kutusunu işaretle.
   - OAuth Client ID alanına C adımındaki **Client ID**'yi yapıştır.
   - OAuth Client secret alanına C adımındaki **Client secret**'ı yapıştır.
   - **Close**'a bas.
3. Soldaki *Step 1* kutusunun en altındaki "Input your own scopes" alanına şu iki satırı boşlukla ayırarak yaz:
   `https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly`
4. **Authorize APIs**'e bas. Kanalın hesabını seç.
   "Google hasn't verified this app" uyarısı çıkarsa **Advanced**, ardından **Go to tsc-analytics**'e bas.
   İki izni de onayla.
5. *Step 2* ekranında **Exchange authorization code for tokens**'a bas.
6. Çıkan **Refresh token** değerini kopyala. Bu değer `YT_REFRESH_TOKEN` olacak.

> Kanalın bir **Brand Account** ise 4. adımda hesap listesinden kişisel hesabı değil, kanalın kendisini seç.

## E. Gemini API anahtarı

Make'te kullandığın anahtarı burada da kullanabilirsin. Yeni bir anahtar istersen:
**aistudio.google.com** adresine gir, **Get API key**'e bas, ardından **Create API key**'e bas ve anahtarı kopyala.

## F. GitHub secrets

1. github.com/aximoody/tsc-render adresinde **Settings**'e gir. Soldan **Secrets and variables**, ardından **Actions**'ı aç.
2. **New repository secret** ile şu 4 secret'ı tek tek ekle:

   | Name | Value |
   |---|---|
   | `YT_CLIENT_ID` | C adımındaki Client ID |
   | `YT_CLIENT_SECRET` | C adımındaki Client secret |
   | `YT_REFRESH_TOKEN` | D adımındaki Refresh token |
   | `GEMINI_API_KEY` | E adımındaki anahtar |

3. İsteğe bağlı olarak **Variables** sekmesinden şunları ekleyebilirsin:
   - `GEMINI_MODEL`: varsayılan `gemini-2.5-flash`
   - `REVIEW_DAYS`: varsayılan `28`

## G. PR açma izni

1. **Settings**'e gir. Soldan **Actions**, ardından **General**'ı aç.
2. En alttaki **Workflow permissions** bölümünde şunları seç:
   - **Read and write permissions**
   - **Allow GitHub Actions to create and approve pull requests** kutusunu işaretle.
3. **Save**'e bas.

## H. İlk deneme

1. **Actions** sekmesine gir. Soldan **weekly-optimize**'ı seç, **Run workflow**'a bas, ardından tekrar **Run workflow**'a bas.
2. Çalışma yeşil bitince **Pull requests** sekmesinde `Weekly review <tarih>` adında bir PR görürsün.
   PR'ın açıklamasında rapor, **Files changed** sekmesinde de prompt değişikliği yer alır.
3. Değişiklik mantıklıysa **Merge**'e bas. Mantıklı değilse PR'ı kapat.

---

## Prompt'taki LOCKED blokları

`prompts/gemini_prompt.txt` içinde aşağıdaki işaretlerin arasında kalan kısım Gemini tarafından **asla** değiştirilemez:

```
<<<LOCKED
...çıktı formatı, konu rotasyonu, kapanış sorusu kuralı...
LOCKED>>>
```

Gemini bu blokları bozarsa öneri reddedilir ve PR'a yalnızca rapor eklenir. Böylece Make'in okuduğu format hiçbir zaman kırılmaz.

## Facebook Reels verisi (FB_PAGE_ID + FB_PAGE_TOKEN)

Yalnızca Facebook bağlıysa da çalışır. YouTube kurulmadan önce de yapılabilir.

1. **developers.facebook.com** adresine Facebook sayfasının yöneticisi olan hesapla gir.
   Sağ üstteki **My Apps**'e, ardından **Create App**'e bas.
2. Kullanım amacı (use case) olarak **Other**'ı seç, **Next**'e bas. Tür olarak **Business**'ı seç, **Next**'e bas.
   App name olarak `tsc-insights` yaz ve **Create app**'e bas. Şifre sorarsa gir.
3. **developers.facebook.com/tools/explorer** adresini (Graph API Explorer) aç. Sağ panelde:
   - **Meta App**: `tsc-insights`
   - **User or Page**: **Get User Access Token**
   - **Permissions** altındaki **Add a Permission** ile şu üç izni ekle:
     `pages_show_list`, `pages_read_engagement`, `read_insights`
   - **Generate Access Token**'a bas. Açılan pencerede **TheSecretCodex** sayfasını seç ve izin ver.
4. Token kutusunun solundaki mavi **ⓘ** simgesine bas, ardından **Open in Access Token Tool**'a bas.
   Açılan sayfanın en altındaki **Extend Access Token** düğmesine bas ve çıkan uzun token'ı kopyala.
5. Graph API Explorer'a geri dön. Kopyaladığın uzun token'ı üstteki **Access Token** kutusuna yapıştır.
   Sorgu kutusuna `me/accounts` yaz ve **Submit**'e bas.
6. Sonuçta sayfanın satırında iki değer görünür:
   - `"id"`: bu değer **FB_PAGE_ID** olacak
   - `"access_token"`: bu değer **FB_PAGE_TOKEN** olacak. Uzun token'dan türetildiği için süresi dolmaz.
7. Kontrol için **developers.facebook.com/tools/debug/accesstoken** adresine git, FB_PAGE_TOKEN değerini yapıştır ve **Debug**'a bas.
   "Expires" satırında **Never** yazmalı.
8. GitHub'da F adımındaki gibi iki secret ekle: `FB_PAGE_ID` ve `FB_PAGE_TOKEN`.

> Uygulamayı yayına almana (Live) gerek yok. Sen uygulamanın yöneticisi olduğun için Development modunda da çalışır.

## İlk raporu hemen almak

**Actions** sekmesine gir. Soldan **weekly-optimize**'ı seç, **Run workflow**'a bas, ardından tekrar **Run workflow**'a bas.
Çalışma bitince sayfanın altındaki **weekly-report** dosyasında rapor yer alır.
"Open a PR" kutusu işaretliyse rapor ayrıca bir PR olarak da açılır.
