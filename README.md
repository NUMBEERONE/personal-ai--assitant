# Personal AI Assistant (local Ollama)

A local-first planner for college, work, cybersecurity study and personal life. It has four parts:
- **Web dashboard:** schedule, week view, tasks, alarms, document upload, calendars, chat and settings.
- **Local AI:** an assistant that runs on **Ollama** on your PC. No paid APIs, and your data stays on your machine.
- **Google Calendar** two-way sync, plus ICS import/export and a subscription feed for Apple Calendar and Outlook.
- **Schedule documents:** upload a PDF, DOCX, XLSX, CSV, TXT or ICS file and review the extracted entries before anything is added.
- **Native Android alarm app:** alarms ring from the phone's own copy, so they work even when the PC or Ollama is off.

```
Android app (native alarms) ──REST──┐
Web dashboard ──────────REST────────┤
                                    ▼
                FastAPI backend (backend/app)
   ├─ assistant (llm/)  ──► Ollama  (local model, proposals only)
   ├─ schedule, events, tasks, alarms, wake planning (services/)
   ├─ reminder engine + dispatcher (database-backed, restart-safe)
   ├─ calendar providers (calendars/): Google ✔ · ICS ✔ · Outlook/CalDAV: interface ready
   ├─ document processing (documents/): extract → deterministic parser → optional AI → review
   └─ SQLite (data/assistant.db)
```

## Status (what is done and tested)

| Part | Status |
|---|---|
| Backend API, database, auth, reminder engine | ✅ built, 28 automated tests |
| Ollama chat with schedule-aware proposals | ✅ built, tested with **qwen2.5:3b** on this PC and with a fake model in tests |
| Web dashboard | ✅ built, clicked through in Chrome (login, dashboard, chat + Apply, week, alarms, calendars, settings) |
| Google Calendar (OAuth, list/read/create/update/delete, 2-way sync, conflicts) | ✅ built; sync logic tested against a fake Google. ⚠️ **Not yet run against a real Google account**, which needs your OAuth client (see below) |
| Document upload (PDF/DOCX/XLSX/CSV/TXT/ICS) | ✅ built, tested with generated DOCX/XLSX/CSV/TXT/ICS files. ⚠️ Scanned (image-only) PDFs need OCR, which isn't included |
| Android alarm app | ⚠️ **Source written but not compiled here** (no Android SDK on this PC). Build it in Android Studio. It includes JVM unit tests for the alarm-time maths |
| Outlook (Microsoft Graph), iCloud (CalDAV) two-way sync | 🔜 provider interface ready. Use ICS import or the feed meanwhile |

---

## 1. Install (Windows)

