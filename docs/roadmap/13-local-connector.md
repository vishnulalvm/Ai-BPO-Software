# Phase 13: Local connector (Tally, local folders, on-premise ERP)

> Status: **Proposed** · Depends on: 08 · Estimated effort: 2 weeks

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
