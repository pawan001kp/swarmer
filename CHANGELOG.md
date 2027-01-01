# Changes

## 1.2.0, not released yet

**New**
- A backup on this computer: download a local model in Settings, Team, and it answers when every online service fails.
- Common AI services can be added with only a key.
- A new name, Swarmer (it was Swarm), and a logo: a bee whose stripes make an S. File and setting names with "swarm" in them stay as they were, so nothing you have breaks.
- Your phone and laptop stay in step: a question, an answer or a star on one appears on the other by itself.
- A new look: a black canvas where every model has its own card and you can read what it's writing while it writes. Drag to move, scroll or use the buttons to zoom. Light is still there, in Settings, under Account.
- **Usage:** requests used and left for every model, tokens, and the last seven days. Swarmer counts this itself, so looking costs nothing.
- **Chats:** stars for the important ones, folders, search inside messages, and download as a file.
- **Devices:** the server's state, the address for other devices and a QR code for the phone, in Settings. `setup/` has one file each for the server laptop, the main laptop and the phone.
- Listen to an answer, and edit a question and ask it again.
- **Team:** the agents shown like staff, with their roles and models. Hire your own agents, add new models and services, and set how many work at once, all in Settings. `@name` asks one agent directly.
- **VS Code and other programs** can use Swarmer as their AI model, with a key made in Settings, under Apps.
- **Skills:** `/review`, `/debug`, `/explain-code` and five more, in the SKILL.md format that Claude Code uses. Add your own in Settings or in `data/skills`.
- **MCP servers:** the tool plugins that Claude Code and VS Code use, listed in `data/mcp.json`.
- `setup/SERVER-LAPTOP-update.sh` gets a new version on the server laptop and keeps your chats and keys.
- New plugins: Wikipedia, research papers, weather, currencies, GitHub projects, dates, units and tables.
- `bench.py` compares the team with one model working alone.

**Better**
- A part that hangs moves to another model after 45 seconds instead of 120.
- About a third less text is sent to the models for the same work: tools are described only when a question needs them, and the model that combines the parts sees long ones shortened.
- The server uses less memory and is almost still when nobody is asking.
- File names in Kannada, Hindi and other languages are kept as they are.

**Coming from 1.1**
- Replace the program files and keep `data` and `.env`. Your accounts, chats and keys carry over.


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
