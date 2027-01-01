# Plugins

Swarmer has three kinds. Two of them use the same open formats as Claude Code, so many plugins made for it work here too.

| Kind | What it is | Where it goes | Good for |
|---|---|---|---|
| Skill | A page of instructions, `SKILL.md` | `data/skills/` | Doing a kind of job your way: reviews, reports, study notes |
| MCP server | A separate program or web service with tools | `data/mcp.json` | GitHub, databases, browsers, notes, anything with a ready-made server |
| Python plugin | One short file | `plugins/` | Your own small tool |

Everything in the `data` folder stays when you update Swarmer.

## Skills

Type `/` in the question box to see them. `/review` followed by your code starts one. Without `/`, a model can pick a skill when your question clearly fits it. Switch skills on and off in Settings, under Plugins.

Swarmer comes with `/review`, `/debug`, `/explain-code`, `/write-tests`, `/commit-message`, `/study`, `/paper` and `/decide`.

Your own, in Settings or as a file `data/skills/my-skill/SKILL.md`:

```
---
name: lab-report
description: Turn lab notes into a report in my college's format
argument-hint: paste your notes
---
Use these headings in this order: Aim, Theory, Apparatus, Procedure, Observations, Result.
Never invent a reading. Mark anything missing as [NEEDED].
```

- `$ARGUMENTS` in the text is replaced by what follows `/lab-report`.
- Other text files in the same folder can be read by the model when the skill names them.
- **A plugin made for Claude Code:** copy its whole folder into `data/skills/`. Swarmer finds the `skills/` and `commands/` inside.

What doesn't carry over: scripts, hooks and agents in such a plugin never run, and a skill that tells the model to run commands can't do that here. MCP servers in a plugin have to be added to `data/mcp.json` by hand, so that nothing starts without you knowing.

## MCP servers

MCP servers made for Claude Code or VS Code work here. Open `data/mcp.json` and add one:

```json
{"mcpServers": {"files": {"command": "npx",
  "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/notes"]}}}
```

- Servers started with `npx` need Node.js. For a web server write `{"type": "http", "url": "https://...", "headers": {...}}`.
- Keep keys in `.env` and write `${NAME}` in `env`, `args`, `url` or `headers`. Restart Swarmer after editing `.env`.
- Save, then refresh the Plugins page in Settings. A server that can't start shows why. If the first download is slow, add `"timeout": 120`.
- Fitting tools are offered by themselves. Write `@files` in a question to be sure.
- Every tool asks first. `"trust": ["read_text_file"]` lets that one run without asking, `"trust": "*"` all of them. In shared chats even those ask.
- Only you can use a server. `"everyone": true` opens it to invited people, `"private": true` to private chats, and `"disabled": true` turns it off.
- Servers that only offer a browser sign-in or the old `sse` type don't work.

An MCP server is a program that runs on your computer with your rights. Add only ones you trust.

## Python plugins

[CONTRIBUTING.md](../CONTRIBUTING.md) shows how to write one.

## Is a plugin safe?

- **A skill** is only text, but it can steer a model. Read it before you add it.
- **An MCP server or Python plugin** is a program. It can do anything your account on that computer can. Add only ones whose source you trust.
- Swarmer asks before it uses an MCP tool, unless you marked that tool as trusted.
