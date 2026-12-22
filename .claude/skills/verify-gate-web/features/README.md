# Gate fault web verification map

The maintained source for verifying what users see and do in the gate fault web app. Read this index, then follow the matching feature file as the recipe.

## Baseline preconditions

- A run started with `verify_gate.py launch --four-khaengs`, and `verify_gate.py doctor` reports `[OK]`.
- The browser pane is on the run URL (`http://127.0.0.1:8020` or the port `launch` printed), never port 8000.
- Seed state: Khon Kaen registry, optional draft registries when `--four-khaengs` is used, synthetic open faults in Khon Kaen, and pending proposals. Registry totals are documented with their source files in `../SKILL.md`.
- The test password comes from the file `verify_gate.py creds` prints.

## Driving conventions

- Start each recipe signed in as the account it names. Sign out with button `ออกจากระบบ` before switching accounts.
- Prefer accessible names and the ids listed in each file. Run `find` again after every click or fill, because the page re-renders.
- Use `VERIFY-` prefixes for telegram numbers and `ทดสอบ verify-gate-web` as the recorder name, so test rows are easy to find.
- Pick gates for a new fault with `db` (see report-fault.md). A gate with an open fault cannot take a second one.

## Proof and skip reporting

- UI proof: the success banner text, a screenshot copied into `evidence\`, plus a second view (`db` row and an `api` read as another account).
- Mutation proof: before-and-after counts saved with `--save`.
- Report an entry point you could not reach with the command tried and the missing precondition. Do not report it as verified through another path.

## Feature entry contract

Each feature file has an H1 and one paragraph, then exactly these H2s in order: `Sub-features`, `How to get to it (user POV)`, `Driving it with the browser pane + verify_gate.py`, `Gotchas`.

## Features

- [Sign in and roles](./login.md): sign in, wrong password, anonymous API refused, what each role sees. **Proven end to end.**
- [Report a fault](./report-fault.md): open a new fault from the registry list, one open fault per gate. **Proven end to end.**
- [Update and close a fault](./close-fault.md): record progress and close a fault in the `งานค้าง` tab. **Proven end to end.**
- [Gate registry page](./gate-registry.md): search/select and edit tested; report-from-gate and retired-gate reactivation remain untested.
- [LINE proposals on the khaeng page](./line-proposals.md): sample parse, single confirm, and dismiss tested; daily confirmation, batch actions, and proposal editing remain untested.
