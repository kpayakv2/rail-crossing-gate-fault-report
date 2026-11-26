# บอท LINE ในกลุ่มแขวง: ทำอะไรได้บ้าง และรับข้อความถึงเครื่องกานอย่างไร

ผลค้นคว้าสำหรับ issue #2 (ส่วนหนึ่งของ #1) ค้นเมื่อ 26 พ.ย. 2569 จากเอกสารทางการของ LINE Developers, LINE for Business ประเทศไทย, Cloudflare, ngrok และ Tailscale ไม่ได้สมัครบัญชีใดๆ และไม่ได้ทดลองจริง

เครื่องหมาย: **[ยืนยันแล้ว]** = มีประโยคในแหล่งทางการรองรับตรงๆ · **[อนุมาน]** = สรุปจากหลายประโยคในเอกสาร แต่เอกสารไม่ได้เขียนตรงๆ · **[ยังไม่ยืนยัน]** = หาแหล่งทางการไม่เจอ หรือต้องทดลองจริง

## สรุปสั้น

- บอทได้รับ webhook ของ **ทุกข้อความ** ในกลุ่ม ไม่ต้อง mention บอท ข้อความที่ mention บอทก็มาเป็น message event ปกติ แค่มีธง `isSelf` เพิ่ม
- บอท **อ่านข้อความก่อนเข้ากลุ่มไม่ได้** และไม่มี API ดึงข้อความย้อนหลัง ข้อความที่ส่งตอนเครื่องกานปิดหรือเน็ตหลุดอาจหายไปเลย ถ้าจะเก็บย้อนหลังให้ใช้การ "บันทึกประวัติการแชทเป็นไฟล์ .txt" จากแอป LINE แล้วนำเข้าแบบให้คนยืนยัน
- ได้ `userId` ของผู้ส่ง ถ้าผู้ส่งยินยอมให้เข้าถึงโปรไฟล์ไว้แล้ว (ผู้ใช้ LINE บน iOS/Android ยินยอมตอนเริ่มใช้แอป) และดึงชื่อที่แสดงได้ แม้ผู้ส่งไม่ได้เพิ่มบัญชีเป็นเพื่อน
- webhook ต้องเป็น HTTPS ที่ใช้ใบรับรองจาก CA สาธารณะ ต้องตรวจลายเซ็น `x-line-signature` ด้วย channel secret และต้องตอบ 200 ภายใน 2 วินาที
- **การรับข้อความไม่เสียเงิน** **[อนุมาน]** การตอบกลับ (reply) ตอนนี้ไม่นับโควตา แต่ในไทยตั้งแต่ 1 ก.พ. 2570 Reply API ฟรีแค่ 25,000 ข้อความต่อเดือน และต้องลงทะเบียนผ่าน Agency Partner ส่วน push นับตามจำนวนสมาชิกในกลุ่ม แพ็กเกจฟรีส่งได้ 300 ข้อความต่อเดือน
- ทางเข้าถึงเครื่องกาน: แนะนำ **ngrok แพ็กเกจฟรี** สำหรับเดโม ได้ URL คงที่หนึ่งชื่อ ใช้พอร์ตขาออก 443 และโควตาเหลือเฟือ ส่วน Cloudflare Quick Tunnel ใช้ทดสอบชั่วคราวได้ แต่ URL เปลี่ยนทุกครั้งที่รันใหม่
- ความเป็นส่วนตัว: นโยบายของ LINE ถือว่าข้อความในบัญชีทางการเป็น "LINE User Information" ถ้าเก็บนานเกิน 24 ชั่วโมง ต้องแจ้งผู้ใช้ และต้องมีนโยบายความเป็นส่วนตัว ดังนั้น **ต้องแจ้งสมาชิกกลุ่ม**

---

## 1. บอทในกลุ่มได้อะไรบ้าง

### 1.1 ได้ทุกข้อความ หรือเฉพาะที่ mention

