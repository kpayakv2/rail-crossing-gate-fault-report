# อ่านรูปรายงานประจำวันภาษาไทย: เลือกวิธีอ่าน และดึงรูปจาก LINE

ผลค้นคว้าสำหรับ issue #14 (ส่วนหนึ่งของ #13) ค้นเมื่อ 30 พ.ย. 2569 จากเอกสารทางการ หน้าราคา ข้อตกลงการใช้บริการ model card และบทความวิจัยต้นทาง ไม่ได้สมัครบริการใด ไม่ได้ส่งรูปไปที่ไหน และไม่ได้ทดลองรันจริง

เครื่องหมาย: **[ยืนยันแล้ว]** = มีประโยคหรือตัวเลขในแหล่งต้นทางรองรับตรงๆ · **[อนุมาน]** = สรุปจากหลายประโยค เอกสารไม่ได้เขียนตรงๆ · **[คำนวณ]** = ตัวเลขที่คำนวณจากราคาทางการ พร้อมสมมติฐานที่เขียนกำกับ · **[ยังไม่ยืนยัน]** = หาแหล่งต้นทางไม่เจอ หรือต้องทดลองจริง

## สรุปสั้น

- **ดึงรูปจาก LINE:** `GET https://api-data.line.me/v2/bot/message/{messageId}/content` ใส่ `Authorization: Bearer {channel access token}` ได้ไฟล์ดิบ ชนิดไฟล์ดูจาก header `Content-Type` LINE **ไม่รับประกันว่าเก็บไว้นานเท่าไร** จึงต้องดึงทันทีที่ webhook มาถึง รูปที่ส่งพร้อมกันหลายรูปมาเป็น webhook แยกกันทีละรูป ลำดับไม่แน่นอน ต้องรวมกลุ่มด้วย `imageSet.id` และเรียงด้วย `imageSet.index` ดึงได้เฉพาะรูปที่ `contentProvider.type` เป็น `line`
- **ความแม่นภาษาไทย:** benchmark ภาษาไทยที่เผยแพร่มีสองชุด ทั้งสองชุดทำโดย SCB 10X: ThaiOCRBench ให้ Gemini 2.5 Pro ได้คะแนนรวมสูงสุด (0.777) เหนือ GPT-4o (0.645) และ Claude Sonnet 4 (0.579) ส่วนบทความ Typhoon OCR ให้ Typhoon OCR 1.5 (2B) ชนะ Gemini 2.5 Pro และ GPT-5 ในหมวดแบบฟอร์มราชการ **ยังไม่มี benchmark ภาษาไทยของรุ่นปัจจุบัน** (Claude 5.5, Gemini 3.x) และไม่พบตัวเลขภาษาไทยของ Google Cloud Vision
- **JSON:** Claude (constrained decoding รับประกันว่าตรง schema) และ Gemini (ได้ JSON ที่ถูกไวยากรณ์ แต่ต้องตรวจค่าเอง) คืน JSON ตาม schema ได้ ส่วน Cloud Vision, Tesseract, EasyOCR, PaddleOCR ให้แค่ข้อความกับตำแหน่ง ส่วน Typhoon OCR ให้ Markdown และใช้ตาราง HTML ทุกตัวในกลุ่มหลังต้องมีตัวแยกช่องข้อมูลต่อ (`tools/parse_line_report.py` มีอยู่แล้วสำหรับข้อความ)
- **ค่าใช้จ่าย** ที่ 3 รูปต่อวัน (ประมาณ 90 รูปต่อเดือน): Cloud Vision ฟรี (1,000 หน่วยแรกต่อเดือนฟรี) · Gemini Flash ประมาณ 0.4–1.4 เซนต์ต่อรูป · Claude Haiku 5.5 ประมาณ 0.1 เซนต์ และ Sonnet 5.5 ประมาณ 2 เซนต์ต่อรูป · บนเครื่องกานไม่มีค่าใช้จ่าย **[คำนวณ]** ทุกตัวรวมแล้วไม่ถึง 2 ดอลลาร์ต่อเดือน ค่าใช้จ่ายจึงไม่ใช่ตัวตัดสิน
- **รูปออกนอก รฟท.:** ถ้าเรียกผ่าน API รูปจะออกไปทุกเจ้า ต่างกันที่เงื่อนไข Cloud Vision ประมวลผลในหน่วยความจำ ไม่เขียนลงดิสก์ และไม่นำไปฝึกโมเดล · Claude API ลบภายใน 30 วัน และไม่นำไปฝึกโมเดล · Gemini **แบบจ่ายเงิน** ไม่นำไปปรับปรุงผลิตภัณฑ์ แต่ **แบบฟรีนำไปใช้ และอาจมีคนอ่าน** · API ของ Typhoon (opentyphoon.ai) ได้สิทธิ์ใช้ input ฝึกโมเดลตลอดไป และห้ามส่งข้อมูลส่วนบุคคล · Tesseract, EasyOCR, PaddleOCR และ Typhoon ที่รันเองไม่ส่งรูปออกไปเลย
- **Google Colab ใช้ทำบริการที่ต้องรันตลอดไม่ได้:** session อยู่ได้ไม่เกิน 12 ชม. ไม่รับประกันทรัพยากร และแบบฟรีห้ามใช้ทำ web service หรือต่อ remote proxy ใช้ได้แค่ทดลองเทียบโมเดล
- **คำแนะนำสำหรับเดโม:** ใช้ **Gemini Flash แบบจ่ายเงิน (paid tier)** อ่านรูปแล้วคืน JSON ตาม schema พร้อมช่องถอดข้อความทั้งรูป (`transcript`) แล้วส่ง กม. ที่อ่านได้ไปจับคู่กับทะเบียนด้วย `match_km` เดิม ให้คนยืนยันโดยดูรูปต้นฉบับข้างกัน **ทางสำรอง:** Typhoon OCR 1.5 (3B) ผ่าน Ollama บนเครื่องกาน (รูปไม่ออกนอกเครื่อง) แล้วแยกช่องด้วยตัวแยกข้อความ (รายละเอียดในข้อ 4)

---

## 1. เปรียบเทียบวิธีอ่านรูป

### 1.1 ตารางสรุป

