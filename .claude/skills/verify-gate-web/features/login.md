# Sign in and roles

Users pick an account from a list, enter its password, and land on `1. ภาพรวมทั้งประเทศ`. What they can do depends on the role. A khaeng account edits its own khaeng, `hq` views only, and `superuser` edits every khaeng. The API refuses data to anyone not signed in.

## Sub-features

- `login-ok` signs in and loads the overview.
- `login-bad` rejects a wrong password with a red banner.
- `login-anon` returns 401 from `/api/bootstrap` without a session.
- `login-roles` hides tabs 4 and 5 for `hq`, and shows them for khaeng accounts and `superuser`.
- `logout` returns to the sign-in page.

## How to get to it (user POV)

- Open the site URL. Without a session the page shows heading `เข้าสู่ระบบ`.
- Header button `ออกจากระบบ` signs out.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- A fresh run. The password is in the file `verify_gate.py creds` prints.

- **Anonymous API.** Run `verify_gate.py api GET api/bootstrap --expect 401 --save login-anon`.
- **Open.** Navigate the pane to the run URL. Expect heading `เข้าสู่ระบบ`, combobox `สสญ.ขอ. (ขอนแก่น) (khonkaen)` (the account list), textbox `รหัสผ่าน *`.
- **Wrong password.** `form_input` the password = `wrong`, then click button `เข้าสู่ระบบ`. Expect a red banner. The API returns `401 ชื่อบัญชีหรือรหัสผ่านไม่ถูกต้อง` (`verify_gate.py api POST api/auth/login --json "{\"username\":\"khonkaen\",\"password\":\"wrong\"}"`).
- **Sign in.** Select the account in the combobox (`form_input` with the option value, such as `hq`), fill the real test password, and click `เข้าสู่ระบบ`. The tab title becomes `ภาพรวมทั้งประเทศ · ...`, and nav buttons appear in `#mainNav`.
- **Roles.** As `khonkaen`, nav has `4. แจ้งเหตุขัดข้อง` and `5. งานค้าง` (with a badge). As `hq`, nav has neither, and it lists `4. สถาปัตยกรรม & ปีใหม่ 2570` instead.
- **Proof.** Run `read_page` with `filter: interactive` and save the nav list text per role, plus a screenshot per role.

## Gotchas

- Fill the password with `form_input`. The form keeps it in app state, and a re-render after selecting the account can clear a value typed before the selection. Select the account first.
- Sessions are cookies on the pane's browser profile. Switching accounts needs `ออกจากระบบ` first.
- With `--four-khaengs`, overview totals match go-live (567 active gates). Without it, only Khon Kaen has gates.
