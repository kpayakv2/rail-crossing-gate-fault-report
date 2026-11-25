# เครื่องมือทำภาพแผนที่สำหรับภาพร่าง

## render_basemaps.py — แผนที่พื้น (ประเทศ, ขอนแก่น, ซูมรายเครื่องกั้น)
ต้องมี shapefile Natural Earth 10m ในโฟลเดอร์เดียวกัน (ไม่เก็บใน repo เพราะใหญ่ ~73 MB):
`ne_10m_admin_0_countries`, `ne_10m_admin_1_states_provinces_lines`, `ne_10m_railroads`
ดาวน์โหลดจาก https://github.com/nvkelso/natural-earth-vector (โฟลเดอร์ `10m_cultural`)

```
pip install pyshp matplotlib
cd tools/map && python render_basemaps.py   # ได้ th.png kk.png g0..g5.png
```
พิกัดเครื่องกั้นที่ใช้ทำ g0–g5 อยู่ในสคริปต์และใน `data/seed.json`

## zones_overlay.py — ระบายสีเขตรับผิดชอบของแขวงบนแผนที่ รฟท.
- ใช้ `zone.jpg` = สำเนาของ `data/source/แผนที่รถไฟ-รฟท-S__1301520387.jpg`
- จับพิกัดภาพด้วย affine (least squares) จากจุดอ้างอิง 10 เมือง แล้ว buffer เส้นทางของแต่ละแขวงด้วย shapely
- ได้ `zones_map.jpg` และ `zones.json` (ตำแหน่งป้ายชื่อแขวงเป็น % ของภาพ + สี)

```
pip install numpy pillow shapely
cp ../../data/source/แผนที่รถไฟ-รฟท-S__1301520387.jpg zone.jpg
python zones_overlay.py
```
เส้นทางของแต่ละแขวงในตัวแปร `Z` เป็นการประมาณจากชื่อสถานี ควรให้แต่ละแขวงตรวจ