| วิธี | ภาษาไทย / ตาราง (หลักฐานที่เผยแพร่) | ได้ JSON ตาม schema | ค่าใช้จ่ายต่อรูป [คำนวณ] | รูปออกนอก รฟท. / เงื่อนไขข้อมูล | รันบนเครื่อง Windows ที่ไม่มี GPU |
| --- | --- | --- | --- | --- | --- |
| Google Cloud Vision `DOCUMENT_TEXT_DETECTION` | ภาษาไทยอยู่ในกลุ่ม "Supported" แต่ลายมือภาษาไทยไม่รองรับ ไม่พบ benchmark ภาษาไทย ให้ข้อความเป็นลำดับชั้น block/paragraph/word พร้อมกรอบตำแหน่ง แต่ไม่ได้โครงตาราง | ไม่ได้ ต้องแยกช่องเอง | 1,000 หน่วยแรกต่อเดือนฟรี หลังจากนั้น 0.0015 ดอลลาร์ | ออก · ประมวลผลในหน่วยความจำ ไม่เขียนลงดิสก์ · ไม่นำไปฝึก | ไม่ต้องใช้ เรียกผ่าน API |
| Claude vision (Messages API) | ThaiOCRBench: Claude Sonnet 4 ได้คะแนนรวม 0.579, table parsing 0.650 (รุ่นเก่า ยังไม่มีตัวเลขของรุ่น 5.5) | ได้ รับประกันว่าตรง schema | Haiku 5.5 ประมาณ 0.0011 ดอลลาร์ · Sonnet 5.5 ประมาณ 0.021 ดอลลาร์ | ออก · ลบภายใน 30 วัน (ยกเว้นกรณีละเมิดนโยบาย) · ไม่นำไปฝึก | ไม่ต้องใช้ เรียกผ่าน API |
| Gemini (Gemini API) | ThaiOCRBench: Gemini 2.5 Pro ได้คะแนนรวมสูงสุด 0.777 และ table parsing 0.686 (รุ่นเก่า ยังไม่มีตัวเลขของรุ่น 3.x) | ได้ JSON ที่ถูกไวยากรณ์ แต่ต้องตรวจค่าเอง | Flash-Lite 3.5 ประมาณ 0.0044 ดอลลาร์ · Flash 3.6 ประมาณ 0.007 ดอลลาร์ (ขึ้นเป็นประมาณ 0.014 ดอลลาร์ ตั้งแต่ 1 ม.ค. 2570) | ออก · **แบบฟรี: นำไปใช้ปรับปรุงผลิตภัณฑ์ และอาจมีคนอ่าน** · แบบจ่ายเงิน: ไม่นำไปใช้ เก็บ log ช่วงหนึ่ง (ไม่ระบุนานเท่าไร) เพื่อตรวจการละเมิด | ไม่ต้องใช้ เรียกผ่าน API |
| Tesseract 5 + `tha.traineddata` | ThaiOCRBench: full-page OCR 0.614, ลายมือ 0.071, text recognition 0.271 ผู้วิจัยใช้เป็นค่าขั้นต่ำ | ไม่ได้ | 0 | ไม่ออก | ได้ มีตัวติดตั้งสำหรับ Windows |
| EasyOCR (`th`) | ThaiOCRBench: full-page OCR 0.61, ลายมือ 0.124 | ไม่ได้ (ได้กรอบ ข้อความ และค่าความมั่นใจ) | 0 | ไม่ออก | ได้ (`gpu=False`) ความเร็วไม่ระบุ |
| PaddleOCR `th_PP-OCRv5_mobile_rec` | accuracy 82.68% บนชุดทดสอบภาษาไทยของผู้พัฒนาเอง (4,261 รูป) มีโมดูลอ่านตาราง (PP-StructureV3) แต่ไม่พบตัวเลขตารางภาษาไทย | ไม่ได้ | 0 | ไม่ออก | [ยังไม่ยืนยัน] เอกสารที่อ่านมีแต่ตัวอย่าง GPU |
| Typhoon OCR 1.5 (SCB 10X) รันเอง | บทความ Typhoon OCR: แบบฟอร์มราชการ Levenshtein 0.035 เทียบกับ Gemini 2.5 Pro ที่ 0.096 (ต่ำกว่าดีกว่า) และ BLEU เฉลี่ย 0.644 เทียบกับ 0.605 | ไม่ได้ ได้ Markdown พร้อมตาราง HTML และใช้ prompt ได้แบบเดียว | 0 | ไม่ออก (ถ้ารันเอง) | [ยังไม่ยืนยัน] Ollama มีรุ่น 3B Q4 ขนาด 3.2 GB แต่ไม่ระบุว่ารันด้วย CPU อย่างเดียวได้เร็วแค่ไหน |
| Typhoon OCR ผ่าน API ของ opentyphoon.ai | เหมือนข้างบน | ไม่ได้ | ไม่พบหน้าราคาทางการ | ออก · **ให้สิทธิ์ใช้ input ฝึกโมเดลตลอดไป** · ห้ามส่งข้อมูลส่วนบุคคล | ไม่ต้องใช้ |

ที่มาของแต่ละช่องอยู่ในข้อ 1.2–1.7

**สมมติฐานที่ใช้คำนวณค่าใช้จ่าย [คำนวณ]:** รูปแคปหน้าจอมือถือขนาด 1080×1920 px · prompt พร้อม schema ประมาณ 500 tokens · คำตอบ JSON ภาษาไทยประมาณ 1,500 tokens (**[ยังไม่ยืนยัน]** จำนวน token ของข้อความไทยยังไม่ได้วัด) · ราคาเป็นดอลลาร์สหรัฐ ไม่รวมภาษี

### 1.2 Google Cloud Vision (OCR)

