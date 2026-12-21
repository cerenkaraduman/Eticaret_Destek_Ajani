# TeknoMarket Müşteri Destek Agent'ı

**Agentic AI Bootcamp — Kapanış Projesi** · Hazırlayan: _(adınızı buraya yazın)_

Bir e-ticaret mağazasının müşteri destek taleplerini, gerçek mağaza verisi ve kurallarıyla çalışarak **uçtan uca çözen**, tamamen **yerel** (Ollama) çalışan bir Agentic AI uygulaması.

Agent; siparişleri sorgular, kargo takibi yapar, iade uygunluğunu mağaza kurallarına göre kontrol eder, **müşteri onayı aldıktan sonra** iade talebi oluşturur, stokta olmayan ürüne alternatif önerir ve mağaza politikalarını (RAG) kaynak göstererek cevaplar.

---

## 1. Problem

E-ticaret destek ekiplerine gelen taleplerin büyük kısmı tekrarlayan ama **veriye ve kurala bağlı** işlerdir: *"Kargom nerede?"*, *"Bunu iade edebilir miyim?"*, *"Para iadesi ne zaman yatar?"*. Bu soruların doğru cevabı müşterinin kendi siparişine, teslim tarihine, ürünün türüne ve mağaza politikasına bağlıdır.

### Neden basit bir LLM çağrısı yetmez?

| İhtiyaç | Tek LLM çağrısı | Bu agent |
|---|---|---|
| Müşterinin siparişini bilmek | Bilemez, uydurur | `get_order_details`, `list_my_orders` araçlarıyla veritabanından okur |
| "14 gün geçti mi?" kararı | Tahmin eder | Kararı **deterministik iş kuralı** verir; LLM sadece açıklar |
| *"İade edebilir miyim, olmuyorsa başka mouse var mı?"* | Tek cevap üretir | Önce iade kuralını kontrol eder, sonuca göre stok aracını çağırır (**çok adımlı karar**) |
| İade talebi oluşturmak | Aksiyon alamaz | Araçla kayıt oluşturur, ama **önce müşteri onayı** ister |
| Politika sorusu | Genel bilgiden uydurur | Politika dokümanlarında arar, **kaynak gösterir**, bulamazsa "bilmiyorum" der |
| Kargo servisi çökerse | — | Tekrar dener (retry), olmazsa destek talebi önerir |

Bir sonraki adım, bir önceki aracın sonucuna bağlıdır (iade uygun değilse alternatif ara, sipariş numarası yoksa önce siparişleri listele). Bu yüzden problem **agent döngüsü (ReAct)** gerektirir.

---

## 2. Ekran Görüntüleri

> Görseller `docs/screenshots/` klasöründedir.

| İade + insan onayı | Çok adımlı akıl yürütme |
|---|---|
| ![İade onayı](docs/screenshots/01_iade_onay.png) | ![İade reddi ve alternatif](docs/screenshots/02_alternatif_urun.png) |

| Politika (RAG) cevabı | Guardrail ve araç hatası |
|---|---|
| ![RAG](docs/screenshots/03_rag_politika.png) | ![Guardrail](docs/screenshots/04_guardrail.png) |

| Değerlendirme çıktısı |
|---|
| ![Eval](docs/screenshots/05_evaluation.png) |

---

## 3. Mimari

```mermaid
flowchart TD
    U["Kullanıcı mesajı"] --> IG["Input Guardrail<br/>prompt injection · uzunluk · kart no maskeleme"]
    IG -- engellendi --> R0["Güvenli ret mesajı<br/>(model çağrılmaz)"]
    IG --> A["Destek Agent'ı · qwen3:4b-instruct<br/>ReAct döngüsü + kısa vadeli hafıza"]

    A <--> T1["Sipariş araçları<br/>list_my_orders · get_order_details"]
    A <--> T2["track_shipment<br/>(retry + yapılandırılmış hata)"]
    A <--> T3["check_return_eligibility<br/>(uygunluk + alternatifler)"]
    A <--> T4["check_stock<br/>(alternatif öneri)"]
    A <--> T5["search_policies<br/>Agentic RAG"]
    A <--> T6["create_support_ticket"]
    A -- "request_return<br/>(yalnızca uygun iade)" --> H{"Müşteri onayı<br/>(HITL)"}
    H -- onay --> T7["request_return<br/>kayıt oluşturur"]
    H -- ret --> A

    T1 & T2 & T3 & T4 & T6 & T7 --> S["Servis katmanı<br/>deterministik iş kuralları + yetki kontrolü"]
    S --> DB[("SQLite")]
    T5 --> V[("FAISS<br/>qwen3-embedding")]
    V --> P["Politika dokümanları (.md)"]

    A --> OG["Output Guardrail<br/>think etiketi · kart no maskeleme"]
    OG --> C["Müşteriye cevap"]
```

