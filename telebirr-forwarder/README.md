# Telebirr SMS Forwarder & Offline Printer-Queue Spooler (Android)

A robust, enterprise-grade Android application built with **Kotlin**, **Jetpack Compose**, **Room Database**, and **WorkManager** that monitors and filters incoming SMS messages from **Telebirr**, extracts structured financial transaction data (English and Amharic), and forwards them reliably to any server or webhook address.

---

## 🎯 Architecture: The Printer Queue (Spooler) Model

This app is engineered to function exactly like an operating system's **printer spooler**:

```
 ┌─────────────────┐
 │ Incoming SMS    │ (Sender: "telebirr", "127")
 └────────┬────────┘
          ▼
 ┌─────────────────┐
 │ Telebirr Parser │ (Extracts Txn #, Amount, Payer, Balance, Date)
 └────────┬────────┘
          ▼
 ┌─────────────────────────┐
 │ Local Room Database     │ ◀─── Always writes to local disk FIRST
 │ (Printer Spooler Queue) │       Status: PENDING (FIFO queue)
 └────────┬────────────────┘
          │
          │ [Network Available?]
          ├─── NO ──▶ Retains messages in local storage safely.
          │           Paused until network connection is re-established.
          │
          ▼ YES
 ┌─────────────────────────┐
 │ WorkManager Dispatcher  │ ◀─── Triggered automatically upon network reconnect
 │ (FIFO Order Processing) │
 └────────┬────────────────┘
          ▼
 ┌─────────────────────────┐
 │ HTTP POST JSON Webhook  │ ───▶ Server Address (Custom Endpoint)
 └────────┬────────────────┘
          │
     ┌────┴────────────────────────┐
     ▼ 2xx (Success)               ▼ 5xx / Network Error / Offline
 ┌─────────────────┐          ┌───────────────────────────────────┐
 │ Status: SENT    │          │ Status: FAILED (Exponential Backoff)│
 │ Sent Timestamp  │          │ Left in queue for next cycle      │
 └─────────────────┘          └───────────────────────────────────┘
```

### Key Guarantees:
1. **Zero Data Loss**: If the phone is offline, in airplane mode, or traveling through a dead zone, messages are persisted in SQLite (Room DB).
2. **Strict FIFO Delivery**: Messages are dispatched to the server in chronological order of arrival.
3. **Automatic Network Reconnection**: Using Android's `WorkManager` with `NetworkType.CONNECTED` constraints, the queue flushes without requiring manual user intervention once the phone reconnects to Wi-Fi or Cellular data.
4. **Resilient Reboots**: A `BootReceiver` restores WorkManager queue scheduling upon phone power-on.

---

## 📦 Webhook Payload Specification (With AES-256-GCM Encryption)

When encryption is enabled (default), the app transmits an authenticated AEAD ciphertext envelope:

```json
{
  "queue_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
  "event": "telebirr_sms_received",
  "is_encrypted": true,
  "encrypted_envelope": {
    "algorithm": "AES-256-GCM",
    "iv": "dGVzdF9pdl8xMjM0NTY=",
    "ciphertext": "k3hF8s7d8f9a0...Base64..."
  },
  "dispatched_at_iso": "2026-11-28T14:20:00.000Z",
  "retry_count": 0
}
```

Once decrypted by your server using the shared 256-bit key, it unpacks into:

```json
{
  "queue_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
  "event": "telebirr_sms_received",
  "sender": "telebirr",
  "received_at_timestamp": 1732801812000,
  "received_at_iso": "2026-11-28T12:30:12.000Z",
  "dispatched_at_iso": "2026-11-28T12:30:13.250Z",
  "retry_count": 0,
  "parsed_transaction": {
    "transaction_id": "CC49O55U1N",
    "amount": 250.00,
    "currency": "ETB",
    "payer_or_sender": "ABEBE KEBEDE",
    "sender_phone": "0911223344",
    "recipient": null,
    "recipient_phone": null,
    "balance": 1420.50,
    "transaction_date": "28/11/2026 15:30:12",
    "transaction_type": "RECEIVED",
    "is_parsed": true
  },
  "raw_body": "Dear Customer, you have received ETB 250.00 from 0911223344 (ABEBE KEBEDE) on 28/11/2026 15:30:12. Your current balance is ETB 1,420.50. Transaction number is CC49O55U1N.",
  "device_metadata": {
    "model": "SM-A536B",
    "manufacturer": "samsung",
    "android_version": 34,
    "app_version": "1.0.0"
  }
}
```

---

## 🛠️ Project Structure