- **[ยืนยันแล้ว]** ภาษาไทย (`th`) อยู่ในตาราง "Supported languages" ซึ่งนิยามว่าเป็นภาษาที่ Google "prioritizes and regularly evaluates for performance" และ `DOCUMENT_TEXT_DETECTION` ตรวจภาษาได้ครบทุกภาษาที่รองรับ (ส่วน `TEXT_DETECTION` ตรวจได้แค่บางภาษา) ใส่ `languageHints` ช่วยได้ — https://docs.cloud.google.com/vision/docs/languages (ปรับปรุงล่าสุด 17 พ.ย. 2569 ตามเวลา UTC)
- **[ยืนยันแล้ว]** ตารางอักษรที่อ่านลายมือได้ไม่มีอักษรไทย มีแค่ Latin, Japanese, Korean (Supported) และอีกหลายอักษรที่เป็น Experimental — แหล่งเดียวกัน → **[อนุมาน]** ถ้าเป็นรูปถ่ายแบบฟอร์มที่เขียนด้วยลายมือ Cloud Vision จะอ่านได้ไม่ดี
- **[ยืนยันแล้ว]** ผลที่ได้คือ `fullTextAnnotation` เป็นลำดับชั้น Pages→Blocks→Paragraphs→Words→Symbols พร้อม bounding box — https://docs.cloud.google.com/vision/docs/fulltext-annotations → **[อนุมาน]** ไม่ได้ตารางหรือช่องข้อมูลมาโดยตรง ถ้าเป็นตารางต้องเอาตำแหน่งมาจัดแถวเอง ถ้าเป็นแคปข้อความแบบรายงานประจำวันเดิม ส่งเข้า `tools/parse_line_report.py` ได้เลย
- **[ยืนยันแล้ว]** ราคา Document Text Detection: 1,000 หน่วยแรกต่อเดือนฟรี หน่วยที่ 1,001 ถึง 5,000,000 คิด 1.50 ดอลลาร์ต่อ 1,000 หน่วย หนึ่งรูปต่อหนึ่ง feature นับหนึ่งหน่วย — https://cloud.google.com/vision/pricing
- **[ยืนยันแล้ว]** คำขอแบบตอบทันที "the image data is processed in memory and not persisted to disk" (แบบ async เก็บชั่วคราว มี TTL ไม่กี่ชั่วโมง) Google เก็บ metadata เช่นเวลาและขนาดคำขอ และ "Google does not use the content you send to train and improve our Cloud Vision features" — https://docs.cloud.google.com/vision/docs/data-usage (ปรับปรุงล่าสุด 17 พ.ย. 2569 ตามเวลา UTC)
- **[ยังไม่ยืนยัน]** ไม่พบ benchmark ภาษาไทยของ Cloud Vision ทั้งในเอกสาร Google และใน ThaiOCRBench

### 1.3 Claude vision (Anthropic API)

- **[ยืนยันแล้ว]** รับ JPEG, PNG, GIF, WebP ได้ไม่เกิน 10 MB ต่อรูป (base64) บน Claude API และไม่เกิน 8000×8000 px รุ่น Claude 4.7 ขึ้นไปใช้ความละเอียดสูง (ขอบยาวไม่เกิน 2,576 px และไม่เกิน 4,784 visual tokens) ค่า token = ⌈กว้าง/28⌉ × ⌈สูง/28⌉ ตัวอย่างในเอกสาร: รูป 1920×1080 ใช้ 2,691 tokens — https://platform.claude.com/docs/en/build-with-claude/vision
- **[ยืนยันแล้ว]** ข้อจำกัดที่เอกสารเขียนไว้: "Claude might hallucinate or make mistakes when interpreting low-quality, rotated, or very small images" และเตือนว่าบีบอัด JPEG แรงๆ ทำให้อ่านตัวหนังสือยาก — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** Structured outputs (`output_config.format` แบบ `json_schema`) รับประกันว่าคำตอบตรง schema ด้วย constrained decoding เอกสารยกตัวอย่างการใช้ "to extract data from images" — https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- **[ยืนยันแล้ว]** ราคาต่อล้าน token (input / output): Haiku 5.5 0.10 / 0.50 ดอลลาร์ (prompt ไม่เกิน 100,000 tokens) · Sonnet 5.5 2 / 10 ดอลลาร์ · Opus 5.5 4 / 20 ดอลลาร์ — https://platform.claude.com/docs/en/about-claude/pricing และ https://platform.claude.com/docs/en/about-claude/models/overview
- **[คำนวณ]** รูป 1080×1920 = 39×69 = 2,691 tokens บวก prompt 500 = ประมาณ 3,200 tokens input และ 1,500 tokens output → Haiku 5.5 ประมาณ 0.0011 ดอลลาร์ต่อรูป · Sonnet 5.5 ประมาณ 0.021 ดอลลาร์ต่อรูป (90 รูปต่อเดือน ประมาณ 1.9 ดอลลาร์)
- **[ยืนยันแล้ว]** ข้อมูล: ลูกค้า API "we automatically delete inputs and outputs on our backend within 30 days" ยกเว้นข้อมูลที่ระบบอัตโนมัติจับว่าละเมิด Usage Policy ซึ่งเก็บ input/output ได้ถึง 2 ปี — https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data (ปรับปรุงล่าสุด 1 ก.ค. 2569) · หน้า vision เขียนว่า "Anthropic does not use uploaded images to train models" — https://platform.claude.com/docs/en/build-with-claude/vision · การเก็บข้อมูลแบบ zero data retention ต้องทำข้อตกลงแยก — https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention
- **[ยืนยันแล้ว]** ผู้ใช้ใหม่ได้เครดิตฟรีไว้ทดสอบ API — https://platform.claude.com/docs/en/about-claude/pricing
- **[ยืนยันแล้ว]** ThaiOCRBench (ทดสอบ Claude Sonnet 4 ซึ่งเป็นรุ่นเก่า): คะแนนรวม 0.579 · table parsing 0.650 · fine-grained text recognition 0.214 · ลายมือ 0.301 · key information extraction 0.452 — https://arxiv.org/html/2511.04479v2

### 1.4 Gemini (Gemini API ของ Google AI Studio)

