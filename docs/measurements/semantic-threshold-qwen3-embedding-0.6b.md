# Semantic cache limit for qwen3-embedding:0.6b

Measured on 2026-12-17 on a Colab T4 (Ollama 0.40.23, gateway commit ef923b5) with:

```bash
uv run python -m tools.semantic_threshold --base-url http://127.0.0.1:11434/v1 --model qwen3-embedding:0.6b \
  --instruction $'Instruct: Given a question, retrieve questions that ask the same thing\nQuery:'
```

Result: `SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE=0.06` and no instruction. See
[ADR 0005](../adr/0005-match-single-questions-by-embedding-distance-in-postgres.md#measurement).

## qwen3-embedding:0.6b, no instruction

| max distance | same meaning found (of 30) | different meaning matched (of 30) |
|---|---|---|
| 0.02 | 0 | 0 |
| 0.04 | 0 | 0 |
| 0.06 | 1 | 0 |
| 0.08 | 1 | 1 |
| 0.10 | 4 | 2 |
| 0.12 | 6 | 4 |
| 0.14 | 8 | 8 |
| 0.16 | 9 | 11 |
| 0.18 | 11 | 16 |
| 0.20 | 13 | 16 |
| 0.22 | 19 | 22 |
| 0.24 | 19 | 23 |
| 0.26 | 20 | 24 |
| 0.28 | 22 | 26 |
| 0.30 | 23 | 27 |
| 0.32 | 23 | 27 |
| 0.34 | 25 | 27 |
| 0.36 | 26 | 28 |
| 0.38 | 26 | 29 |
| 0.40 | 27 | 30 |

- Closest pair with a different meaning: 0.0795  'Is the museum open on Monday?' / 'Is the museum open on Sunday?'
- Farthest pair with the same meaning: 0.4933  'Kargom ne zaman gelir?' / 'Siparişim ne zaman teslim edilecek?'
- Recommended SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE: 0.06 (finds 1 of 30 reworded questions, no wrong answers)

All pairs, nearest first (S = same meaning, D = different):

```text
S 0.0517  'Gece treni hangi perondan kalkıyor?' / 'Gece treni hangi perondan hareket ediyor?'
D 0.0795  'Is the museum open on Monday?' / 'Is the museum open on Sunday?'
D 0.0846  'What time does the night train leave?' / 'What time does the night train arrive?'
S 0.0876  'What time does the night train leave?' / 'When does the night train depart?'
S 0.0960  'Is there free Wi-Fi on the train?' / 'Does the train have free internet?'
S 0.0989  'Do you offer student discounts?' / 'Is there a discount for students?'
S 0.1031  "Ankara'dan İzmir'e tren var mı?" / 'Ankara İzmir arası tren seferi var mı?'
D 0.1046  'Bugün hava yağmurlu mu?' / 'Yarın hava yağmurlu mu?'
D 0.1081  'Mağazanız kaçta açılıyor?' / 'Mağazanız kaçta kapanıyor?'
S 0.1092  'What is the weather like in London tomorrow?' / "Tomorrow's weather forecast for London?"
D 0.1215  'Hafta içi kaçta açıksınız?' / 'Hafta sonu kaçta açıksınız?'
D 0.1234  'Is breakfast included in the price?' / 'Is dinner included in the price?'
D 0.1241  'Is there free Wi-Fi on the train?' / 'Is there free Wi-Fi at the station?'
S 0.1301  'How can I get a refund for my ticket?' / 'What is the process for a ticket refund?'
D 0.1344  'What is the weather like in London tomorrow?' / 'What is the weather like in Paris tomorrow?'
S 0.1351  "İstanbul'da yarın hava nasıl olacak?" / "Yarın İstanbul'da hava durumu nasıl?"
D 0.1474  'Aboneliğimi nasıl iptal ederim?' / 'Aboneliğimi nasıl yenilerim?'
D 0.1474  'How long is the flight to Berlin?' / 'How long is the train to Berlin?'
D 0.1563  'Evcil hayvanımı trene alabilir miyim?' / 'Evcil hayvanımı uçağa alabilir miyim?'
S 0.1589  'Is breakfast included in the price?' / 'Does the room rate include breakfast?'
S 0.1612  'What are your opening hours?' / 'When are you open?'
D 0.1617  'Bir bilet kaç lira?' / 'İki bilet kaç lira?'
D 0.1659  'Gece treni hangi perondan kalkıyor?' / 'Sabah treni hangi perondan kalkıyor?'
D 0.1694  "Ankara'dan İzmir'e tren var mı?" / "İzmir'den Ankara'ya uçak var mı?"
D 0.1788  'Biletimi nasıl iade edebilirim?' / 'Biletimi nasıl değiştirebilirim?'
D 0.1798  'Do you accept credit cards?' / 'Do you accept cash?'
S 0.1800  'Şifremi unuttum, ne yapmalıyım?' / 'Şifremi hatırlamıyorum, nasıl sıfırlarım?'
S 0.1889  'How do I cancel my subscription?' / 'I want to stop my subscription.'
S 0.1895  'Can I bring my dog on the train?' / 'Are pets allowed on trains?'
D 0.2030  'How do I cancel my subscription?' / 'How do I upgrade my subscription?'
D 0.2030  "İstanbul'da yarın hava nasıl olacak?" / "Ankara'da yarın hava nasıl olacak?"
S 0.2034  'Where is my package?' / 'Can you tell me where my order is?'
S 0.2052  'Faturamı nereden indirebilirim?' / 'Faturamı nasıl görüntüleyebilirim?'
S 0.2061  'How much luggage can I take?' / 'What is the baggage allowance?'
S 0.2067  'Can I change the date of my booking?' / 'Is it possible to move my reservation to another day?'
D 0.2097  'How many days does delivery take within Turkey?' / 'How many days does delivery take to Germany?'
S 0.2129  'Aboneliğimi nasıl iptal ederim?' / 'Üyeliğimi iptal etmek istiyorum, nasıl yapabilirim?'
S 0.2140  'How do I reset my password?' / 'I forgot my password, how can I change it?'
D 0.2163  'Can I change the date of my booking?' / 'Can I cancel my booking?'
D 0.2185  'What is the price of a single ticket?' / 'What is the price of a return ticket?'
D 0.2195  'Is the pool open for children?' / 'Is the pool open at night?'
D 0.2268  'Kredi kartıyla ödeme yapabilir miyim?' / 'Kredi kartıyla ödeme yaptım, iade alabilir miyim?'
D 0.2429  'Can I bring my dog on the train?' / 'Can I bring my bicycle on the train?'
S 0.2492  'How do I contact customer support?' / 'What is the best way to reach your support team?'
S 0.2612  'Kredi kartıyla ödeme yapabilir miyim?' / 'Kartla ödeme kabul ediyor musunuz?'
D 0.2743  'Öğrenci indirimi var mı?' / 'Emekli indirimi var mı?'
S 0.2760  'Bagaj sınırı kaç kilo?' / 'En fazla kaç kilo bagaj taşıyabilirim?'
D 0.2777  'Hesabımı nasıl silerim?' / 'Hesabımı nasıl açarım?'
S 0.2814  'Öğrenci indirimi var mı?' / 'Öğrencilere indirim yapıyor musunuz?'
D 0.2877  'Bagaj sınırı kaç kilo?' / 'Bagaj ücreti ne kadar?'
S 0.3248  'Do you accept credit cards?' / 'Can I pay with a credit card?'
S 0.3331  'Hesabımı nasıl silerim?' / 'Hesabımı tamamen kapatmak istiyorum.'
D 0.3477  'How do I reset my password?' / 'How do I change my username?'
S 0.3554  'Biletimi nasıl iade edebilirim?' / 'Bilet iadesi nasıl yapılıyor?'
D 0.3659  'Kargom ne zaman gelir?' / 'Kargomu nasıl geri gönderirim?'
D 0.3827  'Where is my package?' / 'Where is the nearest post office?'
S 0.3908  'Evcil hayvanımı trene alabilir miyim?' / 'Trende köpek taşımak serbest mi?'
S 0.4713  'Müşteri hizmetlerine nasıl ulaşabilirim?' / 'Destek ekibiyle nasıl iletişime geçerim?'
S 0.4904  'Mağazanız kaçta açılıyor?' / 'Dükkan sabah saat kaçta açık?'
S 0.4933  'Kargom ne zaman gelir?' / 'Siparişim ne zaman teslim edilecek?'
```

## qwen3-embedding:0.6b, instruction 'Instruct: Given a question, retrieve questions that ask the same thing\nQuery:'

| max distance | same meaning found (of 30) | different meaning matched (of 30) |
|---|---|---|
| 0.02 | 0 | 0 |
| 0.04 | 0 | 0 |
| 0.06 | 1 | 0 |
| 0.08 | 4 | 1 |
| 0.10 | 6 | 4 |
| 0.12 | 7 | 6 |
| 0.14 | 11 | 8 |
| 0.16 | 13 | 11 |
| 0.18 | 16 | 15 |
| 0.20 | 18 | 17 |
| 0.22 | 23 | 20 |
| 0.24 | 23 | 22 |
| 0.26 | 23 | 23 |
| 0.28 | 25 | 27 |
| 0.30 | 25 | 28 |
| 0.32 | 25 | 29 |
| 0.34 | 25 | 29 |
| 0.36 | 26 | 29 |
| 0.38 | 26 | 29 |
| 0.40 | 28 | 29 |

- Closest pair with a different meaning: 0.0640  'What time does the night train leave?' / 'What time does the night train arrive?'
- Farthest pair with the same meaning: 0.4650  'Kargom ne zaman gelir?' / 'Siparişim ne zaman teslim edilecek?'
- Recommended SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE: 0.06 (finds 1 of 30 reworded questions, no wrong answers)

All pairs, nearest first (S = same meaning, D = different):

```text
S 0.0494  'Gece treni hangi perondan kalkıyor?' / 'Gece treni hangi perondan hareket ediyor?'
S 0.0609  "Ankara'dan İzmir'e tren var mı?" / 'Ankara İzmir arası tren seferi var mı?'
D 0.0640  'What time does the night train leave?' / 'What time does the night train arrive?'
S 0.0644  'What time does the night train leave?' / 'When does the night train depart?'
S 0.0731  'What is the weather like in London tomorrow?' / "Tomorrow's weather forecast for London?"
D 0.0815  'Is breakfast included in the price?' / 'Is dinner included in the price?'
D 0.0822  'Hafta içi kaçta açıksınız?' / 'Hafta sonu kaçta açıksınız?'
S 0.0890  "İstanbul'da yarın hava nasıl olacak?" / "Yarın İstanbul'da hava durumu nasıl?"
D 0.0930  'Bugün hava yağmurlu mu?' / 'Yarın hava yağmurlu mu?'
S 0.0936  'Do you offer student discounts?' / 'Is there a discount for students?'
D 0.1014  'Do you accept credit cards?' / 'Do you accept cash?'
S 0.1030  'How do I cancel my subscription?' / 'I want to stop my subscription.'
D 0.1116  'Is the museum open on Monday?' / 'Is the museum open on Sunday?'
S 0.1209  'How can I get a refund for my ticket?' / 'What is the process for a ticket refund?'
D 0.1211  'Bir bilet kaç lira?' / 'İki bilet kaç lira?'
D 0.1313  'Mağazanız kaçta açılıyor?' / 'Mağazanız kaçta kapanıyor?'
S 0.1328  'How much luggage can I take?' / 'What is the baggage allowance?'
S 0.1388  'Faturamı nereden indirebilirim?' / 'Faturamı nasıl görüntüleyebilirim?'
S 0.1390  'Is there free Wi-Fi on the train?' / 'Does the train have free internet?'
D 0.1424  'Is there free Wi-Fi on the train?' / 'Is there free Wi-Fi at the station?'
D 0.1458  'Bagaj sınırı kaç kilo?' / 'Bagaj ücreti ne kadar?'
S 0.1563  'Hesabımı nasıl silerim?' / 'Hesabımı tamamen kapatmak istiyorum.'
S 0.1569  'Is breakfast included in the price?' / 'Does the room rate include breakfast?'
D 0.1586  'Aboneliğimi nasıl iptal ederim?' / 'Aboneliğimi nasıl yenilerim?'
S 0.1609  'How do I reset my password?' / 'I forgot my password, how can I change it?'
D 0.1681  'Biletimi nasıl iade edebilirim?' / 'Biletimi nasıl değiştirebilirim?'
S 0.1704  'Şifremi unuttum, ne yapmalıyım?' / 'Şifremi hatırlamıyorum, nasıl sıfırlarım?'
D 0.1745  'Evcil hayvanımı trene alabilir miyim?' / 'Evcil hayvanımı uçağa alabilir miyim?'
D 0.1761  "Ankara'dan İzmir'e tren var mı?" / "İzmir'den Ankara'ya uçak var mı?"
S 0.1776  'What are your opening hours?' / 'When are you open?'
D 0.1786  'Can I change the date of my booking?' / 'Can I cancel my booking?'
D 0.1802  'Is the pool open for children?' / 'Is the pool open at night?'
S 0.1832  'Kredi kartıyla ödeme yapabilir miyim?' / 'Kartla ödeme kabul ediyor musunuz?'
D 0.1841  'How long is the flight to Berlin?' / 'How long is the train to Berlin?'
S 0.1879  'Can I bring my dog on the train?' / 'Are pets allowed on trains?'
S 0.2025  'Bagaj sınırı kaç kilo?' / 'En fazla kaç kilo bagaj taşıyabilirim?'
D 0.2027  'How do I cancel my subscription?' / 'How do I upgrade my subscription?'
D 0.2031  'What is the weather like in London tomorrow?' / 'What is the weather like in Paris tomorrow?'
S 0.2069  'Aboneliğimi nasıl iptal ederim?' / 'Üyeliğimi iptal etmek istiyorum, nasıl yapabilirim?'
D 0.2140  'Gece treni hangi perondan kalkıyor?' / 'Sabah treni hangi perondan kalkıyor?'
S 0.2147  'How do I contact customer support?' / 'What is the best way to reach your support team?'
S 0.2148  'Can I change the date of my booking?' / 'Is it possible to move my reservation to another day?'
S 0.2157  'Do you accept credit cards?' / 'Can I pay with a credit card?'
D 0.2201  'Kredi kartıyla ödeme yapabilir miyim?' / 'Kredi kartıyla ödeme yaptım, iade alabilir miyim?'
D 0.2215  'Öğrenci indirimi var mı?' / 'Emekli indirimi var mı?'
D 0.2489  'How many days does delivery take within Turkey?' / 'How many days does delivery take to Germany?'
D 0.2622  'Kargom ne zaman gelir?' / 'Kargomu nasıl geri gönderirim?'
S 0.2679  'Öğrenci indirimi var mı?' / 'Öğrencilere indirim yapıyor musunuz?'
S 0.2680  'Where is my package?' / 'Can you tell me where my order is?'
D 0.2733  'Can I bring my dog on the train?' / 'Can I bring my bicycle on the train?'
D 0.2757  "İstanbul'da yarın hava nasıl olacak?" / "Ankara'da yarın hava nasıl olacak?"
D 0.2764  'What is the price of a single ticket?' / 'What is the price of a return ticket?'
D 0.2832  'Hesabımı nasıl silerim?' / 'Hesabımı nasıl açarım?'
D 0.3151  'How do I reset my password?' / 'How do I change my username?'
S 0.3476  'Evcil hayvanımı trene alabilir miyim?' / 'Trende köpek taşımak serbest mi?'
S 0.3821  'Mağazanız kaçta açılıyor?' / 'Dükkan sabah saat kaçta açık?'
S 0.3834  'Biletimi nasıl iade edebilirim?' / 'Bilet iadesi nasıl yapılıyor?'
S 0.4043  'Müşteri hizmetlerine nasıl ulaşabilirim?' / 'Destek ekibiyle nasıl iletişime geçerim?'
D 0.4236  'Where is my package?' / 'Where is the nearest post office?'
S 0.4650  'Kargom ne zaman gelir?' / 'Siparişim ne zaman teslim edilecek?'
```