- **[ยืนยันแล้ว]** เมื่อผู้ใช้ส่งข้อความในกลุ่มที่มีบัญชีทางการอยู่ LINE Platform จะส่ง message event ไปที่ bot server เหมือนแชทหนึ่งต่อหนึ่ง เอกสารไม่ได้จำกัดว่าต้อง mention — https://developers.line.biz/en/docs/messaging-api/group-chats/
- **[ยืนยันแล้ว]** การ mention บอทไม่ได้เป็น event แยก เป็นค่าใน text message object ของ webhook ปกติ: `mention.mentionees[].isSelf` เป็น `true` — https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- **[ยืนยันแล้ว]** event ที่ได้ในกลุ่ม: Message, Edit, Unsend, Join, Leave, Member join, Member leave, Postback (ไม่ได้ Follow/Unfollow) ส่วน Edit event (มีคนแก้ข้อความ) ได้เฉพาะในกลุ่ม — https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- **[อนุมาน]** สรุปว่าบอทได้รับทุกข้อความ ไม่ต้อง mention ต่างจาก Telegram ที่มี privacy mode ควรทดลองยืนยันในกลุ่มทดสอบก่อนเชิญเข้ากลุ่มจริง

ผลต่อการออกแบบ: เดโมต้องรองรับ **Edit** (คนแก้รายงานประจำวันหลังส่ง) และ **Unsend** (คนยกเลิกข้อความ) แนวทางของ LINE ให้ "respect the user's intent to unsend a sent message" — https://developers.line.biz/en/docs/messaging-api/development-guidelines/ ถ้าข้อความถูกยกเลิก ให้ถอนรายการที่รอคนยืนยันออก

### 1.2 อ่านข้อความย้อนหลังก่อนบอทเข้ากลุ่มได้ไหม

- **[ยืนยันแล้ว]** "There is no API available to get the text again after receiving the webhook" — https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- **[อนุมาน]** webhook เป็นแบบ push เท่านั้น ส่งเฉพาะ event ที่เกิดขึ้นหลังบอทอยู่ในกลุ่ม เอกสารไม่มี API ประวัติแชทเลย จึงอ่านข้อความก่อนเข้ากลุ่ม **ไม่ได้** (ไม่พบประโยคที่เขียนตรงๆ)
- **[ยืนยันแล้ว]** ทางเลือกสำหรับข้อมูลย้อนหลัง: แอป LINE บันทึกประวัติแชทเป็นไฟล์ข้อความได้ แต่ไฟล์นี้ใช้กู้คืนแชทกลับเข้า LINE ไม่ได้ — https://help.line.me/line/smartphone/?contentId=20007388 (หัวข้อภาษาไทย "วิธีบันทึกประวัติการแชทเป็นไฟล์ข้อความ (.txt)" อยู่ใน https://help.line.me/line/smartphone/categoryId/20007850?lang=th) **[ยังไม่ยืนยัน]** ยังไม่ได้ตรวจรูปแบบไฟล์ของแชทกลุ่ม

### 1.3 ข้อความหายได้ไหม (เครื่องกานปิด/เน็ตหลุด)

- **[ยืนยันแล้ว]** การส่งซ้ำ (Webhook redelivery) **ปิดไว้เป็นค่าเริ่มต้น** ต้องเปิดในแท็บ Messaging API LINE ไม่เปิดเผยจำนวนครั้งและช่วงเวลาที่ส่งซ้ำ และ "doesn't guarantee that webhooks will be reliably delivered" — https://developers.line.biz/en/docs/messaging-api/receiving-messages/
- **[ยืนยันแล้ว]** ถ้ารับ webhook ไม่ได้นานๆ LINE "may suspend sending webhooks to your bot server" — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** event ที่ส่งซ้ำ ลำดับอาจสลับกัน ให้ดูจาก `timestamp` และ event เดิมอาจมาซ้ำ ให้กันซ้ำด้วย `webhookEventId` (event ที่ส่งซ้ำมี `deliveryContext.isRedelivery`) — แหล่งเดียวกัน

ผลต่อการออกแบบ: เครื่องกานต้องเปิดและออนไลน์ตอนแขวงส่งรายงานประจำวันช่วงเย็น ถ้าพลาดไปให้ใช้ไฟล์ .txt จากข้อ 1.2 เติมช่องว่าง

### 1.4 ได้ชื่อหรือ id ของผู้ส่งไหม และเงื่อนไขความยินยอม