- **[ยืนยันแล้ว]** รับ PNG, JPEG, WEBP, HEIC, HEIF ขนาดคำขอรวมไม่เกิน 20 MB ถ้าส่งรูปแบบ inline รูปที่กว้างและสูงไม่เกิน 384 px ใช้ 258 tokens รูปที่ใหญ่กว่าตัดเป็นช่อง 768×768 ช่องละ 258 tokens และเอกสารเขียนว่า "Higher resolutions improve the model's ability to read fine text" — https://aistudio.google.com/docs/image-understanding (เดิมอยู่ที่ ai.google.dev/gemini-api/docs/image-understanding)
- **[ยืนยันแล้ว]** Structured output: ตั้ง `mime_type` เป็น `application/json` และใส่ schema รองรับ JSON Schema บางส่วน และเตือนว่า "While output is syntactically correct JSON, always validate values in your application" — https://aistudio.google.com/docs/structured-output
- **[ยืนยันแล้ว]** ราคาแบบจ่ายเงินต่อล้าน token (input ข้อความ/รูป / output): Gemini 3.6 Flash 0.75 / 3.75 ดอลลาร์ ถึง 31 ธ.ค. 2569 และ 1.50 / 7.50 ดอลลาร์ ตั้งแต่ 1 ม.ค. 2570 · Gemini 3.5 Flash-Lite 0.30 / 2.50 ดอลลาร์ · Gemini 3.1 Flash-Lite 0.25 / 1.50 ดอลลาร์ ทุกรุ่นมีแบบฟรี และหน้าราคาเขียนว่า "Used to improve our products" เป็น **Yes** สำหรับแบบฟรี และ **No** สำหรับแบบจ่ายเงิน — https://aistudio.google.com/docs/pricing (เดิมอยู่ที่ ai.google.dev/gemini-api/docs/pricing) **[ยังไม่ยืนยัน]** หน้านี้ยาวเกินที่อ่านได้ทั้งหมด และไม่มีวันที่ปรับปรุง
- **[คำนวณ]** รูป 1080×1920: crop unit = floor(1080/1.5) = 720 → ประมาณ 2×3 = 6 ช่อง = 1,548 tokens (**[ยังไม่ยืนยัน]** เอกสารไม่ได้บอกวิธีปัดเศษ และ `media_resolution` ของรุ่นใหม่อาจเปลี่ยนจำนวนนี้) บวก prompt 500 = ประมาณ 2,050 tokens input และ 1,500 tokens output → 3.5 Flash-Lite ประมาณ 0.0044 ดอลลาร์ต่อรูป · 3.6 Flash ประมาณ 0.007 ดอลลาร์ต่อรูป (ตั้งแต่ 1 ม.ค. 2570 ประมาณ 0.014 ดอลลาร์) **[ยังไม่ยืนยัน]** ถ้ารุ่นนั้นคิด thinking tokens เป็น output ค่าใช้จ่ายจะสูงขึ้น
- **[ยืนยันแล้ว]** ข้อตกลง Gemini API: **Unpaid Services** — "Google uses the content you submit to the Services and any generated responses to provide, improve, and develop" และ "human reviewers may read, annotate, and process your API input and output" · **Paid Services** (โปรเจกต์ Cloud ที่เปิด billing) — "Google doesn't use your prompts or responses to improve our products" แต่ "logs prompts and responses for a limited period of time, solely for detecting and preventing violations" (ไม่บอกว่านานเท่าไร) · ผู้ใช้ต้องอายุ 18 ปีขึ้นไป — https://aistudio.google.com/docs/terms (เดิมอยู่ที่ ai.google.dev/gemini-api/terms มีผล 23 มี.ค. 2569)
- **[อนุมาน]** สรุปว่า **ห้ามใช้แบบฟรีกับรูปรายงานจริง** เพราะมีคนของ Google อาจได้อ่าน ใช้แบบฟรีได้แค่กับรูปทดสอบที่สร้างด้วย AI ซึ่งตอนนี้ส่งเข้ากลุ่มอยู่
- **[ยืนยันแล้ว]** ThaiOCRBench (ทดสอบ Gemini 2.5 Pro ซึ่งเป็นรุ่นเก่า): คะแนนรวม 0.777 สูงสุดในทุกโมเดล · table parsing 0.686 · fine-grained text recognition 0.499 · full-page OCR 0.897 · ลายมือ 0.714 · key information extraction 0.658 — https://arxiv.org/html/2511.04479v2 · บทความ Typhoon OCR: ใน structure mode Gemini 2.5 Flash ได้ BLEU 0.74 ในหมวดแบบฟอร์มราชการ เทียบกับ GPT-4o ที่ 0.25 — https://arxiv.org/html/2601.14722v1
- **[ยังไม่ยืนยัน]** หน้า rate limit ไม่บอกโควตาของแบบฟรีสำหรับรุ่น Flash บอกแค่ให้ดูใน AI Studio และ "Rate limits are applied per project, not per API key" — https://aistudio.google.com/docs/rate-limits

### 1.5 Tesseract (บนเครื่อง)

- **[ยืนยันแล้ว]** มีไฟล์ภาษาไทย `tha.traineddata` และไฟล์ตามอักษร `script/Thai.traineddata` ในคลัง tessdata_best — https://github.com/tesseract-ocr/tessdata_best
- **[ยืนยันแล้ว]** มีตัวติดตั้งสำหรับ Windows (32 และ 64 บิต) จาก UB Mannheim — https://tesseract-ocr.github.io/tessdoc/Installation.html และ https://github.com/UB-Mannheim/tesseract/wiki · รุ่นล่าสุดคือ 5.5.5 ออกเมื่อ 26 พ.ย. 2569 — https://github.com/tesseract-ocr/tesseract/releases
- **[ยืนยันแล้ว]** ThaiOCRBench รายงาน Tesseract ว่า full-page OCR 0.614 · ลายมือ 0.071 · text recognition 0.271 ผู้วิจัยเขียนว่า OCR แบบเดิมเป็น "useful lower-bound baselines" — https://arxiv.org/html/2511.04479v2 **[ยังไม่ยืนยัน]** ตารางในบทความแสดงผลไม่ครบช่อง ตัวเลข Tesseract และ EasyOCR ได้มาจากการนับช่อง
- **[อนุมาน]** Tesseract ไม่ส่งข้อมูลออกนอกเครื่อง ไม่ต้องมี GPU แต่ได้แค่ข้อความดิบ และไม่มี benchmark ด้านตาราง

### 1.6 EasyOCR และ PaddleOCR (บนเครื่องหรือ Colab)

- **[ยืนยันแล้ว]** EasyOCR รองรับภาษาไทย (`th`) — https://www.jaided.ai/easyocr/ · รันด้วย CPU ได้ด้วย `gpu=False` · ภาษาอังกฤษ "is compatible with every language" แต่ใช้ภาษาอื่นคู่กันไม่ได้ทุกคู่ · ได้ผลเป็นกรอบ ข้อความ และค่าความมั่นใจ · ใช้สัญญาอนุญาต Apache-2.0 · รุ่นล่าสุด 1.7.2 (24 ก.ย. 2567) — https://github.com/JaidedAI/EasyOCR
- **[ยืนยันแล้ว]** ThaiOCRBench รายงาน EasyOCR ว่า full-page OCR 0.61 · ลายมือ 0.124 · text recognition 0.458 — https://arxiv.org/html/2511.04479v2
- **[ยืนยันแล้ว]** PaddleOCR มีโมเดลอ่านภาษาไทย `th_PP-OCRv5_mobile_rec` (ไทยและอังกฤษ) ได้ accuracy 82.68% บนชุดทดสอบภาษาไทยของผู้พัฒนาเอง 4,261 รูป — https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html
- **[ยังไม่ยืนยัน]** PaddleOCR มีชุดอ่านตาราง (PP-StructureV3, General Table Recognition v2) ในเมนูของเอกสาร แต่ยังไม่ได้ตรวจว่าใช้กับภาษาไทยได้ และยังไม่ได้ตรวจคู่มือการรันด้วย CPU บน Windows

### 1.7 Typhoon OCR (SCB 10X)