Requirements: **Python 3.11+** (tested on 3.14) and **Ollama** (https://ollama.com).

```powershell
cd personal-ai-assistant\backend
python -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
$env:DISABLE_SQLALCHEMY_CEXT="1"
.venv\Scripts\python -m pip install --no-binary SQLAlchemy -r requirements.txt
copy .env.example .env
```

The `--no-binary SQLAlchemy` part matters on this PC: Windows Application Control blocks SQLAlchemy's
compiled add-on, so the pure-Python build is used. It's slightly slower, which makes no difference at this scale.

## 2. Ollama and choosing a model

1. Start the **Ollama** app; it serves `http://127.0.0.1:11434`.
2. Check your models with `ollama list`.
3. Set the model in `backend/.env` (`OLLAMA_MODEL`), or later in **Settings**, which lists what's installed.

| Model | Size | Notes on this PC (RTX 4060 8 GB, 15 GB RAM) |
|---|---|---|
| `qwen2.5:3b` (**default, installed**) | ~1.9 GB | Fast (~1 s per answer after first load) and good at structured JSON |
| `qwen2.5:7b` | ~4.7 GB download, ~6 GB while running | Smarter with messy requests. Fits in 8 GB of VRAM. Get it with `ollama pull qwen2.5:7b` |
| `llama3.2:3b` (installed) | ~2 GB | A reasonable alternative |
| `deepseek-r1:1.5b` (installed) | ~1.1 GB | Too small for reliable scheduling |

If Ollama isn't running, the assistant switches to **built-in rules**. Schedule questions, wake-up planning,
reminders and alarms keep working.

## 3. Run

```powershell
start.bat        # or: cd backend; .venv\Scripts\python -m app.main
```

1. Open **http://localhost:8000**.
2. On first start a login key is written to `backend/data/ADMIN_KEY.txt`. Log in with it, keep it in your
   password manager, and **delete the file**.

Lost the key? Stop the server and run:

```powershell
cd backend; .venv\Scripts\python -c "from app.config import load_settings; from app.db import Database; from app import security; st=load_settings(); db=Database(st.database_url, st.timezone); s=db._factory(); print(security.reset_admin_key(s, st.data_dir)); s.commit()"
```

## 4. Using it

- **Chat:** try *"What do I have to do today?"*, *"Move my cybersecurity study session to 7 PM"*, *"Add two
  hours of CollegeBot development after college"*, or *"I have work at 10 AM tomorrow. What time should I wake up?"*.
  The assistant **proposes** changes and nothing happens until you press **Apply**.
- **Week / Events / Tasks:** manage everything by hand. Every change recalculates its reminders, and old reminders can't fire.
- **Alarms:** the wake-up planner works out a wake time from your first commitment, your prep and travel time,
  your usual wake-up and your minimum sleep. It never changes an alarm unless you press Apply.
- **Documents:** upload a timetable, review and edit the extracted rows, set the term start and end, then add them.
  For unusual layouts, press **Interpret with local AI**.
- **Morning briefing and evening review** appear as notifications at the times set in Settings.

### How the AI is kept safe
1. **The model can't act.** It only returns JSON: a reply plus *proposed* actions from a fixed list.
2. **Every proposal is checked.** Types, date ranges and that event ids exist are all validated. Times, conflicts and
   wake-up maths are computed by normal code, not the model.
3. **Deterministic questions bypass the model.** "What do I have today?", "what time is my X?" and wake-up
   questions are answered straight from the database, because a small model can skip events.
4. **Your typed values win.** If you wrote "7 PM" or "two hours" and the model got it wrong, the app corrects
   it and tells you.
5. **Untrusted text is fenced off.** Event titles and document text are sent as a labelled data block and
   sanitised. Bulk cancellations get a warning, and replies that claim "done" are flagged as not applied yet.

## 5. Google Calendar setup

1. Go to https://console.cloud.google.com, create a project, and **enable the Google Calendar API**.
2. Set up the **OAuth consent screen**: External, add yourself as a *test user*, and add the scopes `calendar.events` and
   `calendar.calendarlist.readonly`.
3. Under **Credentials**, create an *OAuth client ID* of type **Web application**, with the authorised redirect URI
   `http://localhost:8000/api/calendars/google/callback`.
4. Download the JSON to `backend/secrets/google_client.json` and restart.
5. In the dashboard go to **Calendars**, click **Connect Google Calendar**, and sign in on Google's page. The app never sees your password.
6. Tick **Two-way sync** and pick which calendars to import, then press **Sync now**. It also syncs every 5 minutes.

How sync works:
- **Tracking:** each event stores the provider, calendar id, event id, ETag, last sync time and its state.
- **No duplicates on retry:** new events are pushed with a deterministic id, so a retried push can never create a duplicate.
- **Conflicts:** if an event changed **both** here and in Google, it's marked *conflict*. Choose "Keep mine" or "Keep
  Google's" on the Events page; nothing is overwritten silently.
- **Deletions** sync both ways.

The token lives in `backend/data/tokens/google.json` (owner-only). **Disconnect** revokes it and deletes it.

**Other calendars:** import an `.ics` export on the Documents page. To view this schedule in Apple Calendar or
Outlook, use **Download .ics** or **Create feed link** (a private, read-only subscription URL you can rotate).

## 6. Android alarm app

Built in Kotlin (min Android 8.0, target 15), in `android/`.

1. Install **Android Studio**, choose **Open**, and pick the `android` folder. Let it download the Gradle wrapper and SDK.
2. Run the unit tests with `gradlew test` (from Android Studio's terminal). They cover next-ring times, weekdays and DST.
3. Plug in your phone with USB debugging on, then press **Run**.
4. Pairing:
   - On the PC, set `HOST=0.0.0.0` and `PUBLIC_BASE_URL=http://<PC-LAN-IP>:8000` in `backend/.env` and restart.
   - In the dashboard go to **Alarms → Pair a phone**.
   - In the app, enter `http://<PC-LAN-IP>:8000` and the 6-digit code.
5. Work through the app's checklist: allow exact alarms, notifications and full-screen alarms, and exempt it from battery optimisation.

How it stays reliable:
- **Exact scheduling:** each alarm is scheduled with `AlarmManager.setAlarmClock()`. It's exact, fires during Doze, and shows the alarm icon.
- **Ringing:** a foreground service plays the alarm sound on the **alarm audio stream**, so it rings even with media muted, and shows a full-screen Snooze/Dismiss screen.
- **Works offline:** alarms are stored on the phone and re-armed after reboot, app update, time change or time-zone change. Ringing never needs the PC.
- **Sync:** the phone updates its alarms from the backend every 15 minutes (Android's minimum) and when the app opens.

**Limits nobody can remove:**
- Force-stopping the app cancels its alarms until it's opened again.
- Some phone makers (Xiaomi, Oppo, Vivo, some Samsung models) kill background apps aggressively, so add the app to their "auto-start / no restrictions" list.
- Do Not Disturb settings that block alarms will block this one too.
- A changed alarm reaches the phone at the next sync, so press **Sync now** in the app after big changes.

## 7. Testing

```powershell
cd backend; .venv\Scripts\python -m pytest -q
```

There are 28 tests:
- **Core:** events, conflicts, reminder replacement, no stale or duplicate reminders, missed/late handling, briefing content, weekly recurrence and DST, wake planning (and that it never silently changes an alarm), restart recovery.
- **Assistant:** proposals only, typed-time correction, invented ids rejected, "after college" and duration grounding, injection handling, schedule questions answered from the database, deterministic wake planning, fallback when Ollama is down, the data fence.
- **Documents:** DOCX grid timetables, XLSX rosters, CSV, TXT deadlines, ICS; schema-bound AI interpretation; upload security (bad types, fake signatures, path traversal, size limit, zip bomb).
- **Google sync** (fake provider): push, retry, no duplicates, remote edit, remote create, remote delete, local delete, conflicts.
- **ICS:** export and re-import round trip.
- **API security:** login rate limit, CSRF, pairing brute-force limit, device revocation, feed token, security headers.

## 8. Security notes

- **Local by default:** the backend listens on `127.0.0.1` only. `HOST=0.0.0.0` exposes the login page to your network.
  Do that only on a trusted home network, and use **HTTPS** (for example Tailscale `tailscale serve`, or a reverse proxy with TLS)
  for anything wider. **Don't port-forward it to the internet.**
- **Authentication:**
  - A random owner key is used, and only its hash is stored.
  - Dashboard sessions are HttpOnly, SameSite=Strict cookies, and write requests also need a custom header (CSRF protection).
  - Login is rate-limited.
  - Phones get their own revocable tokens through 10-minute pairing codes that burn after 5 wrong guesses.
- **Uploads:**
  - type is checked by extension **and** file signature;
  - size, page, row and zip-bomb limits apply;
  - stored files get random names, so traversal isn't possible;
  - documents are never executed or followed as instructions.
- **Secrets:** the OAuth token, owner key file and database stay in `backend/data` and `backend/secrets`, both git-ignored.
  Logs don't contain event details or tokens.
- **Known gaps:**
  - The SQLite database isn't encrypted at rest, so protect your Windows account and disk (BitLocker).
  - The phone stores its token in app-private storage, which isn't hardware-encrypted.
  - With HTTP on your LAN, someone on the same Wi-Fi could sniff the phone's token. Use HTTPS to close that.

## 9. Troubleshooting

| Problem | Fix |
|---|---|
| "AI offline (rules)" | Start the Ollama app; check `curl http://127.0.0.1:11434/api/tags` |
| "Model … is not installed" | `ollama pull qwen2.5:3b`, or pick an installed model in Settings |
| The first chat answer takes ~7 s | The model is loading into GPU memory; later answers take about 1 s |
| `An Application Control policy has blocked this file` | Reinstall SQLAlchemy with `--no-binary` (section 1) |
| Google "redirect_uri_mismatch" | The redirect URI in Google Console must exactly match `PUBLIC_BASE_URL` + `/api/calendars/google/callback` |
| Google "access blocked / app not verified" | Add your account as a test user on the consent screen |
| A PDF says "no text found" | It's a scanned image. Export the timetable as DOCX/XLSX, or type it into a TXT file |
| The phone can't connect | Same Wi-Fi; `HOST=0.0.0.0`; allow port 8000 in Windows Firewall (private networks); use the PC's LAN IP, not localhost |
| The alarm didn't ring | Open the app and fix every ❌ in its checklist; disable battery restrictions for it; check Do Not Disturb |