```
telebirr-forwarder/
├── app/
│   ├── build.gradle.kts
│   ├── src/
│   │   ├── main/
│   │   │   ├── AndroidManifest.xml
│   │   │   ├── java/com/telebirr/forwarder/
│   │   │   │   ├── TelebirrApp.kt               # Application entry point
│   │   │   │   ├── data/
│   │   │   │   │   ├── model/
│   │   │   │   │   │   ├── QueueStatus.kt       # PENDING, IN_FLIGHT, SENT, FAILED
│   │   │   │   │   │   ├── TransactionType.kt   # RECEIVED, SENT, PAYMENT, CASH_IN, etc.
│   │   │   │   │   │   ├── ParsedTransaction.kt # Extracted financial fields
│   │   │   │   │   │   ├── QueuedMessageEntity.kt # Room database entity
│   │   │   │   │   │   └── WebhookPayload.kt    # JSON request structure
│   │   │   │   │   ├── local/
│   │   │   │   │   │   ├── AppDatabase.kt       # Room DB provider
│   │   │   │   │   │   ├── QueuedMessageDao.kt  # FIFO queries & status updates
│   │   │   │   │   │   ├── Converters.kt        # Room TypeConverters
│   │   │   │   │   │   └── PreferencesManager.kt# Datastore settings manager
│   │   │   │   │   ├── parser/
│   │   │   │   │   │   └── TelebirrParser.kt    # Regex parser (Amharic & English)
│   │   │   │   │   └── network/
│   │   │   │   │       └── WebhookSender.kt     # OkHttp POST client
│   │   │   │   ├── worker/
│   │   │   │   │   ├── MessageForwardWorker.kt  # Offline queue processor
│   │   │   │   │   └── WorkScheduler.kt         # WorkManager enqueue logic
│   │   │   │   ├── receiver/
│   │   │   │   │   ├── TelebirrSmsReceiver.kt   # Incoming SMS BroadcastReceiver
│   │   │   │   │   ├── BootReceiver.kt          # Phone reboot listener
│   │   │   │   │   └── NotificationHelper.kt    # Status notifications
│   │   │   │   └── ui/
│   │   │   │       ├── MainActivity.kt          # Compose host & permissions
│   │   │   │       ├── MainViewModel.kt         # StateFlow & actions
│   │   │   │       ├── NetworkMonitor.kt        # Live network connectivity flow
│   │   │   │       ├── screens/
│   │   │   │       │   ├── DashboardScreen.kt   # Metrics, queue cards, drain action
│   │   │   │       │   ├── SettingsScreen.kt    # Server URL, auth headers, battery guide
│   │   │   │       │   ├── MessageDetailDialog.kt # Inspect payload & raw SMS
│   │   │   │       │   └── SimulationDialog.kt  # In-app SMS test generator
│   │   │   │       └── theme/                   # Material 3 dark styling
│   │   └── test/java/com/telebirr/forwarder/
│   │       └── TelebirrParserTest.kt            # Unit tests for Amharic & English regex
├── mock_server.py                               # Zero-dependency local test server
├── build.gradle.kts
├── settings.gradle.kts
└── README.md
```

---

## 🚀 Quick Start Guide

### Step 1: Start the Local Mock Server
A ready-to-run test server is included in the project root:
```bash
python3 mock_server.py --port 8080
```
This prints incoming payloads with colored transaction breakdowns and acknowledges with HTTP `200 OK`.

To simulate server failure and test that messages stay safely queued on the phone:
```bash
python3 mock_server.py --port 8080 --status 500
```

### Step 2: Open and Build in Android Studio
1. Launch **Android Studio**.
2. Select **Open** and choose `/home/aelaf/Projects/telebirr-forwarder`.
3. Let Gradle sync dependencies.
4. Run on an Android device or emulator.

*(Or build via CLI if Android SDK is configured)*:
```bash
./gradlew assembleDebug
adb install app/build/outputs/apk/debug/app-debug.apk
```

### Step 3: Configure Destination URL
1. Tap the **Settings** icon (top right) in the app.
2. In **Target Server Address**, enter:
   - For Android Emulator: `http://10.0.2.2:8080/api/telebirr-webhook`
   - For Physical Android Phone: `http://192.168.x.x:8080/api/telebirr-webhook` (your PC's local Wi-Fi IP)
3. Tap **Test Server Connection** to verify immediate connectivity.
4. Tap **Save**.

### Step 4: Test Offline Queuing
1. Tap the **+ SMS** icon in the app dashboard.
2. Choose one of the built-in presets (e.g. *Payment Received (English)* or *Amharic Received*).
3. Put the phone in **Airplane Mode** (or stop `mock_server.py`).
4. Tap **Enqueue Into Spooler**.
5. Observe that the message status is **Queued / Pending** with a live offline warning banner.
6. Disable Airplane Mode (or restart `mock_server.py`).
7. Watch the app automatically drain the queue and mark the message as **Sent**!

---

## ⚡ Important OEM Battery Optimization Setup

To guarantee that Android does not throttle or delay background SMS reception and network syncing when the screen is locked:

1. In the app, navigate to **Settings**.
2. Tap **Exempt From Battery Optimization**.
3. Choose **Allow / Don't Optimize**.
4. On aggressive OEM devices (Xiaomi / Transsion / Samsung):
   - **Xiaomi (MIUI/HyperOS)**: Settings → Apps → Telebirr Forwarder → Enable **Autostart**; Battery Saver → **No restrictions**.
   - **Tecno/Infinix (HiOS/XOS)**: Phone Master → Auto-start management → Enable Telebirr Forwarder.
   - **Samsung (OneUI)**: Device Care → Battery → Background usage limits → Add to **Never sleeping apps**.