- **[ยืนยันแล้ว]** Typhoon OCR 1.5 ขนาด 2B สร้างบน Qwen3-VL 2B ใช้สัญญาอนุญาต apache-2.0 รองรับไทยและอังกฤษ ได้ Markdown และใช้ HTML กับตาราง ผู้พัฒนาแนะนำให้รันด้วย vLLM (ตัวอย่างเขียนว่า "GPU Required") ถ้าจะรันบนเครื่องตัวเองให้ใช้รุ่น Ollama และเตือนว่าไฟล์ GGUF ที่ใช้กับ llama.cpp หรือ LM Studio "may suffer from accuracy issues" — https://huggingface.co/scb10x/typhoon-ocr1.5-2b
- **[ยืนยันแล้ว]** Ollama มี `scb10x/typhoon-ocr1.5-3b` (Q4_K_M ผ่านการฝึกแบบ quantization-aware) ขนาด 3.2 GB เรียกได้ที่ `http://localhost:11434` โมเดลถูกออกแบบให้ใช้ prompt เดียวตามที่ให้ไว้ ใช้ prompt อื่นอาจใช้ไม่ได้ — https://ollama.com/scb10x/typhoon-ocr1.5-3b
- **[ยืนยันแล้ว]** Ollama บน Windows ต้องใช้ Windows 10 22H2 ขึ้นไป ไดรเวอร์ NVIDIA ต้องใช้ "if you have an NVIDIA card" และทำงานเป็น background service — https://docs.ollama.com/windows **[ยังไม่ยืนยัน]** เอกสารไม่ได้เขียนตรงๆ ว่ารันด้วย CPU อย่างเดียวได้ และไม่มีตัวเลขความเร็วต่อรูปบน CPU ต้องลองบนเครื่องกาน
- **[ยืนยันแล้ว]** แพ็กเกจ Python `typhoon-ocr` (รุ่น 0.4.1 ออกเมื่อ 13 พ.ย. 2568) ค่าเริ่มต้นจะเรียก API ของ opentyphoon.ai เปลี่ยนเป็นเครื่องตัวเองได้ด้วย `base_url` (เช่น vLLM หรือ Ollama) แพ็กเกจต้องใช้ Poppler (`pdfinfo`, `pdftoppm`) — https://pypi.org/project/typhoon-ocr/ และ https://github.com/scb-10x/typhoon-ocr
- **[ยืนยันแล้ว]** บทความ Typhoon OCR (ทีม Typhoon ของ SCB 10X, 21 ม.ค. 2569) เปรียบเทียบ Gemini 2.5 Pro / GPT-5 / Typhoon V1 7B / Typhoon V1.5 2B
  - แบบฟอร์มราชการไทย: BLEU 0.797 / 0.569 / 0.849 / 0.870 · Levenshtein 0.096 / 0.267 / 0.065 / 0.035
  - ลายมือในแบบฟอร์ม: BLEU 0.594 / 0.368 / 0.321 / 0.522 (หมวดนี้ Gemini 2.5 Pro ดีที่สุด)
  - เฉลี่ย: BLEU 0.605 / 0.459 / 0.558 / 0.644
  - ที่มา: https://arxiv.org/html/2601.14722v1
  - **[อนุมาน]** ผู้ทำ benchmark กับผู้ทำโมเดลเป็นองค์กรเดียวกัน และวัดความเหมือนของข้อความ ไม่ได้วัดว่าแยกช่องข้อมูลถูกหรือไม่
- **[ยืนยันแล้ว]** ข้อตกลงของ API opentyphoon.ai (SCB DataX): ผู้ใช้ต้องรับรองว่า "the Input does not contain any personal data or sensitive personal data" · ผู้ใช้ "perpetually grants, on a royalty-free basis, the Company the right to use such Input" เพื่อ "developing and training the Company's Artificial Intelligence models" · ผลลัพธ์ต้องผ่าน "thorough human review and verification" — https://opentyphoon.ai/tac → **[อนุมาน]** ไม่ควรส่งรูปรายงานจริงเข้า API นี้ ถ้าจะใช้ Typhoon ให้รันเอง
- **[ยังไม่ยืนยัน]** ไม่พบหน้าราคาหรือโควตาอย่างเป็นทางการของ API opentyphoon.ai (เจอแต่เว็บรวบรวมของบุคคลที่สาม จึงไม่นำมาอ้าง)

### 1.8 Google Colab: ใช้ได้แค่ทดลอง

- **[ยืนยันแล้ว]** "notebooks can run for at most 12 hours, depending on availability and your usage patterns" และ runtime จะหลุดเมื่อไม่มีการใช้งาน (idle) · Pro+ รันต่อเนื่องได้ถึง 24 ชม. ถ้ามี compute units พอ — https://research.google.com/colaboratory/faq.html
- **[ยืนยันแล้ว]** "Colab resources are not guaranteed and not unlimited" · แบบฟรี "access to expensive resources like GPUs is heavily restricted" — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** ข้อห้ามของแบบฟรี เช่น "file hosting, media serving, or other web service offerings not related to interactive compute with Colab" และ "connecting to remote proxies" runtime ที่ฝ่าฝืน "may be terminated without warning" — แหล่งเดียวกัน
- **[อนุมาน]** การเปิด Colab เป็นปลายทาง OCR ให้เครื่องกานเรียกตลอดเวลา เป็นทั้ง web service และต้องต่อ tunnel ซึ่งขัดกับข้อห้าม และจะหลุดภายใน 12 ชม. **ใช้ Colab ได้เฉพาะลองเทียบโมเดล** (เช่น Typhoon OCR 7B ด้วย vLLM บน GPU) กับรูปทดสอบที่สร้างด้วย AI เท่านั้น และรูปที่อัปขึ้น Colab ก็ออกนอก รฟท. เหมือนกัน

---

## 2. ดึงรูปจาก LINE: Get content

### 2.1 endpoint และการยืนยันตัวตน

- **[ยืนยันแล้ว]** `GET https://api-data.line.me/v2/bot/message/{messageId}/content` header `Authorization: Bearer {channel access token}` โดเมน `api-data.line.me` ใช้สำหรับข้อมูลขนาดใหญ่ และ "differs from that of other endpoints (`api.line.me`)" — https://developers.line.biz/en/reference/messaging-api/#get-content
- **[ยืนยันแล้ว]** ดึงได้ทั้งรูป วิดีโอ เสียง และไฟล์ ใช้ message ID จาก webhook — แหล่งเดียวกัน และ https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- **[ยืนยันแล้ว]** ถ้าไม่มี channel access token ที่ใช้ได้ จะได้ `401 Unauthorized` — https://developers.line.biz/en/reference/messaging-api/#status-codes
- **[อนุมาน]** เครื่องกานเรียก endpoint นี้เองทางขาออก ไม่ผ่าน tunnel ต้องเก็บ channel access token ไว้ในไฟล์ config ที่ไม่ขึ้น git เหมือน channel secret (`docs/handoff-line-n8n.md` ข้อ 4 บันทึกไว้แล้วว่าฝั่ง gate ยังไม่ได้ใช้รูป ถ้าจะใช้ต้องมี token นี้)

