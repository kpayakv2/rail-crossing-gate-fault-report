# ปรับปรุงหน้าเว็บรายงานเครื่องกั้นถนนชำรุด

ภาพร่างหน้าเว็บ 5 หน้า และความต้องการสำหรับทีมพัฒนา จากการประชุมปรับปรุงระบบ 9 พ.ย. 2569
จัดทำโดย กาน (พยัคฆ์ อ่อนสระน้อย) แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น

## ลิงก์
- ภาพร่าง (Claude Design): https://claude.ai/artifact/PXrx3RXyiuHtAhKwXwRQvj
- ข้อเสนอปรับปรุงระบบ (Claude Docs): https://claude.ai/artifact/H5RheWD4uRLpCdip9U1rjY
- บันทึกการประชุม 9 พ.ย. 2569 (Claude Docs): https://claude.ai/artifact/Uian4iaynhftBfuDt9NPGm

## โครงสร้าง
```
CLAUDE.md              บริบทสำหรับ Claude Code
CONTEXT.md             คำศัพท์
docs/requirements.md   ความต้องการหน้าเว็บ 5 หน้า + ค่าในช่องเลือก
docs/plan.md           สถานะ การตัดสินใจ งานค้าง
design/claude-design/  ไฟล์ภาพร่าง .dc.html 5 หน้า + canvas.json (สำเนา 25 พ.ย. 69)
design/assets/         ภาพแผนที่ที่ใช้ในภาพร่าง
data/source/           ข้อมูลต้นทาง: Excel เครื่องกั้น, เขตรับผิดชอบ, แบบรายงาน 151, แผนที่ รฟท., รายงาน LINE, ถอดความประชุม
data/seed.json         ตัวเลขตั้งต้น พิกัดเครื่องกั้นที่ชำรุด และตารางรูป /_blob/
tools/map/             สคริปต์ทำภาพแผนที่
```

## เริ่มทำต่อใน Claude Code
1. ซิงก์โฟลเดอร์นี้ลงเครื่อง (Google Drive for desktop) หรือดาวน์โหลดทั้งโฟลเดอร์
2. เปิดเทอร์มินัลในโฟลเดอร์ แล้วสร้าง git ครั้งแรก
   ```
   git init && git add . && git commit -m "เริ่ม repo ภาพร่างเครื่องกั้นถนนชำรุด"
   ```
3. รัน `claude` ในโฟลเดอร์นี้ — Claude Code จะอ่าน `CLAUDE.md` เอง
4. เริ่มจากงานค้างใน `docs/plan.md`
