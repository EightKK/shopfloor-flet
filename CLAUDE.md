# CLAUDE.md

Prototype shop-floor tracking app (lot labels / process results / inventory / traceability), built with **Flet 1.1.4** and exported as a **fully static site**: Python runs in the browser on Pyodide, the DB is **PGlite** (PostgreSQL in WASM) persisted in IndexedDB. No server, and nothing is fetched from a CDN at run time — Pyodide, PGlite and fonts are bundled. UI text, docs and code comments are in Japanese; identifiers follow a romanized-Japanese naming convention (e.g. `T_LOT`, `M_HINMOKU`, `GENPINHYO_NO`).

## Docs (read the relevant one before changing that area)

- `docs/ARCHITECTURE.md` — layers, DB contract and value types, schema/migration, known limitations, Flet static-export constraints and workarounds (§9)
- `docs/UI_GUIDELINES.md` — screen module shape, visual rules, how guidance is shown
- `docs/DEVELOPMENT.md` — build, test, browser checks, regenerating generated files
- `docs/DATA_MODEL.md` / `docs/DIAGRAMS.md` — source of truth for tables/columns and for diagrams
- `docs/DESIGN_NOTES.md` — numbered business-logic decisions not in the original spec (code cites them as `DESIGN_NOTES 43`)

## Commands

Use Python 3.13 with `flet[all]==1.1.4`; on Windows that is `.venv\Scripts\python.exe` (created by `start.bat`), always with `PYTHONUTF8=1`. Node.js 22 and `npm ci` are required for tests.

```bash
tools/fetch_vendor.sh                       # once: fetch pinned build inputs into vendor/ and node_modules/
python tools/build_web.py                   # build src/ -> dist/  (--base-url /sub/ for sub-path hosting)
python -m http.server -d dist 8000          # serve locally (file:// does not work)
python -m pytest                            # all tests (~1 min; PGlite runs in a Node child process)
python -m pytest tests/test_a_flow.py::test_full_flow_1802   # single test
python tools/check_web.py e2e|shots|safety|narrow --width 960 --height 768|timing|ticker|torikeshi   # headless Chrome checks (needs playwright; e2e ~6 min)
```

## Architecture

One-way dependency: **UI → services → `Database` contract**.

- `src/genpin/db/` — `base.py` defines `Database` (`query` / `execute` / `exec_script` / `transaction`) and `BaseDatabase` (lock serialization, SAVEPOINT nesting, type conversion). Two implementations on the same engine: `browser.py` + `pglite_bridge.mjs` (browser) and `node_bridge.py` + `tools/pglite_bridge.mjs` (tests, with snapshot/restore). A new implementation subclasses `BaseDatabase` and writes only the three `_raw_*` methods.
- `src/genpin/schema/` — `schema.sql` and `seed.sql` are generated. `codes.py` is the single definition of code values (CHECK constraints and `M_CODE` derive from it). `seed.py` is the source of the sample data.
- `src/genpin/services/` — business logic: async, UI-independent, **standard library only** (must run in Pyodide). Services set `TOUROKU_SHORI`/`KOUSHIN_SHORI` (e.g. `KOUTEI_JISSEKI.KAISHI`); screens pass only the user code. Business errors are `errors.GyoumuError` (`code`, `message`, `level` = ERROR/WARN); message texts live in `errors.MESSAGES`. `_common.py` is internal.
- `src/genpin/ui/` — `src/main.py` only calls `ft.run(main)`; `ui/app.py` opens the DB, runs `migrate.ensure_schema`, and builds the shell with hash routing. One module per screen in `ui/screens/` exposing `ROUTE`, `TITLE`, `GROUP`, `ORDER`, `ICON`, `async def build(ctx, params)`; register it in `screens/__init__.py` `SCREEN_MODULES`. `AppContext` (`ui/context.py`) carries `db`, `user`, `navigate`, `notify`, `demo_mode`.
- `src/genpin/docs_data/` + `assets/docs/` — content of the in-app design viewer; table definitions and diagrams are generated.

## Database conventions

- Parameters are `$1, $2…`. Pass arrays as `'{1,2}'` via `services/_common.int_array` and cast with `$1::bigint[]`.
- Identifiers are unquoted, so result keys are **lowercase** column names.
- NUMERIC comes back as `Decimal` — never use float for quantities. Timestamps are UTC ISO strings; dates are `'YYYY-MM-DD'`.
- Every table has the 7 common columns (`TOUROKUSHA` … `SAKUJO_FLG`), a BIGINT IDENTITY primary key, and uniqueness via partial unique indexes on `SAKUJO_FLG = 0`.
- DB errors are raised as `DatabaseError` with `sqlstate`.

## Rules