### 2.2 LINE เก็บไว้ให้ดึงได้นานเท่าไร

- **[ยืนยันแล้ว]** "Content is automatically deleted after a certain period from when the message was sent. There is no guarantee for how long content is stored." รูป preview ก็เขียนไว้แบบเดียวกัน — https://developers.line.biz/en/reference/messaging-api/#get-content
- **[ยืนยันแล้ว]** ถ้า message ID ไม่มีอยู่ ได้ `404 Not Found` ถ้าผู้ส่งยกเลิกข้อความ (unsend) ได้ `410 Gone` พร้อมข้อความ "The content is gone" — แหล่งเดียวกัน
- **[อนุมาน]** LINE ไม่บอกระยะเวลา จึงต้องดึงรูปมาเก็บบนเครื่องทันทีที่รับ webhook อย่ารอให้คนเปิดหน้าเว็บ ถ้าเครื่องปิดแล้ว n8n ส่งซ้ำทีหลัง ก็ยังมีโอกาสที่รูปถูกลบไปแล้ว ให้ถือว่า 404/410 เป็นสถานะปกติ แล้วแสดงในหน้าเว็บว่า "ดึงรูปไม่ได้"
- **[ยังไม่ยืนยัน]** รูป 2 รูปที่เข้ามาเมื่อ 30 พ.ย. ตอนเช้า (ที่ได้ 401 ตาม `docs/handoff-line-n8n.md`) อาจดึงไม่ได้แล้ว ถ้าจะใช้ทดสอบให้ลองดึงโดยเร็ว หรือขอให้ส่งใหม่

### 2.3 ขนาดและชนิดไฟล์

- **[ยืนยันแล้ว]** ได้ไฟล์ดิบ "The file format of the binary data is indicated in the `Content-Type` header of the response" และ "Content sent by users may be transformed internally, such as shrinking." — https://developers.line.biz/en/reference/messaging-api/#get-content
- **[ยืนยันแล้ว]** มี endpoint `/content/preview` ให้รูปเล็กสำหรับแสดงตัวอย่าง ("image data converted to a smaller data size than the original content") — แหล่งเดียวกัน → **[อนุมาน]** ใช้ preview ทำรูปย่อในหน้ายืนยันได้ แต่ต้องใช้ `/content` ตัวเต็มส่งให้ตัวอ่าน
- **[ยืนยันแล้ว]** สถานะ `202` (ยังเตรียมไฟล์ไม่เสร็จ) เกิดกับวิดีโอและเสียงขนาดใหญ่เท่านั้น — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** ถ้าแขวงส่งเป็นไฟล์ (เช่น PDF) จะมาเป็น file message ที่มี `fileName` และ `fileSize` และดึงด้วย Get content ได้เหมือนกัน — https://developers.line.biz/en/reference/messaging-api/#wh-file
- **[ยังไม่ยืนยัน]** LINE ไม่ได้ระบุขนาดหรือความละเอียดสูงสุดของรูปที่ได้ และไม่บอกว่าย่อมากแค่ไหน ต้องดูขนาดจริงจากรูปทดสอบก่อนตั้งค่าความละเอียดของตัวอ่าน
- **[ยืนยันแล้ว]** rate limit ของ endpoint ที่ไม่ได้ระบุชื่อในตารางคือ 2,000 requests ต่อวินาทีต่อ channel — https://developers.line.biz/en/reference/messaging-api/#rate-limits **[อนุมาน]** Get content อยู่ในกลุ่มนี้ เกินความต้องการมาก

### 2.4 รูปที่ส่งพร้อมกันหลายรูป (imageSet)

- **[ยืนยันแล้ว]** ถ้าผู้ใช้ส่งหลายรูปพร้อมกัน LINE ส่ง webhook แยก **รูปละหนึ่ง event** แต่ละรูปมี message `id` ของตัวเอง และมี `imageSet.id` (เหมือนกันทั้งชุด) · `imageSet.index` (เริ่มที่ 1) · `imageSet.total` (จำนวนรูปในชุด) ซึ่งจะมีเฉพาะตอนส่งหลายรูป — https://developers.line.biz/en/reference/messaging-api/#wh-image
- **[ยืนยันแล้ว]** "The webhooks are delivered in an undefined order, not in the order of the values in `imageSet.index`." — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** `index` และ `total` "won't be included if the sender is using LINE 11.15 or earlier for Android" — แหล่งเดียวกัน
- **[อนุมาน]** วิธีจัดการ:
  1. ดึงรูปทุกรูปทันทีด้วย id ของรูปนั้น
  2. รวมกลุ่มด้วย `imageSet.id` เรียงด้วย `index`
  3. รอจนครบ `total` แล้วจึงสร้างข้อเสนอหนึ่งชุด
  4. ถ้าไม่มี `total` ให้ตั้งเวลารอ (เช่น 1–2 นาทีหลังรูปล่าสุดของชุด) แล้วเรียงตาม `timestamp`
  5. กันซ้ำด้วย `webhookEventId` เหมือนข้อความตัวอักษร

### 2.5 contentProvider

- **[ยืนยันแล้ว]** `contentProvider.type` มีสองค่า: `line` = ผู้ใช้ LINE ส่งมา ดึงด้วย Get content ได้ · `external` = ไฟล์อยู่ที่ `contentProvider.originalContentUrl` (และ `previewImageUrl`) บนเซิร์ฟเวอร์ที่ "isn't provided by LY Corporation" ดึงด้วย Get content **ไม่ได้** — https://developers.line.biz/en/reference/messaging-api/#wh-image
- **[ยังไม่ยืนยัน]** เอกสารไม่ได้บอกว่ากรณีไหนในกลุ่มจะได้ `external` **[อนุมาน]** รูปที่สมาชิกส่งจากแอปน่าจะเป็น `line` ทั้งหมด ถ้าเจอ `external` ให้บันทึกไว้ อย่าดึง URL นั้นอัตโนมัติ เพราะเป็นเซิร์ฟเวอร์ภายนอกที่ไม่รู้จัก

---

## 3. ข้อสังเกตที่ใช้ตัดสิน

