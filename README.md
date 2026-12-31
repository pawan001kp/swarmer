# Swarm

Your own AI server. One question can be split between several free cloud models that work at the same time, check each other's code and give you one answer. Use it from a laptop or a phone.

## Start it

You need Python 3.10 or newer.

**Windows:** double-click `start.bat`.
**Linux (the Dell):** open a terminal in this folder and run `bash start.sh`.

The first time, it installs what it needs, asks for your API keys one by one, checks them, and asks you to choose a name and password. Then open **http://localhost:8080**.

If a model name is reported as missing, that model is simply skipped. Services rename models often, so fix the name in `config/models.json` when you have time.

## Use it from your phone

- **Same Wi-Fi:** find the computer's address with `ipconfig` (Windows) or `ip a` (Linux) and open `http://that-address:8080`.
- **From anywhere:** install Tailscale on both, sign in to the same account, and use the computer's Tailscale address.
- Don't open a port on your router. This page uses plain http, so use it only on your home network or through Tailscale.

In the phone's browser menu, choose **Add to Home screen** to get an icon.

## Keep it running on the Dell

Run `bash start.sh` once, stop it with Ctrl + C, then run `bash install-service.sh`. It now starts with the laptop.

## The buttons

| Button | What it does |
|---|---|
| **Auto** | Easy questions get one model. Big ones are split |
| **Quick** | Always one model |
| **Full team** | Prefers splitting |
| **Private** | Only services marked `"private": true` (Groq and the offline model). Web tools are off. Once a chat is private, it stays private |
| **Question me** | Hard questions first, then an honest verdict on your reply |

## Add or swap a model

Edit `config/models.json`. No restart needed.

1. Add it under `models`: `"my-model": {"provider": "openrouter", "id": "exact/model-id:free", "name": "My Model"}`
2. Put `my-model` in the jobs it should do, under `roles`. The first one in each list is tried first.

A new service needs an entry under `providers` with its address and the name of its key in `.env`. It has to offer an OpenAI-style API, and most do.

`rpm`, `rpd` and `tpm` are the most requests a minute, requests a day and tokens a minute. The Google numbers are what other users reported, so compare them with AI Studio.

## Add a plugin

Copy `plugins/_example.py`, give it a new name without the underscore, edit it and restart. Set `ASK_FIRST = True` for anything that sends, deletes or changes something. Plugins run with full access to the computer, so only add code you have read.

Web search covers only Wikipedia until you add a free `TAVILY_API_KEY`.

## Friends

Settings, then People. Each person gets private chats and can add their own keys. Without their own keys they share yours, up to `guest_daily_calls` a day. Some services limit sharing or business use of free keys, so check their terms before inviting many people. Tell friends that their chats are stored on your computer.

## Offline model (optional)

Install Ollama and run `ollama pull qwen2.5-coder:1.5b`. It is used last, or in private chats when Groq is unavailable.

## Commands

`venv/bin/python manage.py keys | check | password | run` (on Windows, `venv\Scripts\python`)

To run the tests: `venv/bin/python -m pip install pytest`, then `venv/bin/python -m pytest`.

## Good to know

- Models can be wrong even after a second model has checked them. Nothing here runs the code it writes, so test it yourself.
- Everything is stored in `data/`. Back up that folder and `.env`, and keep both private.
