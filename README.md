<img src="docs/images/logo.svg" alt="" width="96">

# Swarmer

Swarmer is an AI server you run on your own computer and open in the browser, from that computer or your phone. It splits a big question between several free AI models that work at the same time, has code read by a second model, and puts the parts together into one answer.

![Swarmer on a laptop](docs/images/laptop.png)

<img src="docs/images/phone.png" alt="Swarmer on a phone" width="300">

## Install

You need [Python](https://www.python.org/downloads/) 3.10 or newer, about 300 MB of disk space, and an internet connection. You don't need to know how to program.

**1. Download Swarmer.** On this project's GitHub page, choose **Code**, then **Download ZIP**, and extract the ZIP. Or, with Git:

```
git clone https://github.com/pawan001kp/swarmer.git
```

**2. Start it.**

- **Windows:** double-click `start.bat`. If Windows says it protected your PC, choose **More info**, then **Run anyway**. If the firewall asks, allow private networks, or phones can't connect.
- **Mac:** double-click `start.command`. If macOS refuses to open it, open the Terminal app, type `bash` and a space, drag `start.sh` into the window and press Enter.
- **Linux:** open a terminal in the folder and run `./start.sh`.

The first start installs what Swarmer needs into its own folder, usually in a minute or two. Later starts take a few seconds.

**3. Use the page that opens.** If it doesn't open, go to the address shown in the window, normally `http://localhost:8080`. The page takes you through three things:

1. Your account. The first account is the owner's.
2. A few questions about how you'd like answers. You can skip them.
3. A free key from at least one AI service. The page links to each service and tests your key. More services mean more models and more free questions a day. Cloudflare is the exception: it also needs your account ID, which only goes in the `.env` file (see [.env.example](.env.example)), so start with another service.

Leave the window open while you use Swarmer. Press Ctrl + C in it to stop.

### Docker instead

```
docker compose up -d
docker compose logs
```

The second command shows the setup code, which the page asks for the first time. Accounts and chats are kept in a Docker volume. To use Ollama on the same computer, change its address in `config/models.json`, because `127.0.0.1` there means the container itself.

## Which file is for which device

| Device | File in `setup/` |
|---|---|
| The laptop that runs Swarmer all day | `SERVER-LAPTOP-setup.sh`, and later `SERVER-LAPTOP-update.sh` (Linux) |
| The laptop you work on | `MAIN-LAPTOP-open-swarmer.bat` (Windows) or `.sh` (Mac, Linux) |
| Your phone | `PHONE-read-me.md` |

### An old laptop as the server

On a fresh Linux Mint or Ubuntu, open a terminal and run these one at a time:

```
sudo apt install git
git clone https://github.com/pawan001kp/swarmer.git
cd swarmer
bash setup/SERVER-LAPTOP-setup.sh
```

It asks before each change, and shows the address for your other devices at the end. To make the owner's account from another device you need the setup code: `journalctl --user -u swarm -n 30` shows it. Making the account on the server laptop itself needs no code.

When there's a new version, run `bash setup/SERVER-LAPTOP-update.sh` in the same folder. It keeps your chats and keys.

## Use it from your phone

- **On the same Wi-Fi:** open the address the window shows under "On the same Wi-Fi". If the page doesn't load, the computer's firewall is probably blocking it.
- **From anywhere:** install [Tailscale](https://tailscale.com) on both devices, sign in to the same account, and use the Tailscale address the window shows.

Your chats are stored on the computer that runs Swarmer, so every device you sign in on shows the same ones. Ask on the phone and the answer appears on the laptop within a few seconds, without reloading.

In the phone's browser menu, choose **Add to Home screen** to get an icon. Don't open a port on your router: the connection is plain http, which others could read. [SECURITY.md](SECURITY.md) explains this.

## How it works

```mermaid
flowchart LR
    Q[Your question] --> D{Big enough<br>to split?}
    D -- no --> O[One model answers]
    D -- yes --> P[A model plans<br>up to 5 parts]
    P --> A[Part with code]
    P --> B[Other parts]
    A --> R[Another model<br>checks the code]
    R -- problems --> F[A strong model<br>fixes it]
    R -- fine --> J[One model<br>combines them]
    F --> J
    B --> J
    O --> S[Your answer]
    J --> S
```

Each kind of work (code, writing, research and so on) has a list of models. Swarmer picks one that has room left in its free limit, and if that model fails, the next one takes over. A part that needs another part waits for it, and the rest run at the same time.

You can choose how each question is handled:

| Choice | What it does |
|---|---|
| Auto | One model for easy questions, several for big ones |
| Quick | Always one model |
| Full team | Splits whenever it can |
| Private | Uses only services marked private, with web tools off. A chat that has been private stays private |
| Question me | Asks you hard questions first, then gives an honest verdict on your reply |

### How the welcome questions are chosen

The questions are not a fixed list. After each answer, Swarmer works out for every question left how different its possible answers would make the setup, counting likely answers more. It asks the one that matters most, and stops when none would change much, after 8 at the latest. Someone who says they write code isn't asked whether technical words are fine. This is plain arithmetic on your own computer, with no AI involved, and the same answers always lead to the same questions. The explanation and the formula are at the top of `swarm/onboarding.py`.

The answers change the tone, length and language of replies, which models come first, and how much is checked. You can see them and clear them in Settings, under About you.

### What you've used

**Usage**, at the top of the page, shows the requests used and left today for every model, with tokens and the last seven days. Swarmer counts them as it works, so this costs no extra requests. Services don't all publish a daily number; those show what you've used only.

### Is the team worth it?

`venv/bin/python bench.py` compares the team with one model doing every part in turn, using pretend models at a fixed speed. It measures time, requests and tokens. It can't measure how good the answers are.

## Plugins, skills and VS Code

- **Skills:** type `/` in the question box. `/review`, `/debug` and six more come with Swarmer, and you can add your own or ones made for Claude Code.
- **MCP servers:** the tool plugins that Claude Code and VS Code also use. [docs/PLUGINS.md](docs/PLUGINS.md) explains both.
- **VS Code and other programs** can use Swarmer as their AI model: [docs/VSCODE.md](docs/VSCODE.md).

## Your team: add models and agents

Settings, **Team** shows everyone who works for you, like the staff of a small company: the manager who splits the work, the programmer, the researcher, the reviewer and the rest. Each one has a model they work on and others that cover for it. The owner can change this there, without editing files:

- **AI employees.** Every connected AI has a card with its jobs, what it's working on now and how many requests it has left today.
- **Hire an agent.** Give it a name, say what it's for and how it should work, and choose its model. From then on the manager can give it parts of a question. Start a question with `@its-name` to ask it directly.
- **Add a model.** Choose one from a connected service, pick its jobs, and say whether it is asked first or kept as a backup. Swarmer tries it once before adding it.
- **Add an AI service.** Pick one such as OpenAI, Claude, DeepSeek or Mistral and paste its key. Any other service with an OpenAI-compatible address works too, including one on another computer at home.
- **Team size.** From 2 to 8 agents can work on one question. More of them use up free limits faster.

All of this is kept in `data/team.json`, so an update never overwrites it. If an update removes a model you were using, that entry is skipped and the page says so.

The models that come with Swarmer are in `config/models.json`. You can edit that too while it runs, but then the update script stops until you undo the edit. A plugin is one Python file in `plugins/` that gives models a new ability, such as reading a web page. [CONTRIBUTING.md](CONTRIBUTING.md) shows how to write one.

Services rename models, move their sign-up pages and change their free limits often, so some of what is in that file will be out of date. If you notice something wrong, please open an issue or a pull request. To test your keys and see which model names no longer exist, run this in the Swarmer folder:

```
venv/bin/python manage.py check
```

On Windows it is `venv\Scripts\python manage.py check`. Missing models are skipped, so one or two are no problem.

### A backup model on your own computer

Install [Ollama](https://ollama.com) (the server laptop's setup script offers this), then open Settings, **Team**, **A backup on this computer** and choose a model to download. It joins the end of every worker's list, so it answers only when no online service can, even without internet. It is small, slow on an old laptop and much weaker than the others, so it doesn't plan or check work. With 8 GB of memory, stay under about 3 GB.

## Privacy

- Accounts, chats, files and keys are stored on the computer Swarmer runs on, in the `data` folder. Swarmer itself reports nothing to anyone.
- Questions, and the files and chat history needed to answer them, are sent to the AI services you connect. Some free tiers may use them to train models or let people review them. Don't send anything you wouldn't want a stranger to read.
- Private mode uses only services marked `"private": true` in `config/models.json`: Groq and your own Ollama model, unless you change it. That mark is a judgement, so read the service's terms yourself.
- People you add get their own chats, but these are stored on your computer, and whoever controls it can read them. Tell them.

## Honest limits

- Answers can be wrong, even after a second model has checked them. Swarmer never runs the code it writes, so test it yourself.
- Splitting is meant for big questions with separate parts. For a short question it only adds waiting, so Auto uses one model for those.
- Free tiers have small daily limits, change without notice, and are sometimes busy. This is not for anything that must always work.
- **Use your own accounts and keys.** Free tiers have different terms, and some don't allow sharing a key, business use or several accounts. If you add friends, ask them to add their own keys in Settings. Before you share yours, check that the service allows it.
- It is built for a household or a few friends, not for hundreds of people.

## Look after it

- **Back up** the `data` folder while Swarmer is stopped, and `.env` if you made one. Keep both private. Without `data/secret.key`, saved keys can't be read.
- **Update** with `bash setup/SERVER-LAPTOP-update.sh` if you used `git clone` on Linux. Otherwise by replacing the program files with the new version and starting it again. Keep `data`, `.env`, and your own changes in `config` and `plugins`.
- **Forgotten password:** run `manage.py password` the same way as `manage.py check` above.
- **Another port:** make a file called `.env` in the folder with the line `SWARM_PORT=8090`. [.env.example](.env.example) lists the other settings.
- **Keep it running on Linux:** `bash install-service.sh` starts Swarmer with the computer.
- **Uninstall** by deleting the folder. If you used `install-service.sh`, run `bash install-service.sh remove` first.

## Run the tests

They use pretend AI services, so they need no keys.

```
venv/bin/python -m pip install -r requirements-dev.txt
venv/bin/python -m pytest
python3 .github/start_check.py
```

The last one installs a fresh copy in a temporary folder and starts it the way a new person would. It needs port 8080 to be free. On GitHub, all of them are set to run on Windows, Mac and Linux for every change.

## Ideas

[IDEAS.md](IDEAS.md) lists what could come next.

## Licence

[MIT](LICENSE), copyright Pawan Kumar P. The fonts and Python packages have their own licences, listed in [THIRD-PARTY.md](THIRD-PARTY.md).