- **[อนุมาน]** ความเสี่ยงใหญ่ของงานนี้คือ **กม. ผิด** (เว็บเดิมเคยพิมพ์ 537+297.35 แทน 537+279.35) OCR แบบเดิมอาจอ่านตัวเลขผิด ส่วนโมเดลที่ดูรูปได้อาจ "แต่ง" ค่าที่ดูสมเหตุสมผล (เอกสาร Claude เขียนเรื่อง hallucinate ไว้ตรงๆ) จะเลือกวิธีไหนก็ต้องมีตัวกันสามชั้นเหมือนกัน: (1) ส่ง กม. ดิบเข้า `match_km` ใน `tools/parse_line_report.py` เพื่อจับคู่กับทะเบียนในระยะ 50 ม. (2) ถ้าไม่ตรงก็ติดป้าย "กม. ไม่ตรงทะเบียน" ให้คนเลือกเอง (3) หน้ายืนยันต้องแสดงรูปต้นฉบับข้างข้อเสนอ
- **[อนุมาน]** โจทย์มีรูปหลายแบบ (แคปข้อความ แบบฟอร์ม ตาราง รูปถ่ายกระดาษ) วิธีที่ให้ JSON ตาม schema ได้ทันทีจะรับรูปแบบใหม่ได้โดยไม่ต้องเขียนตัวแยกช่องเพิ่ม ส่วน OCR แบบดั้งเดิมต้องเขียนกฎแยกช่องเพิ่มทุกครั้งที่มีรูปแบบใหม่
- **[อนุมาน]** เดโมมีรูปแค่ไม่กี่รูปต่อวัน ทุกวิธีมีค่าใช้จ่ายไม่ถึง 2 ดอลลาร์ต่อเดือน สิ่งที่ใช้ตัดสินจริงจึงเป็นความแม่น เงื่อนไขข้อมูล และแรงที่ต้องใช้สร้าง
- **[อนุมาน]** ตอนนี้ข้อความในกลุ่มก็ผ่าน LINE (LY Corporation) และ n8n อยู่แล้ว การส่งรูปไป API อีกเจ้าเป็นการเพิ่มผู้ประมวลผลอีกหนึ่งราย ควรใส่ไว้ในประกาศความเป็นส่วนตัวที่แจ้งสมาชิกกลุ่ม (ดู `docs/research/line-bot.md` ข้อ LINE User Data Policy) **[ยังไม่ยืนยัน]** ยังไม่รู้ว่า รฟท. มีระเบียบห้ามส่งข้อมูลปฏิบัติการไปบริการคลาวด์ต่างประเทศหรือไม่ ต้องถามหัวหน้าแขวงหรือฝ่ายที่ดูแล

## 4. คำแนะนำสำหรับเดโม (หนึ่งแขวง ไม่กี่รูปต่อวัน)

### วิธีที่แนะนำ: Gemini Flash แบบจ่ายเงิน อ่านรูปแล้วคืน JSON ตาม schema

ขั้นตอน:

1. webhook รูปมาถึง → `tools/server.py` ดึง `/content` ทันที เก็บในโฟลเดอร์ที่ไม่ขึ้น git รวมกลุ่มตาม `imageSet` (ข้อ 2.4)
2. ส่งรูปไปที่ Gemini Flash (เช่น 3.6 Flash หรือ 3.5 Flash-Lite) ผ่านโปรเจกต์ที่ **เปิด billing แล้ว** ขอ JSON ตาม schema ที่ใช้คำตาม `CONTEXT.md`
   - ระดับรายงาน: `report_date`, `transcript` (ถอดข้อความทั้งรูปตามที่เห็น)
   - ระดับเหตุขัดข้อง: `km_raw`, `ชนิด`, `อาการ`, `สาเหตุ`, `โทรเลข` (`เลขที่`, `วันที่`), `สถานะงานซ่อม`, `ข้อความต้นฉบับของบรรทัด`
   - ทุกช่องอนุญาตให้เป็น `null` และสั่งว่า "ถ้าอ่านไม่ออกให้เว้น ห้ามเดา"
3. ตรวจค่าในโค้ด (Gemini บอกเองว่าต้อง validate) แล้วส่ง `km_raw` เข้า `match_km` เดิม ส่ง `transcript` เข้า `parse_line_report.py` อีกทาง ถ้าสองทางได้ กม. ไม่ตรงกัน ให้ติดธงให้คนดู
4. สร้างข้อเสนอแสดงคู่กับรูปต้นฉบับ คนแขวงยืนยัน แก้ หรือปัดตก

เหตุผล:

- **ความแม่น:** benchmark ภาษาไทยที่เผยแพร่ ให้ Gemini เป็นอันดับหนึ่งในกลุ่มโมเดลเชิงพาณิชย์ทั้งสองชุด (ThaiOCRBench คะแนนรวม 0.777 ชนะทุกหมวดที่ดู ในบทความ Typhoon ส่วน Gemini 2.5 Flash ชนะ GPT-4o ห่างมากในหมวดแบบฟอร์มราชการ) และในหมวดลายมือ Gemini 2.5 Pro ชนะ Typhoon 1.5
- **ได้ช่องข้อมูลทันที:** รองรับแคป ฟอร์ม และตารางด้วยโค้ดชุดเดียว ไม่ต้องเขียนตัวแยกช่องตามแบบฟอร์ม
- **เงื่อนไขข้อมูลรับได้ถ้าใช้แบบจ่ายเงิน:** Google ไม่นำไปปรับปรุงผลิตภัณฑ์ เก็บ log แค่เพื่อตรวจการละเมิด
- **ถูก:** ประมาณ 0.4–1.4 เซนต์ต่อรูป **[คำนวณ]**
- **ไม่ต้องใช้ GPU:** เครื่องกานยังเป็นแค่ stdlib server

ข้อควรระวัง:

- **ห้ามใช้แบบฟรีกับรูปจริง** (Google นำไปใช้ และอาจมีคนอ่าน) ใช้แบบฟรีได้แค่กับรูปทดสอบที่สร้างด้วย AI
- benchmark ที่มีเป็นของรุ่นเก่า (2.5) **[ยังไม่ยืนยัน]** ว่ารุ่น 3.x อ่านภาษาไทยได้ดีเท่ากันหรือดีกว่า
- การสมัครและเปิด billing ต้องให้กานทำเอง

ก่อนตัดสิน ควรลองให้จบในหนึ่งวัน: ส่งรูปทดสอบที่สร้างด้วย AI (ไม่ใช่รายงานจริง) 10 รูป วัดว่าได้ กม. โทรเลข และวันที่ ถูกกี่ช่อง เทียบกับ Claude Haiku 5.5 / Sonnet 5.5 (ใช้ structured outputs ซึ่งรับประกัน schema และไม่นำรูปไปฝึก) ถ้า Claude ได้คะแนนเท่ากันหรือดีกว่า ก็เลือก Claude ได้เลย เพราะเงื่อนไขข้อมูลไม่ต่างกันมาก (ลบภายใน 30 วันเทียบกับ log ช่วงหนึ่ง) ส่วนค่าใช้จ่ายห่างกันไม่กี่เซนต์