- **[ยืนยันแล้ว]** `source` ของ message event ในกลุ่มมี `groupId` และ `userId` ของผู้ส่ง — https://developers.line.biz/en/docs/messaging-api/group-chats/
- **[ยืนยันแล้ว]** Messaging API reference ระบุ `userId` ของ source ว่า "Only included in message events" และนับเฉพาะผู้ใช้ LINE บน iOS และ Android — https://developers.line.biz/en/reference/messaging-api/
- **[ยืนยันแล้ว]** ผู้ใช้ต้องยินยอมให้เข้าถึงโปรไฟล์ก่อน ผู้ใช้ iOS/Android ยินยอมตอนเริ่มใช้แอป ผู้ที่ใช้แค่ LINE บน PC ยินยอมไม่ได้ ถ้าผู้ใช้ไม่ยินยอม ข้อมูลโปรไฟล์จะไม่อยู่ใน webhook ("If a user gave no consent ... the webhook contains no user ID") — https://developers.line.biz/en/docs/messaging-api/user-consent/ และ https://developers.line.biz/en/docs/messaging-api/getting-user-ids/
- **[ยืนยันแล้ว]** endpoint "Get group chat member profile" ดึงชื่อที่แสดงและรูปของสมาชิกกลุ่มได้ ถ้ารู้ userId "regardless of whether they have added your LINE Official Account as a friend, or blocked your LINE Official Account" — https://developers.line.biz/en/reference/messaging-api/
- **[ยืนยันแล้ว]** endpoint "Get group chat member user IDs" (ขอรายชื่อสมาชิกทั้งกลุ่ม) "available only for verified or premium accounts" แต่วิธีรับ userId จาก webhook ใช้ได้กับทุกบัญชี — https://developers.line.biz/en/docs/messaging-api/getting-user-ids/

ผลต่อการออกแบบ: ทุกข้อความแจ้งเหตุ **อาจไม่มี userId** ให้เก็บ `userId` ถ้ามี และให้คนยืนยันผู้แจ้งในหน้าเว็บ อย่าเดาจากชื่อ

### 1.5 ข้อจำกัดเฉพาะกลุ่ม

- **[ยืนยันแล้ว]** ต้องเปิด "Allow bot to join group chats" ในแท็บ Messaging API ของ LINE Developers Console ค่าเริ่มต้นคือปิด — https://developers.line.biz/en/docs/messaging-api/group-chats/
- **[ยืนยันแล้ว]** "At any time, only one LINE Official Account can be in a group chat" — ถ้ากลุ่มแขวงมีบัญชีทางการอื่นอยู่แล้ว ต้องเอาออกก่อน — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** ข้อความที่บอทส่งในกลุ่มสมาชิกทุกคนเห็น และส่ง multicast ในกลุ่มไม่ได้ — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** รูปภาพหรือไฟล์ใน webhook มีแค่ message ID ต้องดึงเนื้อหาด้วย Get content ทันที เพราะ "Content is automatically deleted after a certain period" และ "There is no guarantee for how long content is stored" — https://developers.line.biz/en/reference/messaging-api/
- **[ยืนยันแล้ว]** request ขนาดสูงสุด 2MB และข้อความตัวอักษรยาวได้ไม่เกิน 5000 ตัวอักษร — https://developers.line.biz/en/docs/partner-docs/development-guidelines/
- **[ยังไม่ยืนยัน]** จำนวนสมาชิกสูงสุดของกลุ่ม และพฤติกรรมของ auto-response หรือข้อความทักทายของบัญชีทางการในกลุ่ม (ควรปิดไม่ให้บอทพูดเองในกลุ่ม) ยังไม่ได้ตรวจจากแหล่งทางการ

## 2. ข้อกำหนดของ webhook และทางเข้าถึงเครื่องกาน

### 2.1 ข้อกำหนดของ webhook

