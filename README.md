# pdfet

## Önsöz

Neden uzun kitaplar olunca direkt AI'a "bunu çevir" diyemiyoruz: GPT-6.2 sol low effort ile, skill vb. yüklemeden "Atomic Habits" pdf'sini çevirmek, 5 saatlik limit sayfa başına %1'den biraz fazlasını tüketti. Kitabın yarısında limit doldu bile. Ama tokenlerin çoğunluğunu yakan iş çeviri işi değildi. Formatlama, dosyaya tekrar yazma vesaire LLM şart olmayan işlerdi. Bu repo'da LLM'e sadece çeviri işi yaptırıyoruz, sayfaları okuma, geri yazma gibi pdf işleri LLM'e gitmiyor. Scriptle yapılıyor. 
Aynı codex aboneliği ile (API'ymişçesine kullanabilmek için CLIProxyAPI kullanarak) pdfet kullanınca sonuç: __pdfet limitin %32 sini kullandı. 10 kata yakın token tasarrufu.__

## Nedir
İngilizce pdf'leri Türkçeye çeviren cli uygulama. Sayfa analizi, figür OCR'ları vs. script ile. Çeviri batchler ile, paragraf paragraf yapılır ve en sonda türkçe text yeni pdf'de birleştirilir.

## Kullanım
Gereksinimler:

- Python >=3.11
- Linux/macOS
- Tesseract (github.com/tesseract-ocr/tesseract)


#### 1) Repoyu uygun bir yere clone atıp cwdye alın aha şöyle:

```sh
git clone github.com/destanV/pdfet
cd pdfet
```
#### 2) Venv açın:
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```
#### 3). pdfet.cfg-example dosyasını editleyin, sonra adını pdfet.cfg'ye çevirin

3-A) Ollama ile çeviri:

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

3-B) OpenAI / OpenRouter


 `pdfet.cfg` :

   ```ini
   [pdfet]
   type = http
   url = https://api.openai.com/v1/chat/completions
   model = model adı ve efor (opsiyonel) örn: gpt-6.2-sol(low)
   api_key_env = api keyini yapıştırın (sıkıntı kardeşim ya) ya da  env'den çek
   source = en
   target = tr
   timeout = 120
   ```

   OpenRouter için küçük fark:

   ```ini
   url = https://openrouter.ai/api/v1/chat/completions
   ```

#### 4) Çalıştır

   ```sh
   .venv/bin/python -m pdfet prepare kitap.pdf
   ```
   Sonra:
   
      ```sh
      .venv/bin/python -m pdfet translate kitap.pdf 
      ```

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