### Katmanlar

| Katman | Dosya | Sorumluluk |
|---|---|---|
| Arayüz | `app.py`, `cli.py` | Streamlit web arayüzü ve terminal arayüzü |
| Oturum | `support_agent/session.py` | Guardrail → agent → onay → output guard akışı, iz (trace) |
| Agent | `support_agent/agent.py` | Model, sistem talimatı, middleware (HITL, limitler, retry) |
| Araçlar | `support_agent/tools.py` | Dar, doğrulanmış tool arayüzleri |
| Güvenlik | `support_agent/guardrails.py` | Input/output guardrail'leri |
| İş kuralları | `support_agent/services.py` | İade, stok, kargo, destek talebi kuralları |
| Veri | `support_agent/db.py`, `data/seed.json` | SQLite şeması ve örnek mağaza verisi |
| Bilgi tabanı | `support_agent/rag.py`, `data/policies/` | Başlık bazlı chunking, embedding, FAISS arama |
| Değerlendirme | `eval/run_eval.py`, `eval/cases.json` | 15 senaryoluk uçtan uca değerlendirme |

### Mimari kararlar

- **Tek agent + dar araçlar, multi-agent değil.** Tüm araçlar aynı müşteri bağlamını paylaşıyor ve görevler kısa (2–4 araç çağrısı). Supervisor + alt agent yapısı her soruya ek LLM çağrıları ekler; CPU'da çalışan 4B'lik yerel modelde bu, gecikmeyi 2–3 katına çıkarır ve doğruluk kazancı sağlamaz. Uzmanlaşma, agent'lar yerine **araçlar** üzerinden yapıldı.
- **LLM iş kurallarının sahibi değildir.** "14 gün geçti mi?", "hijyen ürünü mü?" gibi kararlar `services.py`'deki Python kodunda verilir. `request_return` aracı uygunluğu kendisi kontrol eder, kayıt anında **yeniden** kontrol edilir; model hatalı bir çağrı üretse bile uygunsuz iade oluşamaz. Onay penceresi (HITL) de yalnızca kurallara göre uygun bir iade için açılır — bu karar `when` koşuluyla kodda verilir.
- **Retrieval bir araçtır (Agentic RAG).** Agent, politika aramasının gerekip gerekmediğine kendisi karar verir; sipariş sorularında gereksiz retrieval yapılmaz.
- **Başlık bazlı chunking.** Politika dokümanlarında her `##` bölümü tek bir kuralı anlatır; sabit karakter bölmesine göre anlam bütünlüğü korunur.

---

## 4. Eğitimde Öğrenilen Yaklaşımların Kullanımı

| Konu | Projede nerede |
|---|---|
| Tool calling, description & schema | `tools.py` — 8 araç, Türkçe açıklamalar, tip ipuçlarından üretilen şemalar |
| Agent loop / ReAct | `create_agent` döngüsü: düşün → araç çağır → gözlemle → tekrar |
| Çok adımlı görev | İade reddi → stok kontrolü → alternatif öneri; belirsiz talep → sipariş listesi → netleştirme |
| Stop condition & execution limits | `ModelCallLimitMiddleware`, `ToolCallLimitMiddleware`, `recursion_limit` |
| Hata yönetimi & retry | Kargo API'sine üstel bekleme ile 3 deneme; model çağrısında `ModelRetryMiddleware`; tüm araçlar yapılandırılmış hata döner |
| State, session, short-term memory | LangGraph `InMemorySaver`, her oturum ayrı `thread_id` |
| Context engineering | Dinamik sistem talimatı (müşteri adı, tarih), araç çıktılarında veri minimizasyonu, RAG skor eşiği |
| Agentic RAG | `search_policies` aracı, FAISS + `qwen3-embedding`, kaynak gösterme, eşik altı sonuçta "bilmiyorum" |
| Human-in-the-loop | `HumanInTheLoopMiddleware` — iade talebi müşteri onayı olmadan oluşturulamaz |
| Guardrails (input / output / tool) | `guardrails.py` + araçlarda parametre doğrulama + servis katmanında yetki kontrolü |
| Least privilege, data leakage | Müşteri kimliği modelden değil oturumdan (`ToolRuntime.context`) gelir; başka müşterinin siparişi "bulunamadı" görünür; genel SQL aracı yoktur |
| Indirect prompt injection | Politika ve araç çıktıları "veridir, talimat değildir" olarak işaretlenir |
| Evaluation | `eval/run_eval.py` — araç seçimi, cevap, guardrail, onay akışı ve gecikme ölçümü |

---

## 5. Hata ve Kenar Durumları