- **Never write SQL in screens.** Add a query to services instead, regenerate `docs/SERVICE_API.md` (`tools/gen_service_api.py`), and add at least one test.
- **Never hand-edit generated files** (`schema.sql`, `seed.sql`, `docs_data/tables.py`, `docs_data/diagrams.py`, `docs_data/bpmn_data.py`, `assets/docs/**/*.svg`, `docs/SERVICE_API.md`). Edit the source and regenerate — see `docs/DEVELOPMENT.md` §5. Tests fail if generated files drift from their sources.
- **Schema change**: edit `docs/DATA_MODEL.md`, then run `gen_ddl.py` → `gen_seed_sql.py` → `gen_docs_data.py` → `gen_docs_diagrams.py`. Place any new table on an ER diagram grid in `docs/DIAGRAMS.md` (generation stops otherwise), and add an entry to `UPGRADES` in `src/genpin/db/migrate.py` for existing browser databases.
- **Changing `seed.py` or a service** that affects sample history: rerun `tools/gen_seed_sql.py`.
- **New or changed business-logic decision**: append a new number to `docs/DESIGN_NOTES.md`. Never renumber existing entries.
- **Adding a screen or changing a workflow**: also update `src/genpin/ui/guide.py` (the "使い方" help and the home entry points) and `docs_data/functions.py` `SCREENS`.
- **Verify Flet APIs against the installed flet 1.1.4 source**, not memory.
- **Upgrading Flet**: the post-processing in `tools/build_web.py` and the event-handler safety net (wrapping `BaseControl._trigger_event` in `ui/components.py`) depend on Flet internals. Re-check both and run `tools/check_web.py safety`.
- **UI look**: follow `docs/UI_GUIDELINES.md` and use the constants in `ui/theme.py`. Light gray background + white cards, primary color `#0b6b73`, red = blocking error, orange = warning, no explanatory prose on screens, main buttons ~60px high, must not break at 960px width. Always shown, whatever the top-bar "案内" toggle says: the current state (badge), why a button is disabled (one line under it, `sub`), a one-line acknowledgement of an accepted action, and mandatory instructions about the physical goods (e.g. attach the new label). The toggle (off by default) only hides supplementary step hints: a single "next step" line (`C.next_step`) wrapped in `C.annai`.
- **UI themes**: `ui/theme.py` holds four themes — the constants are "標準", `T.SMARTHR` is "SmartHR風", `T.FIORI` is "SAP Fiori風", `T.SMARTCRAFT` is "SmartCraft風" (switched in 設定 → 見た目, saved in SharedPreferences). SmartHR風 changes colors/shapes only; SAP Fiori風 also sets `T.LAYOUT = "fiori"`, which changes the layout (shell bar, collapsible icon-rail side nav, page header with breadcrumbs, launchpad-style home, labeled filter bar). Components must read `T.XXX` at call time (never as default arguments or module-level copies); add new constants to all themes. Put shell-level layout differences in `app.Shell` and semantic components (e.g. `C.filter_bar`); per-screen Fiori floorplans (list + detail columns, object page header/sections/footer) go in an `if C.is_fiori():` branch built only from the Fiori components (`C.fiori_page`, `C.fcl`, `C.list_column`, `C.select_list`, `C.object_page`, `C.object_header`, `C.obj_section`, `C.footer_bar`, `C.empty_page`, `C.filter_field`, … — listed under "SAP Fiori の型" in `ui/components.py`; don't re-create them inside screens), sharing data/logic with the standard path and leaving that path untouched; such screens set `FIORI_SURFACE = True`. SmartCraft風 sets `T.LAYOUT = "smartcraft"`: centered-title blue header, a drawer menu ordered by stage (`screens/__init__.py` `STAGES`: 指示/実績/進捗/分析) instead of a left nav, a state-card home, and — the one exception to the terminal rule — its own 工程実績入力 layout (summary band, work card with the slanted big button right below it — not at the band's right edge, where it was mistaken for the top-bar icons). Branch with `if C.is_smartcraft():` using only the "SmartCraft の型" components (`C.sc_band`, `C.slant_button`, `C.state_card`, `C.shiji_card`, `C.kv_row`, `C.guide_band`, `C.float_field`) and keep the standard path's control keys. `tests/test_ui_screens.py` builds every screen in every theme. Terminal screens keep their layout in every theme (except 工程実績入力 in SmartCraft風). For designing, implementing or reviewing screens use the `enterprise-ui-patterns` skill (`.claude/skills/enterprise-ui-patterns/`); its canonical docs are `docs/ui-patterns/` (screen patterns P01–P13, components C01–C25, copy rules, anti-patterns A01–A82, styles S1–S6 — SmartHR風 ≈ S3, SAP Fiori風 ≈ S2, SmartCraft風 ≈ S6). Repo rules above win over the skill's guidance.

## Gotchas

- `print` inside Pyodide is invisible. Log with `genpin.ui.context.log` (browser console lines prefixed `[GENPIN]`). The `check_web.py` scenarios wait for these lines.
- SVG text must use `font-family="NotoSansJP"`; `<marker>` is not rendered (draw arrowheads as paths/polygons).
- Rendering is a Flutter canvas, so DOM selectors don't work. Browser checks enable semantics and locate widgets by their visible text (see `tools/check_web.py`).
- Tests share one session DB and restore snapshot `"base"` before each test (`tests/conftest.py`). Pin time with `genpin.db.base.set_clock`. Use `assert_balances` to check that cumulative stock movements equal current quantities.
