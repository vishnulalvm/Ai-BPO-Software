# Phase 13: Local connector (Tally, local folders, on-premise ERP)

> Status: **Done** (the on-premise ERP adapter, the Windows service, signing and updates are left open; nothing has met a real Tally yet: see section 9) · Depends on: 08 · Estimated effort: 2 weeks

## 1. Goal

A small program installed in the customer's office connects Tally, shared folders and on-premise ERP to the cloud securely, without opening inbound firewall ports.

## 2. Requirements

**Functional**
- Pair with a company using a one-time code shown in the Integrations screen.
- **Tally Prime**: read ledgers, vouchers, stock items; post vouchers (purchase, sales, payment, journal) after approval.
- **Local folders**: watch folders for new files (trigger), upload them to the file pipeline, write output files.
- Report health (online/offline, Tally reachable, version).

**Non-functional**
- Outbound-only connection; reconnects automatically; works behind NAT/proxy.
- Queues commands when offline; idempotent posting (no duplicate vouchers).
- Signed auto-updates; runs as a Windows service (most Tally installs are Windows).
- Minimal footprint (< 100 MB RAM).

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Language | **Python** (shares models with backend) packaged with **PyInstaller** or **Nuitka**; Windows service via `pywin32`/NSSM. Alternative: Go for a smaller single binary |
| Transport | **WebSocket over TLS** (outbound) to a connector gateway, or gRPC bidirectional streaming |
| Tally API | Tally's **XML over HTTP** interface (default port 9000, enabled in Tally configuration); ODBC as read fallback |
| Folder watch | **watchdog** |
| Local queue | SQLite (durable outbox on the device) |
| Installer | Inno Setup / WiX (Windows), code-signed |

## 4. Architecture

```
Cloud: Connector Gateway (FastAPI WebSocket service)
   ├─ authenticates device token (issued at pairing, rotatable, revocable)
   ├─ routes commands from Temporal activities: request/response with correlation id + timeout
   └─ receives events (new file, health) → API → workflows
Device: opsdesk-connector
   ├─ ws client with exponential backoff + heartbeats
   ├─ adapters: TallyAdapter(XML), FolderAdapter(watchdog), ErpAdapter(ODBC/REST)
   └─ SQLite outbox for events and command results
```

- Temporal activity `call_local(company, adapter, command, payload)` → gateway → device; activity heartbeats while waiting; retries are safe because each command has an idempotency key the device records.
- Voucher posting: build Tally XML envelope from approved task fields; verify via Tally response (`CREATED`, `ERRORS`); store Tally voucher id on the task.

### Decision changes (made while building)

| Planned | Built | Why |
| --- | --- | --- |
| A connector gateway: a WebSocket service of its own | The office computer asks the API for work over HTTPS and the request stays open up to 25 seconds (`POST /connector/poll`). The commands wait in a table (`device_commands`) | One process less to run and deploy. Plain HTTPS passes every office proxy. A command waits a moment at most, because PostgreSQL `NOTIFY` wakes the open request |
| Temporal activity `call_local` | `Office.ask(company, adapter, command, payload, key)` (`modules/devices/service.py`), called by the agents' tools | The tools already run inside the step's activity. The API uses the same call for chat |
| Commands queue while the computer is offline | A step that needs the computer says that it is not reachable and that nothing was done; the task can be tried again. The computer keeps its answers until Opsdesk has them | A voucher posted hours after a person approved it, when nobody is looking, is worse than a step that says "try again" |
| Several devices and adapters enabled per device | One office computer per company. Pairing another takes the first one's place | Enough for the pilot. Branch offices are in section 8 |
| What a device may touch is set in the cloud | Tally's address, the company in Tally and the shared folders are set at the computer (`opsdesk-connector tally`, `folder add`). Opsdesk knows a folder's name, never its path | The office decides what leaves the office. A stolen Opsdesk sign-in cannot widen it |
| `watchdog` for folders | The folder is listed every 10 seconds; a file is sent when two looks in a row find it unchanged | No package to install on the office computer, and it works on network drives, where file events do not arrive |
| Upload through a presigned address | The connector sends the bytes to the API (`POST /connector/files`), which checks the file like any upload | The device has one address to reach and one credential |
| Third-party packages (`pywin32`, `watchdog`) | The standard library only. PyInstaller makes one file (about 10 MB) | It runs on other people's computers: less to keep patched |
| Idempotency by a key the device records | Three guards: the device's record, a mark in the voucher's narration that is looked for in Tally before posting, and Tally's own `REMOTEID`. Opsdesk also remembers what a step posted (`outside_writes`) | The record alone is lost with the computer's disk. Posting twice is the one mistake an accountant does not forgive |
| Tally voucher id stored on the task | The step's result names the voucher (type, number, date, amount, company) | That is what a person looks up in Tally |
| On-premise ERP adapter | Not built | No ERP is chosen. The command protocol takes another adapter without changes |
| Windows service, signed installer, updates by itself | Not built. GitHub Actions builds `opsdesk-connector.exe` when asked (`.github/workflows/connector.yml`); it is started by hand or by Task Scheduler | Needs a Windows machine and a code-signing certificate, which do not exist yet (section 7) |
| ODBC as a fallback for reading | Not built | Tally's XML answers every read this phase needs |

