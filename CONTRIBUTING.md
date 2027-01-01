# Contributing

Small, focused changes are easiest to accept. For anything big, open an issue first so nobody works for nothing.

## Set up

Run `./start.sh --install-only` (on Windows `start.bat --install-only`), then:

```
venv/bin/python -m pip install -r requirements-dev.txt
venv/bin/python -m pytest
```

On Windows, write `venv\Scripts\python` instead of `venv/bin/python`. The tests use pretend services in `tests/fake.py`, so they need no keys and cost nothing.

## Add or fix a model

Everything is in `config/models.json`, which Swarmer reads again whenever it changes.

1. Add the model under `models`, with the service's exact id for it:

   ```json
   "my-model": {"provider": "openrouter", "id": "maker/model-name:free", "name": "My Model"}
   ```

2. Put `my-model` in the lists it should work in, under `roles`. The ones at the front of a list are preferred, so new models usually go in the middle or at the end.
3. Run `venv/bin/python manage.py check`. It says whether the service knows the id.

These are optional for a model:

| Setting | Meaning |
|---|---|
| `rpd` | Most requests a day |
| `tpm` | Most tokens a minute |
| `max_tokens` | Longest reply to ask for, 8000 if left out |
| `tools` | `false` if the model can't use plugins |
| `params` | Extra values to send with each request |
| `good_for` | `"speed"` or `"care"`, used for people who prefer one of them |

The list order counts most, but a model that has just failed or was slow drops a few places. The effect halves every half hour.

If the file has a mistake, a running Swarmer keeps using the last good version and shows the owner what is wrong.

## Add a service

The service needs an OpenAI-style API. Most have one. Add it under `providers`:

```json
"my-service": {
  "label": "My Service",
  "base_url": "https://api.example.com/v1",
  "key_env": "MY_SERVICE_API_KEY",
  "signup": "https://example.com/keys",
  "why": "What it is good for, in a few words",
  "parallel": 2,
  "rpm": 20
}
```

- `base_url` is the part before `/chat/completions`.
- `key_env` is the name the key has in `.env`, for people who use that file. Use `null` if no key is needed.
- `parallel` is how many requests may run at once. `rpm` and `rpd` are the most requests a minute and a day. Take them from the service's own page and link to it in your pull request.
- `"private": true` lets private chats use the service. Only suggest it for a service whose terms say it doesn't train on free prompts, and link to that sentence.

Two more settings are about testing a key. Swarmer normally asks for `/models` with the key, and a wrong key is refused there. Some services show that list to anyone, which would make every key look right:

- `"key_check": "/key"` is a path that answers only when the key is right. Use it if the service has one, as OpenRouter does.
- `"open_list": true` makes the test ask a model for one word instead, which uses up one free question. Use it if there is no such path, as for NVIDIA.

`"recommended": true` puts a service among the first ones new people see. Keep that to a few that need little to sign up. An address can hold a value from `.env`, written `${NAME}`, as Cloudflare's account ID is. Such a service can't be set up in the browser alone, so avoid it if there is another way.

Then add at least one model, as above. Also add the key's name to `.env.example` and to `KEYS` in `manage.py`.

Only services with a real free tier that ordinary people may use belong here. No shared keys, trial tricks or unofficial APIs.

Sign-up links, free limits and terms change without notice. Corrections are very welcome, even if a link or a number is all you change. Say where you saw the new one.

## Add a plugin

A plugin is one Python file that models can ask Swarmer to run.

1. Copy `plugins/_example.py` to a new name without the underscore. Files that start with an underscore are ignored.
2. Set `NAME`, `DESCRIPTION` (it tells models when to use the plugin) and `PARAMETERS` (its inputs, as a JSON schema).
3. Write `async def run(ctx, ...)`. It returns text. `ctx.files` is the person's own folder, `ctx.user` is who asked, and `ctx.http` makes web requests.
4. Set the safety switches:
   - `ASK_FIRST = True` if it sends, deletes, buys or changes anything. The person then sees Allow and Don't allow.
   - `ADMIN_ONLY = True` if friends shouldn't have it.
   - `GOES_ONLINE = False` only if nothing leaves the computer. Only those plugins work in private chats.
5. Restart Swarmer. If the plugin has a mistake, Settings shows the owner what it is.

Models choose the inputs, and a web page or file can influence them. Treat every input as untrusted: check paths, limit sizes and never pass text to a shell. A plugin runs with full access to the computer, so one in this repository should be short enough to read in a minute.

## Before a pull request

- Add a test for what you changed, and run all of them.
- If you touched the start scripts or `manage.py`, also run `python3 .github/start_check.py`.
- The page is plain JavaScript and CSS with no build step, and it loads nothing from other sites. Keep it that way.
- Write for people who don't program: short sentences, and errors that say what to do next.
- Add a line to `CHANGELOG.md`.
- Never include keys, your `.env` or anything from `data/`.

By contributing, you agree that your work is shared under the [MIT licence](LICENSE).
