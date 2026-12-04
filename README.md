# pdfet

## Önsöz

Neden uzun kitaplar olunca direkt AI'a "bunu çevir" diyemiyoruz:
GPT-6.2 sol low effort ile, skill vb. yüklemeden "Atomic Habits" pdf'sini çevirmek, 5 saatlik limit sayfa başına %1'den biraz fazlasını tüketti. Kitabın yarısında limit doldu bile.
Ama tokenlerin çoğunluğunu yakan iş çeviri işi değildi. Formatlama, dosyaya tekrar yazma vesaire LLM şart olmayan işlerdi.
Bu repo'da LLM'e sadece çeviri işi yaptırıyoruz, sayfaları okuma, geri yazma gibi pdf işleri LLM'e gitmiyor. Scriptle yapılıyor.
Aynı codex aboneliğini endpoint'e koyabilmek için https://github.com/router-for-me/CLIProxyAPI/ reposunu kurdum. Yine 6.2 Sol low effort ile aynı kitap, sonuç: pdfet 5 saatlik limitin yaklaşık %32 sini kullandı. Sayfa başına 5 saatlik limitin %0.12'si civarı harcandı. __10 kata yakın token tasarrufu__

## Nedir
İngilizce pdf'leri Türkçeye çeviren cli uygulama. Sayfa analizi, figür OCR'ları vesiare kodla. Çeviri için varsayılan olarak deep-translator, isteğe bağlı olarak openAI api uyumlu LLM’e bağlanılabilir.

## Kullanım
Gereksinimler:

- Python >=3.11
- Linux/macOS
- Tesseract (paket adı apt için `tesseract-ocr`, brew, pacman, dnf için `tesseract`)


1. Repoyu uygun bir yere clone atıp cwdye alın

2. LLM çeviri için `pdfet.cfg` dosyasını okuyup editleyin, deep-translate kütüphanesi üzerinden google translate kullanmak için type:google'da bırakın. (Default)

Python komutları:


```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pdfet prepare kitap.pdf
```

```sh
.venv/bin/python -m pdfet translate kitap.pdf
```

#### 2A) Ollama

1. Ollama’yı kurun ve çalıştırın:

   ```sh
   ollama serve
   ```

2. Bir model indirin (başka bir model de olur):

   ```sh
   ollama pull llama3.1
   ```

3. `pdfet.cfg` dosyasını açın ve şu hale getirin:

   ```ini
   [pdfet]
   type = http
   url = http://localhost:11434/v1/chat/completions
   model = llama3.1
   source = en
   target = tr
   timeout = 120
   api_key_env =
   ```

4. Çalıştırın:

   ```sh
   .venv/bin/python -m pdfet translate kitap.pdf
   ```

5. Hata alırsanız:
   - `connection refused` → `ollama serve` çalışmıyor.
   - `model not found` → `ollama pull llama3.1` yapılmamış.
   - `HTTP 404` → `url` sonunda `/v1/chat/completions` var mı kontrol edin.

#### 2B) OpenAI (veya OpenRouter)



1. `pdfet.cfg` :

   ```ini
   [pdfet]
   type = http
   url = https://api.openai.com/v1/chat/completions
   model = bilmemne
   api_key_env = direkt yapıştır ya da env'den çek
   source = en
   target = tr
   timeout = 120
   ```

   OpenRouter için `url` ve `api_key_env` değerlerini değiştirin:

   ```ini
   url = https://openrouter.ai/api/v1/chat/completions
   model = openai/bilmemne
   api_key_env = direkt yapıştır ya da env'den çek
   ```

2. Çalıştır

   ```sh
   .venv/bin/python -m pdfet translate kitap.pdf
   ```

3. Hata alırsanız:
   - `401` → anahtar yok veya yanlış; `echo $OPENAI_API_KEY` ile kontrol edin.
   - `model not found` → hesabınızın erişebildiği bir model adı girin.

Model adı `gpt-6.2-sol(low)` gibi bir efor soneki taşıyorsa `(low)` ayrıştırılır ve istekte `reasoning_effort: "low"` gönderilir.

LLM’e metin HTTP isteği olarak gider. Sistem istemi `<b>`/`<i>` etiketlerinin korunmasını ister. Etiketler bozulursa öğe `--retries` kadar yeniden denenir.
## CLI Flaglar

### prepare

```sh
.venv/bin/python -m pdfet prepare <pdf> [--work DİZİN]
```

| Flag | Açıklama |
| --- | --- |
| `<pdf>` | Kaynak PDF. Zorunlu. |
| `--work DİZİN` | Çalışma dizini. Varsayılan: PDF'in yanında `<ad>.pdfet`. |

### translate

```sh
.venv/bin/python -m pdfet translate <pdf> [--work DİZİN] [--config DOSYA] [--output DOSYA] [--retries N]
```

| Flag | Açıklama |
| --- | --- |
| `<pdf>` | Kaynak PDF. Zorunlu. |
| `--work DİZİN` | Çalışma dizini. Varsayılan: `<ad>.pdfet`. |
| `--config DOSYA` | Ayar dosyası. Varsayılan: `pdfet.cfg` (yoksa Google + `en → tr`). |
| `--output DOSYA` | Çıktı PDF'i. Varsayılan: `<work>/turkce.pdf`. Kaynakla aynı olamaz. |
| `--retries N` | İlk istekten sonra öğe başına tekrar hakkı. Varsayılan: `2`. |

### Ortak

| Flag | Açıklama |
| --- | --- |
| `-h`, `--help` | Yardım. |

## Çıktı Yapısı

Program her kitap için isim.pdfet directorysi açar. esas çıktı turkce.pdf dosyası.

`translate` çıkış kodu **0**: başarı **2** ise kısmen başarı, loglar için report.json'a bak. **1**: runtime hata