- **[ยืนยันแล้ว]** "The webhook URL must use HTTPS" และใบรับรองต้องออกโดย CA ที่เชื่อถือกันทั่วไป "Self-signed certificates aren't permitted" — https://developers.line.biz/en/docs/messaging-api/building-bot/
- **[ยืนยันแล้ว]** รองรับ TLS 1.2 และ 1.3 ไม่รองรับ TLS 1.1 หรือต่ำกว่า — https://developers.line.biz/en/docs/messaging-api/ssl-tls-spec-of-the-webhook-source/
- **[ยืนยันแล้ว]** ตั้ง webhook URL ได้ endpoint เดียว ("Only one bot server endpoint can be set") ตั้งแล้วกด Verify แล้วเปิด Use webhook — https://developers.line.biz/en/docs/messaging-api/building-bot/
- **[ยืนยันแล้ว]** การตรวจลายเซ็น: header `x-line-signature` · HMAC-SHA256 · key คือ channel secret (แท็บ Basic settings) · เข้ารหัส Base64 แล้วเทียบ · ต้องใช้ **body ดิบ** ตามที่รับมา ห้าม parse หรือจัดรูป JSON ก่อนตรวจ · ถ้าไม่ตรงหรือไม่มี header ให้ทิ้ง · LINE ไม่เปิดเผย IP จึงใช้ IP allowlist แทนไม่ได้ · ถ้าออก channel secret ใหม่ ตัวเก่าจะใช้ไม่ได้ทันที — https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/
- **[ยืนยันแล้ว]** "The bot server must return status code `200` after it receives the HTTP POST request" — https://developers.line.biz/en/reference/messaging-api/
- **[ยืนยันแล้ว]** "Respond with HTTP status code `200` within 2 seconds" และแนะนำให้แยกการประมวลผลออกไปทำแบบ async — https://developers.line.biz/en/docs/partner-docs/development-guidelines/ (เอกสารนี้เขียนสำหรับลูกค้าองค์กร แต่เป็นตัวเลขทางการตัวเดียวที่เจอ)
- **[ยืนยันแล้ว]** reply token ใช้ได้ครั้งเดียว และต้องใช้ภายใน 1 นาทีหลังได้ webhook — https://developers.line.biz/en/reference/messaging-api/
- **[ยืนยันแล้ว]** แนวทางของ LINE แนะนำให้เก็บ log ของ webhook ที่ได้รับไว้ระยะหนึ่ง เพราะ LINE ไม่ให้ log ย้อนหลังแม้ร้องขอ — https://developers.line.biz/en/docs/messaging-api/development-guidelines/

ผลต่อการออกแบบ (Python บนเครื่องกาน): รับ POST → ตรวจลายเซ็นจาก body ดิบ → เขียน body ดิบลงตาราง SQL ขาเข้า (กันซ้ำด้วย `webhookEventId`) → ตอบ 200 ทันที → แยกงานอ่าน/เทียบไปทำทีหลัง แล้วให้คนยืนยันในหน้าเว็บ

### 2.2 ทางเลือกให้ LINE เข้าถึงเครื่อง Windows ที่อยู่หลัง NAT หรือเครือข่าย รฟท.

ทุกทางเลือกด้านล่างให้เครื่องกานต่อ **ขาออก** ไปหาผู้ให้บริการ จึงไม่ต้องเปิดพอร์ตขาเข้าหรือมี IP สาธารณะ และใบรับรองฝั่งสาธารณะเป็นของผู้ให้บริการ ซึ่งผ่านข้อกำหนดของ LINE **[อนุมาน]**

