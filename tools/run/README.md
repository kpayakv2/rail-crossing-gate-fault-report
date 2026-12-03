# สคริปต์รันบริการเครื่องกั้นถนน (Issue #23)

สคริปต์ในโฟลเดอร์นี้ควบคุมทั้งเว็บเซิร์ฟเวอร์ ([`../server.py`](../server.py)) และ Cloudflare Tunnel (`cloudflared`) **โดยไม่ใส่รหัสลับหรือ token ในรีโป**

## แหล่งอ่านค่าลับอัตโนมัติ (ตามลำดับความสำคัญ)

1. Environment variable (`LINE_CHANNEL_SECRET`, `TUNNEL_TOKEN`, `GATE_INTERNAL_SECRET`)
2. `C:\gate-data\secrets\.env` (เช่น `GATE_INTERNAL_SECRET`, `LINE_CHANNEL_SECRET`, `TUNNEL_TOKEN`)
3. ไฟล์ชื่อตรงตัวใน `C:\gate-data\secrets\<ชื่อ>`
4. โฟลเดอร์ Vault ของ OpenBot บนเครื่อง (`%APPDATA%\OpenBot\agent-api-keys\.vault\*\LINE_CHANNEL_SECRET` และ `CLOUDFLARE_TUNNEL_TOKEN_GATE`)

## คำสั่งใช้งาน

```powershell
$env:PYTHONIOENCODING = "utf-8"

# เปิดบริการแบบเบื้องหลัง (ไม่มีหน้าต่างจอดำ และรีสตาร์ตอัตโนมัติถ้าหลุด)
python tools/run/gate_supervisor.py start

# ตรวจสถานะ PID และทดสอบ HTTP 127.0.0.1:8000
python tools/run/gate_supervisor.py status

# รีสตาร์ตหลังแก้โค้ด
python tools/run/gate_supervisor.py restart

# หยุดทั้ง supervisor, server และ cloudflared
python tools/run/gate_supervisor.py stop
```

- ไฟล์ log และสถานะจะอยู่ที่ `C:\gate-data\logs\` (`supervisor.log`, `server.log`, `cloudflared.log`, `supervisor.json`)

## เปิดอัตโนมัติพร้อม Windows

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/run/install_windows_startup.py
```

- สร้าง `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\start-gate-services.cmd` (ASCII ล้วน) เรียก `C:\gate-data\run-gate-startup.py`
- เมื่อเข้า Windows สคริปต์จะรอให้ Google Drive (`G:`) เมานต์เสร็จ (สูงสุด 5 นาที) แล้วสั่ง `gate_supervisor.py start` ให้อัตโนมัติ
- ตรวจสถานะติดตั้ง: `python tools/run/install_windows_startup.py --status`
- ถอนการติดตั้ง: `python tools/run/install_windows_startup.py --uninstall`