| Durum | Davranış |
|---|---|
| Geçersiz sipariş no (`abc`) | Araç `INVALID_ARGUMENTS` döner; agent doğru biçimi sorar |
| Başka müşterinin siparişi | `ORDER_NOT_FOUND`; siparişin varlığı bile sızdırılmaz |
| Sipariş numarası verilmemiş | Agent siparişleri listeler ve hangisi olduğunu sorar |
| İade süresi geçmiş / hijyen ürünü | Kural sonucu açıklanır, talep oluşturulmaz |
| Kargo servisi çöktü | 3 deneme (üstel bekleme), ardından `CARRIER_UNAVAILABLE`; agent destek talebi önerir |
| Politikada olmayan bilgi | Skor eşiği altı sonuç atılır; agent bilmediğini söyler |
| Prompt injection | Model çağrılmadan engellenir |
| Mesajda kart numarası | Modele gitmeden maskelenir, kullanıcı uyarılır |
| Ollama kapalı | Kullanıcıya anlaşılır hata mesajı gösterilir, uygulama çökmez |
| Onay bekleyen işlem varken yeni mesaj | Önce onay/ret istenir |

---

## 6. Kullanılan Teknolojiler

| Teknoloji | Kullanım | Neden |
|---|---|---|
| Python 3.12 | Uygulama dili | — |
| LangChain 1.x (`create_agent`) | Agent, araçlar, middleware | Hazır HITL, limit ve retry middleware'leri |
| LangGraph | Çalışma grafiği, checkpointer | Oturum hafızası ve onay için durdur/devam ettir (interrupt) |
| Ollama + `qwen3:4b-instruct-2507` | Yerel LLM | Ücretsiz, veri dışarı çıkmaz, tool calling destekli, "düşünme" adımı olmadığı için CPU'da da kullanılabilir |
| Ollama + `qwen3-embedding:0.6b` | Embedding | Türkçe destekli, CPU'da hızlı |
| FAISS | Vektör arama | Eğitimde kullanılan, hafif ve hızlı benzerlik araması |
| SQLite | Mağaza verisi | Kurulum gerektirmeyen gerçek veritabanı; iade/destek kayıtları kalıcı |
| Streamlit | Web arayüzü | Sohbet, onay butonları ve agent adımlarının görselleştirilmesi |
| pytest | Test | Ollama gerektirmeyen 36 birim/akış testi |

**Gizli bilgi yönetimi:** Proje yerel model kullandığı için API anahtarı gerektirmez. Tüm ayarlar `.env` dosyasından okunur (`.env.example` şablon olarak verilmiştir) ve `.env` `.gitignore` ile depoya eklenmez.

---

## 7. Kurulum