## 5. Implementation steps

1. Pairing flow: `POST /connectors/pairing-codes` (UI shows code), device exchanges code for device credentials.
2. Gateway service with auth, command routing, presence tracking.
3. Device app skeleton: config, ws client, outbox, health reporting.
4. Tally adapter: company list, ledger lookup, voucher create; fixtures from a Tally Educational/test install.
5. Folder adapter: watch, debounce, upload via presigned URL (Phase 11).
6. Packaging, Windows service, code signing, auto-update channel.
7. UI: pairing screen, device status, adapters enabled per device.

## 6. Testing and definition of done

- Adapter unit tests with recorded Tally XML responses.
- Integration test: fake device against gateway; command timeout and reconnect scenarios.
- Manual pilot on a Windows machine with Tally Prime: approved invoice posts as a purchase voucher once (re-try produces no duplicate).

## 7. Dependencies and prerequisites

- Windows test machine/VM with Tally Prime (educational mode is free for testing).
- Code-signing certificate for Windows distribution.

## 8. Scalability and extensions

- Additional adapters: Busy, Marg, SAP Business One, SQL databases.
- Multiple devices per company (branches) with routing rules.
- Local LLM-free preprocessing to reduce data sent to cloud for privacy-sensitive customers.

## 9. Outcome (as delivered)

### What exists

- **Tables** (migration `0014`): `devices`, `pairing_codes`, `device_commands`, all with row-level security. The migration also resets Tally and Local folders to "not connected" for every company: they were labels before.
- **API for people:** `GET /devices`, `POST /devices/pairing-code`, `DELETE /devices/{id}` (permission `integrations.manage` for the last two). `GET /integrations` has `way`: `account`, `computer` or nothing.
- **API for the computer** (`modules/devices/connector_router.py`, a bearer token from pairing): `POST /connector/pair`, `/connector/poll`, `/connector/commands/{id}/result`, `/connector/commands/{id}/file`, `/connector/files`.
- **Pairing:** a code like `K7QM-2XFD` works once, for 10 minutes. Only digests of the code and of the token are stored. Removing the computer in Opsdesk ends its token at once.
- **Opsdesk Connector** (`apps/connector`, package `opsdesk_connector`): `pair`, `tally`, `folder add|remove|list`, `status`, `run`, `unpair`. It keeps its settings, a SQLite record and a log in one folder (`C:\ProgramData\Opsdesk Connector` on Windows).
- **Tally** (`opsdesk_connector/tally.py`): reads companies, ledgers, stock items and vouchers, and posts Purchase, Sales, Payment, Receipt and Journal vouchers in accounting mode. Nothing typed in Opsdesk is put into a Tally formula: lists are read and filtered on the computer.
- **Agents' tools** (`runtime/books.py`, `runtime/office.py`): `find_ledgers`, `find_stock_items`, `find_vouchers`, `post_voucher`; `list_folder`, `fetch_folder_file`, `save_to_folder`. The two that change something are for tasks only and wait for approval while the agent's policy asks for a person.
- **Trigger:** a workflow that starts with "New file in folder" turns each new file in the named shared folder into a task, with the file attached. Files that were in the folder before start nothing.
- **Health:** the computer reports every 25 seconds at most. After 90 seconds of silence it reads offline, and Tally and Local folders read "Needs attention" with the reason.
- **Web app:** Settings → Integrations has an "Office computer" card: pair (a code and the command to type), online or offline, the company open in Tally, the shared folders, remove. Other windows follow.
- **Settings:** `OPSDESK_DEVICE_ONLINE_SECONDS`, `OPSDESK_DEVICE_POLL_SECONDS`, `OPSDESK_DEVICE_ANSWER_SECONDS`. On the computer: `OPSDESK_CONNECTOR_HOME`, `OPSDESK_CONNECTOR_SCAN_SECONDS`.
- **Tests:** 989 pytest tests of the API (98% coverage), 62 of the connector (93%), 280 Vitest tests, 24 Playwright tests. `just ci` passes locally. The end-to-end test runs the real connector against the API and a stand-in Tally: paired with the code from the screen, a PDF put in the folder becomes a task, and after approval one purchase voucher is in the books.