| ทางเลือก | ต้องมีบัญชี | URL คงที่ไหม | ข้อจำกัด | พอร์ตขาออกที่ต้องใช้ | ค่าใช้จ่าย |
| --- | --- | --- | --- | --- | --- |
| Cloudflare Quick Tunnel (`trycloudflare.com`) | ไม่ต้องมีบัญชีหรือโดเมน | **ไม่คงที่** "The hostname changes each time you create a Quick Tunnel" ต้องไปแก้ webhook URL ใน Console ทุกครั้งที่รันใหม่ | สำหรับทดสอบเท่านั้น ไม่รับประกัน uptime รับ request ค้างพร้อมกันได้ 200 รายการ | 7844 (UDP/TCP) | ฟรี |
| Cloudflare Tunnel แบบมีชื่อ (named/remote-managed) | บัญชี Cloudflare + โดเมนที่เพิ่มเข้า Cloudflare ("you must add a website to Cloudflare") | คงที่ ใช้ hostname ที่ตั้งเอง | ติดตั้ง `cloudflared` เป็น Windows service ได้ | 7844 (UDP/TCP) ถ้าไฟร์วอลล์ปิด 7844 ทั้งสองแบบ tunnel จะใช้ไม่ได้ | Tunnel "Available on all plans" **[ยังไม่ยืนยัน]** ไม่เจอหน้าราคาที่เขียนว่าฟรีตรงๆ และโดเมนต้องซื้อเอง ไม่ได้ตรวจราคา |
| ngrok แพ็กเกจ Free | บัญชี ngrok | **คงที่** โดเมน dev หนึ่งชื่อ (`*.ngrok-free.app`) "doesn't change when you restart the agent" | ต่อเดือน: 20,000 HTTP requests, data out 1 GB · 4,000 requests ต่อนาที · หน้าเตือนของ ngrok ขึ้นเฉพาะ browser ไม่ขึ้นกับ webhook · endpoint ฟรีไม่มี timeout | 443 (`connect.ngrok-agent.com`) และ 80 สำหรับเช็ก CRL (ปิดได้) | ฟรี แพ็กเกจจ่ายถูกสุดคือ Hobbyist $8/เดือน (จ่ายรายปี) หรือ $10/เดือน |
| Tailscale Funnel | บัญชี Tailscale | ใช้โดเมน `<tailnet>.ts.net` **[ยังไม่ยืนยัน]** เอกสารไม่ได้บอกว่าคงที่ | ยังเป็น beta · ใช้ได้เฉพาะพอร์ต 443/8443/10000 · มีเพดาน bandwidth แต่ไม่บอกตัวเลข | ไม่ได้ตรวจ | "available for all plans" |

