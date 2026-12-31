# Changes

## 1.1.0, not released yet

The first version meant for everyone, not only its author.

**New**
- Double-click to start on Windows and Mac. The account, the questions and the keys are all set up in the browser, not in a terminal.
- A few welcome questions, each chosen by how much its answer would change. Your answers change tone, length, language, how much checking is done and which models come first. You can see and clear them in Settings.
- Links to each service's key page, and a test that says whether a key works before it is saved. The owner can share a key with everyone.
- A new page, with the live map at its centre.
- Models that worked well recently are preferred among similar ones.
- Docker files, and a way to remove the Linux service again.

**Better**
- If port 8080 is taken, Swarm uses the next free one. Starting it twice opens the one that is already running.
- The window shows the address for phones on the same Wi-Fi and through Tailscale.
- `manage.py check` now really tests each key, also ones saved in the browser.
- Clear messages for old Python, a missing Python part and no internet.

**Fixed**
- Stopping Swarm while an answer was being written could hang. It now stops at once and keeps the part that was written.
- `SWARM_DATA` in `.env` was ignored by some commands.

**Coming from 1.0**
- Your accounts, chats and keys carry over. Back up the `data` folder first anyway.
- The provider `dell` in `config/models.json` is now called `offline`, and its model `dell-coder` is `offline-coder`. If you changed that file, compare yours with the new one.

## 1.0

A private first version: one question split between several free models, checked and combined, for a laptop and a phone.
