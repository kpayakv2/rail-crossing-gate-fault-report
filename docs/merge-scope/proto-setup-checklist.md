# เช็กลิสต์เปิดใช้โปรโตไทป์ LINE OA ทดสอบ → ฐานอยุธยา → Google Sheet

ตอนนี้ฝั่งโค้ดและหน้าทดสอบในเครื่องพร้อมแล้ว (ทดลองกดเล่นในเครื่องได้ทันทีที่ `http://127.0.0.1:8000/proto`)

ถ้าจะต่อกับ **LINE OA ทดสอบ** และ **Google Sheet ทดสอบ** จริง ๆ ให้ทำตาม 5 ขั้นนี้ครับ:

1. **สร้าง LINE OA ทดสอบ (Messaging API)** ใน [LINE Developers Console](https://developers.line.biz/console/)
   - สร้าง Channel ใหม่ (แยกจากตัวจริง)
   - คัดลอก **Channel secret** (หน้า Basic settings) และ **Channel access token** (หน้า Messaging API → Issue)
2. **Google Sheet ทดสอบ + ตัวรับตะกร้า Apps Script (วางและ Deploy ให้แล้ว via clasp)**
   - ชีตทดสอบ: ลิงก์ชีตอยู่ในเครื่องกานเท่านั้น (`parentId` ใน `docs/merge-scope/proto-appscript/.clasp.json` ซึ่งไม่ขึ้นรีโป) (มีแท็บ `ตะกร้าส่งแอปแขวง` 29 คอลัมน์เดิม + `RepairText` คอลัมน์ที่ 30 (ตัวรับเติมหัวคอลัมน์ที่ขาดให้เองเมื่อ `clasp push` โค้ดใหม่) และแท็บ `BarrierPoints_ตัวอย่าง` ครบแล้ว)
   - Apps Script ที่ผูกไว้: เปิดจากชีตทดสอบ → ส่วนขยาย → Apps Script (หรือ `scriptId` ใน `.clasp.json` ในเครื่อง) (โค้ดจาก `docs/merge-scope/proto-appscript/` ถูก `clasp push` และ `clasp deploy @1` แล้ว)
   - **เหลือแค่กดอนุญาตสิทธิ์ครั้งแรก 1 ครั้ง:** เปิด Apps Script ของชีตทดสอบ → กด **เรียกใช้ (Run)** ที่ `doPost` → **ตรวจสอบสิทธิ์** → เลือกบัญชี Google ของกาน → **ขั้นสูง** → **ไปที่ ...** → **อนุญาต**
   - Web app URL (`PROTO_GSHEET_WEBHOOK_URL`) ถูกบันทึกไว้ใน `C:\gate-data\secrets\.env` เรียบร้อยแล้ว (ไม่ใส่ URL ไว้ในรีโป เพราะรีโปเป็นสาธารณะและ URL นี้เขียนลงชีตได้)
3. **ใส่ค่าเชื่อม LINE OA ทดสอบลงใน `C:\gate-data\secrets\.env`** (`PROTO_GSHEET_WEBHOOK_URL` ใส่ไว้ให้แล้ว)
   ```env
   LINE_PROTO_CHANNEL_SECRET=ใส่_Channel_secret_ของบอตทดสอบ
   LINE_PROTO_CHANNEL_ACCESS_TOKEN=ใส่_Channel_access_token_ของบอตทดสอบ
   ```
4. **รีสตาร์ตบริการบนเครื่อง**
   ```powershell
   python tools/run/gate_supervisor.py restart
   ```
5. **ผูก Webhook บน LINE Developers Console**
   - หน้า Messaging API → Webhook URL ใส่ `https://gate.smilesboo.com/webhook/line?proto=1` *(ใช้เส้นทาง `/webhook/line` ที่เปิดผ่าน Cloudflare Access ไว้แล้ว พร้อม `?proto=1` เพื่อแยกเข้าฐานทดสอบอยุธยา)* → กด **Verify** → เปิด **Use webhook**
   - เปิด **Allow bot to join group chats** แล้วเชิญบอตเข้ากลุ่ม LINE ทดสอบ
6. **ปุ่ม "ดูในเว็บ" ในการ์ดสรุป (ไม่บังคับ)**: การ์ด Flex ตอนรายงานครบจะมีปุ่มลิงก์ไป `/proto/m/<เลข>-<รหัสลงนาม>` ซึ่งเปิดดูผลของข้อความนั้นข้อความเดียวได้โดยไม่ต้องล็อกอิน
   - ใส่ `GATE_PUBLIC_BASE_URL=https://gate.smilesboo.com` ใน `C:\gate-data\secrets\.env` แล้วรีสตาร์ต (ไม่ใส่ = การ์ดไม่มีปุ่ม)
   - กุญแจลงนามสร้างเองครั้งแรกที่ `C:\gate-data\proto\view_link.key` (หรือกำหนดเองด้วย `PROTO_VIEW_LINK_SECRET`) ลบไฟล์นี้ = ลิงก์เก่าทั้งหมดใช้ไม่ได้
   - Cloudflare Zero Trust → Access → Applications: เพิ่มแอป Self-hosted โดเมน `gate.smilesboo.com` พาธ `proto/m/*` นโยบาย **Bypass** (Everyone) ไม่อย่างนั้นคนในกลุ่มจะเจอหน้าล็อกอินของ Cloudflare ก่อน

*(เมื่อได้ไฟล์รายชื่อจริง 24 เครื่องของอยุธยาที่มี `PointID` แล้ว รันคำสั่งนี้เพื่อเปลี่ยนแทนทะเบียนร่างได้เลย:)*
```powershell
python tools/build_ayutthaya_proto.py --import-real <พาธไฟล์.jsonหรือ.csv> --init-db C:\gate-data\proto\ayutthaya_proto.db
```