### Not verified

- **A real Tally.** Tally runs on Windows only and there is no Windows machine yet. The adapter is written from Tally's documentation and from other people's published captures, and tested against a stand-in built from the same sources. The definition of done's manual pilot (section 6) is still open. Points that rest on other people's measurements alone: the UTF-16 request encoding, that a `REMOTEID` posted twice overwrites instead of adding, how a company that is not open answers, and that the educational version takes only the 1st, 2nd and 31st of a month.
- **GST on a voucher.** Vouchers are posted as ledger entries (the tax ledgers are lines like any other). Whether Tally's GST reports pick them up without the invoice-mode tax fields has not been tried.
- **Windows.** The connector's tests ran on macOS and run on Linux in CI. The Windows build job has never run (nothing is pushed). The same PyInstaller command makes a working program on macOS.
- **Memory.** Not measured. The program is one Python process without third-party packages.
- **A real model with these tools.** No eval case uses the office computer.
- **Recorded Tally answers.** The plan asked for tests against recordings from a test install. There is none, so the fixtures are written by hand.

### Known limits

- **One computer per company,** and one company in Tally per computer.
- **A new file is seen within about 20 seconds** (looked for every 10 seconds, sent when it has stopped changing). A folder that an agent starts to wait on is watched from the computer's next request for work, up to 25 seconds later.
- **Subfolders are not looked into.** Files larger than 25 MB and kinds Opsdesk does not read are passed over, once, with a line in the computer's log.
- **`save_to_folder` writes text files** (CSV, TXT and the like), not PDFs or workbooks. It never overwrites a file it did not save itself.
- **Since Phase 30** the connector (version 0.2.0) also corrects and cancels a voucher Opsdesk posted (`correct_voucher`, `cancel_voucher`) and replaces or removes a file Opsdesk saved (`replace`, `remove`), each only while it is still as Opsdesk left it. A computer with an older connector must be updated for that. Tested against the pretend Tally only. See [30 — Flows](../next-implementation-docs/30-flows.md), section 3.
- **Vouchers:** no inventory lines, no cost centres, no bill-wise details beyond one reference, no foreign currency. A ledger must exist in Tally: Opsdesk creates none. Nothing was altered or deleted before Phase 30 (above).
- **"Not known" is possible.** If the computer took a posting up and did not answer in 150 seconds, the step says that it is not known whether the voucher exists and that it must not be tried another way. Trying the step again finds the voucher by its mark and posts nothing new.
- **The token is in a file** on the computer (readable by its owner only where the system supports it), not in the Windows credential store.
- **Not signed.** Windows warns before it runs the program the first time. No service: it must be started after a restart (Task Scheduler can do that).