แหล่งอ้างอิงของตาราง:
- Quick Tunnel: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/ (หน้าหลักคือ https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
- Tunnel ทั่วไปและการต่อขาออกเท่านั้น: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/ · "Available on all plans": https://developers.cloudflare.com/tunnel/
- named tunnel ต้องมีโดเมน: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/
- Windows service: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/as-a-service/windows/
- พอร์ต 7844: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/
- ngrok ราคา: https://ngrok.com/pricing · ขีดจำกัดแพ็กเกจฟรีและหน้าเตือน: https://ngrok.com/docs/pricing-limits/free-plan-limits/ · พอร์ตขาออก: https://ngrok.com/docs/gateway/agent/connectivity และ https://ngrok.com/docs/guides/running-behind-firewalls
- Tailscale Funnel: https://tailscale.com/kb/1223/funnel

หมายเหตุ:
- **[อนุมาน]** รูปและไฟล์ไม่ได้วิ่งผ่าน tunnel เพราะเครื่องกานดึงเองด้วย Get content ทางขาออก โควตาของ tunnel จึงใช้แค่ webhook ที่เป็น JSON ขนาดเล็ก ngrok ให้ 20,000 requests ต่อเดือน เท่ากับประมาณ 650 requests ต่อวัน ซึ่งน่าจะเกินปริมาณข้อความในกลุ่มแขวงมาก **[ยังไม่ยืนยัน]** ยังไม่มีตัวเลขจริงว่ากลุ่มแขวงมีข้อความวันละกี่ข้อความ
- **[ยังไม่ยืนยัน]** เครือข่าย รฟท. อาจปิดพอร์ต 7844 หรือบล็อกบริการ tunnel ต้องลองจริง และควรถามฝ่าย IT ของ รฟท. ว่านโยบายอนุญาตให้ใช้ไหม ถ้าใช้เน็ตบ้านหรือ hotspot มือถือ น่าจะผ่านทั้งสองแบบ
- ทุกทางเลือกยังต้องให้เครื่องกานเปิดอยู่ (ดูข้อ 1.3)

**คำแนะนำ**: ใช้ **ngrok Free** สำหรับเดโม เพราะ URL คงที่ (ตั้ง webhook URL ใน Console ครั้งเดียว) ไม่ต้องซื้อโดเมน ใช้พอร์ต 443 ซึ่งผ่านไฟร์วอลล์องค์กรได้ง่ายกว่า 7844 และโควตาเหลือเฟือ ส่วน Cloudflare Quick Tunnel ใช้ทดลองครั้งแรกแบบไม่ต้องสมัครอะไรได้ ถ้าเดโมไปต่อเป็นระบบใช้จริง ค่อยย้ายไป Cloudflare named tunnel บนโดเมนของหน่วยงาน หรือย้ายไปเซิร์ฟเวอร์ของ รฟท.

## 3. ค่าใช้จ่าย LINE Official Account ในไทย

- **[ยืนยันแล้ว]** แพ็กเกจไทย (ยังไม่รวม VAT 7%): ฟรี 0 บาท 300 ข้อความ/เดือน · เบสิก 1,280 บาท 15,000 ข้อความ (ข้อความเพิ่ม 0.10 บาท) · โปร 1,780 บาท 35,000 ข้อความ (ข้อความเพิ่ม 0.06 บาท) — https://lineforbusiness.com/th/service/line-oa-features/broadcast-message
- **[ยืนยันแล้ว]** วิธีส่งที่ **นับ** โควตา: push, multicast, broadcast, narrowcast · ที่ **ไม่นับ**: reply — https://developers.line.biz/en/docs/messaging-api/pricing/ (หน้านี้ลิงก์ไปหน้าราคาไทยข้างบน)
- **[ยืนยันแล้ว]** นับตามจำนวนคนที่ได้รับ ตัวอย่างในเอกสาร: push เข้าห้องที่มี 5 คน นับ 5 ข้อความ — แหล่งเดียวกัน ถ้ากลุ่มแขวงมี 30 คน push หนึ่งครั้งนับ 30 แพ็กเกจฟรีจะ push ได้ราว 10 ครั้งต่อเดือน
- **[อนุมาน]** **การรับ webhook ไม่มีค่าใช้จ่าย** เพราะหน้าราคานับเฉพาะวิธีส่ง ไม่พบประโยคที่เขียนว่า "รับฟรี" ตรงๆ
- **[ยืนยันแล้ว] ประกาศใหม่ในไทย**: ตั้งแต่ 1 ก.พ. 2570 Reply API ฟรี 25,000 ข้อความแรกต่อเดือน (สะสมไปเดือนถัดไปไม่ได้) ถ้าเกินต้องซื้อแพ็กเกจ Unlimited 5,000 บาท/เดือนผ่าน Agency Partner และ "จะต้องลงทะเบียนผ่าน Agency Partner ที่ LINE กำหนด" เพื่อย้ายบัญชีเข้า AGP (ไม่มีค่าย้าย) ส่วนรายชื่อ Agency จะประกาศภายหลัง — https://lineforbusiness.com/th/news/20261030 และ https://lineforbusiness.com/th/news/20261030-WJF
- **[ยังไม่ยืนยัน]** ประกาศไม่ได้บอกว่าบัญชีที่ไม่ลงทะเบียนจะใช้ Reply API ต่อได้ไหม ไม่ได้บอกวิธีนับ reply ในกลุ่ม และไม่ได้พูดถึงบัญชีที่แค่รับ webhook

สรุปสำหรับเดโม: ถ้าบอท **รับอย่างเดียว ไม่ตอบในกลุ่ม** ใช้แพ็กเกจฟรีได้และไม่โดนประกาศ Reply API **[อนุมาน]** ถ้าจะให้บอทตอบว่า "รับแล้ว" ให้ใช้ reply ไม่ใช่ push แต่ต้องติดตามประกาศ AGP ก่อน ก.พ. 2570 และการตอบทุกข้อความจะรบกวนกลุ่ม แนะนำให้แจ้งผลผ่านหน้าเว็บแทน

## 4. บัญชีที่ต้องใช้ และใครเปิดได้

- **[ยืนยันแล้ว]** ลำดับปัจจุบัน: (1) สมัคร Business ID ด้วยบัญชี LINE หรืออีเมล → (2) กรอกแบบฟอร์มสร้าง LINE Official Account → (3) เปิด Messaging API ใน LINE Official Account Manager แล้วเลือก provider → (4) เข้า LINE Developers Console ด้วยบัญชีเดียวกันเพื่อดู channel — https://developers.line.biz/en/docs/messaging-api/getting-started/
- **[ยืนยันแล้ว]** ตั้งแต่ 4 ก.ย. 2567 "It's no longer possible to create Messaging API channels directly from the LINE Developers Console" — แหล่งเดียวกัน
- **[ยืนยันแล้ว]** provider ที่ผูกกับบัญชีทางการแล้ว **เปลี่ยนหรือถอดไม่ได้** และถ้าเลือก provider เดิม ผู้ใช้ต้องมีสิทธิ์ Admin ของ provider นั้น — แหล่งเดียวกัน ควรตั้ง provider เป็นชื่อหน่วยงาน (เช่น แขวง สสญ.ขอ.) ไม่ใช่ชื่อคน
- **[ยืนยันแล้ว]** channel secret อยู่ในแท็บ Basic settings ใช้ตรวจลายเซ็น — https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/
- **[ยืนยันแล้ว]** channel access token ใช้เรียก Messaging API (เช่น ดึงโปรไฟล์ ดึงรูป) แนะนำแบบ v2.1 ที่กำหนดวันหมดอายุเองได้ — https://developers.line.biz/en/docs/messaging-api/building-bot/
- **[ยืนยันแล้ว]** เอกสารไม่ได้กำหนดคุณสมบัติผู้เปิดบัญชี ใครมีบัญชี LINE หรืออีเมลก็สมัครได้ — https://developers.line.biz/en/docs/messaging-api/getting-started/ ส่วนบัญชีรับรอง (verified) คือบัญชีที่ "ผ่านการรับรองและได้ผ่านการยืนยันตัวตนกับทาง LINE แล้ว" — https://lineforbusiness.com/th/service/line-oa-features **[ยังไม่ยืนยัน]** เอกสารที่ต้องใช้ขอบัญชีรับรอง ซึ่งเดโมไม่จำเป็นต้องใช้ (ดูข้อ 1.4)
- **[ยืนยันแล้ว]** ข้อกำหนด API ของบัญชีทางการ (ไทย) ห้ามให้คนอื่นนอกจากผู้ดูแลที่กำหนดใช้ ID หรือเข้าเครื่องมือพัฒนา เว้นแต่ได้รับความยินยอมเป็นลายลักษณ์อักษร (ข้อ 4(4)) — https://terms2.line.me/official_account_api_terms_th?lang=th

สิ่งที่ต้องเก็บเป็นความลับบนเครื่องกาน: channel secret และ channel access token (ใส่ไฟล์ตั้งค่า เช่น `.env` ห้าม commit) ส่วน token ของ ngrok หรือ Cloudflare ก็เช่นกัน

## 5. ความเป็นส่วนตัวและนโยบาย

- **[ยืนยันแล้ว]** LINE User Data Policy นิยาม LINE User Information ว่ารวม "messages from users sent to a Developer's Official Account" (ข้อ 1.2) และชื่อโปรไฟล์และรูป (ข้อ 1.1) ข้อความในกลุ่มที่บอทรับจึงอยู่ใต้นโยบายนี้ — https://terms2.line.me/LINE_Developers_user_data_policy?lang=en
- **[ยืนยันแล้ว]** ข้อผูกพันหลักของนโยบายนี้:
  - ถ้าเก็บข้อมูลนานเกิน 24 ชั่วโมง ต้องแจ้งผู้ใช้ (ข้อ 3.2.3)
  - ต้องมีนโยบายความเป็นส่วนตัวที่เปิดดูได้ตลอด (ข้อ 2.2, 2.4)
  - ต้องระบุวัตถุประสงค์ เก็บเท่าที่จำเป็น และไม่ใช้นอกวัตถุประสงค์ (ข้อ 2.3.2, 3.2.1, 3.2.4)
  - ห้ามขาย และห้ามเปิดเผยต่อบุคคลที่สาม ยกเว้นกรณีที่กำหนด (ข้อ 3.2.6, 3.4)
  - ต้องป้องกันการเข้าถึงโดยไม่ได้รับอนุญาต และแจ้ง LINE เมื่อเกิดเหตุด้านความปลอดภัย (ข้อ 3.1, 4.5)
  - ต้องลบข้อมูลเมื่อเลิกให้บริการ (ข้อ 3.5.2) และรับคำขอเข้าถึง แก้ไข ลบ ของผู้ใช้ (ข้อ 3.5.3)
- **[ยังไม่ยืนยัน]** ข้อ 3.2.3 ยังบอกว่า "Friend and Group information must not be stored for more than 24 hours" แต่นโยบายไม่ได้นิยามคำนี้ น่าจะหมายถึงรายชื่อเพื่อนหรือรายชื่อกลุ่มที่ได้ผ่าน API ไม่ใช่เนื้อหาข้อความ ถ้าเก็บรายชื่อสมาชิกกลุ่มถาวร ควรถาม LINE หรือนักกฎหมาย
- **[ยืนยันแล้ว]** ข้อกำหนด API ของบัญชีทางการ (ไทย, ฉบับแก้ไข 26 พ.ย. 2567): ต้องได้ความยินยอมของผู้ใช้และใช้ข้อมูลเท่าที่จำเป็น (ข้อ 5(4)(2)) · ต้องมีนโยบายความเป็นส่วนตัวให้ผู้ใช้เข้าถึงได้ · ห้ามส่งต่อข้อมูลให้บุคคลที่สามนอกจากผู้บริหารจัดการ (ข้อ 5(5)(6)) · ข้อมูลรั่วต้องแจ้งบริษัทเป็นลายลักษณ์อักษรทันที (ข้อ 5(7)) · เลิกใช้แล้วต้องทำลายข้อมูล (ข้อ 9) · LINE ระงับบริการได้ถ้าเก็บข้อมูลไม่ถูกต้อง (ข้อ 7(3)(6)) — https://terms2.line.me/official_account_api_terms_th?lang=th
- **[ยืนยันแล้ว]** รายการข้อกำหนดทั้งหมด (Terms of Use, API Terms, User Data Policy, Guidelines) — https://developers.line.biz/en/terms-and-policies/ (Guidelines มีเฉพาะภาษาญี่ปุ่น ยังไม่ได้อ่าน)
- **[ยังไม่ยืนยัน]** ไม่ได้ค้น พ.ร.บ.คุ้มครองข้อมูลส่วนบุคคล พ.ศ. 2562 (PDPA) และระเบียบภายในของ รฟท. จากแหล่งทางการ

คำตอบว่า "ต้องแจ้งสมาชิกไหม": **ต้องแจ้ง** เพราะเดโมเก็บข้อความนานเกิน 24 ชั่วโมง (ข้อ 3.2.3) และข้อกำหนดไทยต้องการความยินยอมกับนโยบายความเป็นส่วนตัว ข้อเสนอขั้นต่ำ:
1. ขออนุญาตหัวหน้าแขวงก่อนเชิญบอท
2. ประกาศในกลุ่มและปักหมุดข้อความว่าบอทอ่านทุกข้อความเพื่ออะไร เก็บที่ไหน ใครเห็น เก็บนานเท่าไร
3. เขียนนโยบายความเป็นส่วนตัวสั้นๆ ให้กดเปิดได้
4. เก็บเฉพาะที่ใช้ (ข้อความ เวลา userId ชื่อที่แสดง) และลบข้อความที่ถูก unsend
5. ไม่ส่งข้อมูลให้บริการภายนอกนอกจากที่จำเป็น

## สิ่งที่ต้องทดลองจริงก่อนตัดสินใจ

1. สร้างกลุ่มทดสอบ เชิญบอท ส่งข้อความแบบไม่ mention แล้วดูว่า webhook มาครบไหม
2. ดูว่าข้อความจากสมาชิกแต่ละคนมี `userId` ไหม โดยเฉพาะคนที่ใช้ LINE บน PC
3. ลอง ngrok (และ Cloudflare 7844) จากเครือข่าย รฟท. และจากเน็ตบ้าน
4. ลองปิดเครื่องกานระหว่างส่งข้อความ (เปิด Webhook redelivery ไว้) แล้วดูว่าได้ event คืนไหม
5. บันทึกประวัติแชทกลุ่มเป็น .txt แล้วดูรูปแบบไฟล์ เพื่อใช้เติมข้อความย้อนหลัง