### ทางสำรอง: Typhoon OCR 1.5 (3B) ผ่าน Ollama บนเครื่องกาน

ใช้เมื่อ รฟท. หรือหัวหน้าแขวงไม่ให้ส่งรูปออกนอกองค์กร หรือเมื่อ API ใช้ไม่ได้

- **ขั้นตอน:** ติดตั้ง Ollama → `ollama run scb10x/typhoon-ocr1.5-3b` → เรียกด้วย prompt ที่โมเดลกำหนด → ได้ Markdown และตาราง HTML → แยกช่องด้วยกฎ โดยต่อยอด `parse_line_report.py` ให้รับตาราง HTML
- **ข้อดี:** รูปไม่ออกนอกเครื่อง ไม่มีค่าใช้จ่าย และเป็นตัวที่เก่งภาษาไทยที่สุดในหมวดแบบฟอร์มราชการตามบทความของผู้พัฒนา
- **ข้อเสีย:** ต้องเขียนตัวแยกช่องเอง · ความเร็วบน CPU **[ยังไม่ยืนยัน]** (ไม่กี่รูปต่อวัน ถ้าใช้หลายนาทีต่อรูปก็ยังรับได้) · ต้องดาวน์โหลดโมเดล 3.2 GB · ลายมือทำได้แย่กว่า Gemini
- **ถ้า CPU ช้าจนใช้ไม่ได้:** ใช้ Cloud Vision `DOCUMENT_TEXT_DETECTION` แทนตัวอ่านข้อความ ฟรีในปริมาณเดโม ไม่เขียนรูปลงดิสก์ และไม่นำไปฝึก แต่ยังต้องใช้ตัวแยกช่องชุดเดียวกัน

### ที่ไม่แนะนำ

- **Google Colab เป็นบริการ:** หลุดภายใน 12 ชม. และขัดข้อห้าม (ข้อ 1.8)
- **API ของ opentyphoon.ai กับรูปจริง:** ให้สิทธิ์ฝึกโมเดลตลอดไป และห้ามมีข้อมูลส่วนบุคคล
- **Tesseract หรือ EasyOCR เป็นตัวหลัก:** benchmark ภาษาไทยต่ำกว่า และได้แค่ข้อความดิบ

## 5. สิ่งที่ต้องทดลองหรือถามต่อ

1. ขนาดและความละเอียดจริงของรูปที่ได้จาก Get content (LINE ย่อแค่ไหน) และ LINE เก็บไว้ให้ดึงได้กี่ชั่วโมงหรือกี่วัน โดยดึงรูปทดสอบซ้ำหลังผ่านไป 1, 24 และ 72 ชม.
2. ผลลองกับรูปทดสอบที่สร้างด้วย AI 10 รูป: Gemini Flash (แบบจ่ายเงิน) เทียบกับ Claude Haiku/Sonnet 5.5 นับช่อง กม. โทรเลข และวันที่ที่ถูก
3. Typhoon OCR 1.5 3B ผ่าน Ollama บนเครื่องกาน (CPU) ใช้เวลากี่วินาทีต่อรูป
4. จำนวน token จริงของคำตอบ JSON ภาษาไทยต่อรูป เพื่อปรับตัวเลขค่าใช้จ่าย
5. รฟท. มีระเบียบเรื่องส่งข้อมูลไปบริการคลาวด์หรือไม่ และหัวหน้าแขวงยอมให้ส่งรูปรายงานไปผู้ให้บริการ AI ภายนอกหรือไม่
6. รูปรายงานจริงเป็นแคปข้อความ ฟอร์มพิมพ์ หรือฟอร์มลายมือ (ถ้าเป็นลายมือ ตัวที่ไม่มีหลักฐานว่าอ่านลายมือไทยได้ คือ Cloud Vision และ Tesseract ใช้ไม่ได้)

## แหล่งอ้างอิง

**LINE**
- LINE Messaging API reference (Get content, Image/File message, Rate limits, Status codes): https://developers.line.biz/en/reference/messaging-api/ (ฉบับ Markdown: https://developers.line.biz/en/reference/messaging-api/index.html.md)
- LINE Receiving messages: https://developers.line.biz/en/docs/messaging-api/receiving-messages/

**Google**
- Cloud Vision OCR language support: https://docs.cloud.google.com/vision/docs/languages
- Cloud Vision fullTextAnnotation: https://docs.cloud.google.com/vision/docs/fulltext-annotations
- Cloud Vision pricing: https://cloud.google.com/vision/pricing
- Cloud Vision data usage FAQ: https://docs.cloud.google.com/vision/docs/data-usage
- Gemini API pricing: https://aistudio.google.com/docs/pricing
- Gemini API terms: https://aistudio.google.com/docs/terms
- Gemini image understanding: https://aistudio.google.com/docs/image-understanding
- Gemini structured output: https://aistudio.google.com/docs/structured-output
- Gemini rate limits: https://aistudio.google.com/docs/rate-limits
- Google Colab FAQ: https://research.google.com/colaboratory/faq.html

**Anthropic**
- Claude vision: https://platform.claude.com/docs/en/build-with-claude/vision
- Claude structured outputs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- Claude pricing: https://platform.claude.com/docs/en/about-claude/pricing
- Claude models overview: https://platform.claude.com/docs/en/about-claude/models/overview
- API and data retention: https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention
- Anthropic commercial data retention: https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data

**Benchmark ภาษาไทย**
- ThaiOCRBench (SCB 10X): https://arxiv.org/html/2511.04479v2
- Typhoon OCR paper: https://arxiv.org/html/2601.14722v1

**Typhoon OCR**
- model card: https://huggingface.co/scb10x/typhoon-ocr1.5-2b
- Ollama: https://ollama.com/scb10x/typhoon-ocr1.5-3b
- แพ็กเกจ Python: https://pypi.org/project/typhoon-ocr/
- ข้อตกลง opentyphoon.ai: https://opentyphoon.ai/tac

**OCR บนเครื่อง**
- Ollama บน Windows: https://docs.ollama.com/windows
- Tesseract installation: https://tesseract-ocr.github.io/tessdoc/Installation.html
- tessdata_best: https://github.com/tesseract-ocr/tessdata_best
- Tesseract releases: https://github.com/tesseract-ocr/tesseract/releases
- EasyOCR: https://github.com/JaidedAI/EasyOCR และ https://www.jaided.ai/easyocr/
- PaddleOCR PP-OCRv5 multilingual: https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html
