# RK Scalping: analysis findings (10 Dec 2026)

**Files analysed:**
- The installer `RK_Scalping_1.0.3_x64-setup.exe`, SHA-256 `8282c7f58d06244d484c818e7a293b92504a55173f4763fecdbedda6333badf6`.
- The website https://rkscalping.com.
- A WhatsApp video recorded 9 Dec 2026.

**Method:** the installer was **never run**. It was unpacked with Python, and the bundled Python backend was disassembled with Python 3.13. The website was read in an isolated browser.

## Verdict
A real but very new desktop trading tool from an unverified individual seller. It is not classic malware, and your money stays with the broker. However:
- it is set up so the seller can quietly receive your trades and broker identity;
- it has a security hole that would let any website you visit trigger orders while the app is running.

## The product
- The app runs on Tauri (Rust) with a Python 3.13 FastAPI backend, packaged with PyInstaller and an NSIS installer.
- It trades NIFTY options through **Ashlar Securities** using the Symphony XTS API. Ashlar is SEBI-registered: INZ000203739, NSE member 13718.
- Main features: one-click CALL/PUT buy, stop-loss and trailing stop-loss, HALF exit, square-off, paper mode, and Excel trade logs.
- Releases are on GitHub under `Manikantach03/RK_Scalping_Releases`. The repository was created 2 Dec 2026, had 4 releases in 8 days, and about 60 Windows downloads in total.
- The installer matches its published checksum. It is **not code-signed**.

## Findings

| # | Finding | Severity |
|---|---|---|
| 1 | **Hidden trade-forwarding.** The installer ships `resources/backend/bridge.env` with the seller's Telegram bot token, chat ID and ngrok webhook (`criteria-manila-ashes.ngrok-free.dev/api/signal`). When the licence flag `is_bridge` is on, it silently sends every entry, exit, stop-loss hit, change and square-off (instrument, prices, lots, P&L, order ID). On connect, it also sends the client ID, name, broker UCC, machine ID and licence expiry. | High (privacy) |
| 2 | **Unauthenticated local API.** The backend listens on `127.0.0.1:8000` with CORS `allow_origins=["*"]` and no token. While the app runs, any web page could call `/api/broker/order/place` or `/api/broker/order/square-off-all`. *(Inferred from code settings; not tested live.)* | High (security) |
| 3 | **Misleading website.** It tells users to bypass SmartScreen and add the app to antivirus exclusions, and calls the build "signed" when it is unsigned. The support email shown (Gmail) differs from the one the link actually opens. No company name or registration is given. | Medium |
| 4 | **Video shows a different build.** "RAVI Scalping V8.4.179", connected to Kotak, not v1.0.3 with Ashlar. | Info |
| 5 | **Licence bound to the machine.** It uses a SHA-256 hash of the Windows MachineGuid. | Info |

## What was fine
- Broker API keys, passwords, TOTP and session tokens are encrypted (AES-256-GCM with a key sealed by Windows DPAPI), and none of them are sent to the bridge.
- Broker traffic goes only to `*.ashlarindia.com`.
- The embedded PowerShell command only refreshes shortcut icons.
- Nothing found for: running at startup, keylogging, screenshots, or theft of browser data or crypto wallets.

## Not verified
- The licence-server address. The interface files are compressed and could not be extracted.
- The video's audio, which could not be transcribed here.

## If you use it anyway
- Ask the seller in writing whether `is_bridge` is on for your licence.
- Run it only while you're trading, and close it fully afterwards.
- Avoid browsing unknown sites while it's open.
- Don't add antivirus exclusions.
- Start with 1 lot.

The Telegram bot token is not reproduced here; it's a secret. Report misuse at cybercrime.gov.in or on 1930.