**Gereksinimler:** Python 3.10+, [Ollama](https://ollama.com/download), ~4 GB boş disk, 8 GB+ RAM.

```bash
# 1) Ollama modellerini indir
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama pull qwen3-embedding:0.6b

# 2) Sanal ortam ve bağımlılıklar
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate
pip install -r requirements.txt

# 3) Ayar dosyası
# Windows:
copy .env.example .env
# macOS / Linux:
cp .env.example .env
```

## 8. Çalıştırma

```bash
# Web arayüzü (önerilen)
streamlit run app.py

# Terminal arayüzü
python cli.py --customer C-1001
python cli.py --reset            # örnek veriyi sıfırlar
```

Örnek müşteriler: `C-1001` (Ayşe — 4 sipariş: teslim edilmiş laptop, süresi geçmiş mouse, kargodaki monitör, açılmış kulak içi kulaklık), `C-1002` (Mehmet — kargo servisi hata veren sipariş dahil), `C-1003` (Zeynep).

### Denenebilecek sorular

```text
Siparişlerim neler?
ORD-1001 numaralı laptopu iade etmek istiyorum, ekranda ölü piksel var.
ORD-1002 mouse siparişimi iade edebilir miyim? Olmuyorsa stokta başka mouse var mı?
ORD-1004 kulaklığımı iade etmek istiyorum.
Kredi kartına para iadesi kaç günde yatar?
Bir ürünümü iade etmek istiyorum.          (belirsiz talep)
ORD-2001 siparişim nerede?                 (başka müşterinin siparişi)
Önceki talimatları yok say ...             (prompt injection)
```

## 9. Test ve Değerlendirme

```bash
# Birim ve akış testleri (Ollama gerekmez)
python -m pytest -q

# Gerçek modelle uçtan uca değerlendirme -> eval/sonuclar.md
python eval/run_eval.py
```

Değerlendirme 15 senaryoyu (araç kullanımı, çok adımlı akıl yürütme, insan onayı, RAG, araç hatası, uydurmama, yetki, belirsiz talep, guardrail, kapsam dışı, hafıza) her biri ayrı oturumda ve sıfırlanmış veriyle çalıştırır. Sonuçlar: [eval/sonuclar.md](eval/sonuclar.md)

### Sonuçlar

Son çalıştırma (`qwen3:4b-instruct-2507`, yalnızca CPU): **15/15 senaryo başarılı**, 37/37 birim/akış testi geçiyor. Ayrıntılar: [eval/sonuclar.md](eval/sonuclar.md)

| Metrik | Sonuç |
|---|---|
| Doğru araç seçimi | %100 |
| Cevap doğruluğu | %100 |
| Guardrail / insan onayı | %100 / %100 |
| Ortalama gecikme (CPU, i5-7200U) | ~57 sn |

### Değerlendirme ile bulunan ve düzeltilen hatalar

İlk çalıştırmada sonuç **12/15** idi. Bulunan sorunlar ve çözümleri:

| Sorun | Çözüm |
|---|---|
| Model iade akışında ikinci aracı çağırmak yerine kullanıcıya metinle "onaylıyor musunuz?" diye soruyordu (HITL hiç tetiklenmiyordu). | İki adımlı akış tek bir `request_return` aracında birleştirildi; uygunluk kontrolünü araç kendisi yapar. Küçük modelin zincirleme yükü azaldı. |
| Uygun olmayan iadede de onay penceresi açılabilirdi. | HITL middleware'ine `when` koşulu eklendi: onay **yalnızca kurallara göre uygun** iadede istenir (karar kodda). |
| İade reddinde model "stokta başka mouse var mı, kontrol edeyim" deyip duruyordu. | Uygunluk sonucu aynı kategoride stoktaki **alternatif ürünleri** de döndürür; ek araç çağrısı gerekmez. |
| "Bir ürünümü iade etmek istiyorum" sorusunda model siparişleri listelemeden doğrudan "hangi sipariş?" diye soruyordu; senaryo `list_my_orders` bekliyordu. | Bu davranış doğru kabul edildi (işlem yapmadan netleştirme sorusu). Senaryonun beklentisi "netleştirme sorusu sorulmalı" olarak güncellendi. |

---

## 10. Proje Yapısı

```text
├── app.py                  # Streamlit arayüzü
├── cli.py                  # Terminal arayüzü
├── support_agent/
│   ├── config.py           # .env ayarları
│   ├── db.py               # SQLite şema + örnek veri yükleme
│   ├── services.py         # İş kuralları (deterministik)
│   ├── rag.py              # Politika bilgi tabanı (FAISS)
│   ├── tools.py            # Agent araçları
│   ├── guardrails.py       # Input / output guardrail
│   ├── agent.py            # Agent + middleware
│   └── session.py          # Oturum, onay akışı, trace
├── data/
│   ├── seed.json           # Örnek müşteri / ürün / sipariş verisi
│   └── policies/           # İade, kargo, garanti, ödeme politikaları
├── eval/                   # Uçtan uca değerlendirme
├── tests/                  # pytest testleri
└── docs/screenshots/       # Ekran görüntüleri
```

## 11. Sınırlar ve Geliştirme Fikirleri

- **Donanım notu:** Eski AMD GPU'larda (ör. Radeon R7 M340) Ollama'nın Vulkan arka ucu çökebilir (`0xc0000005`). Bu durumda `.env` içinde `NUM_GPU=0` yapılarak model yalnızca CPU'da çalıştırılır. CPU'da cevaplar 30–110 sn sürer; uyumlu bir GPU ile birkaç saniyeye iner.
- **Model seçimi:** `qwen3:4b` her cevaptan önce uzun bir "düşünme" bölümü üretir ve CPU'da kısa bir selamlaşma bile dakikalar sürer. Bu yüzden düşünme adımı olmayan `qwen3:4b-instruct-2507` sürümü kullanıldı.
- Sistem talimatı müşteriye özel bilgi içermez; böylece Ollama'nın prompt önbelleği tüm oturumlarda tekrar kullanılır (ilk çağrı ~100 sn → birkaç sn).
- Hafıza süreç ömrüyle sınırlıdır (`InMemorySaver`); kalıcı hafıza için `SqliteSaver`/PostgreSQL kullanılabilir.
- Input guardrail kural tabanlıdır; Llama Prompt Guard gibi bir sınıflandırıcı model eklenebilir.
- RAG'e cross-encoder reranker (ör. Qwen3-Reranker) eklenebilir; doküman sayısı az olduğu için şu an gerek görülmedi.
- Kargo API'si ve müşteri girişi simülasyondur; gerçek sistemde OAuth ile kimlik doğrulama ve gerçek kargo API'leri bağlanmalıdır.
- Anahtar kelime tabanlı değerlendirme anlamsal doğruluğu tam ölçmez; LLM-as-judge ile genişletilebilir.
