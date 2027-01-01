# Use Swarmer in VS Code and other programs

Swarmer can act as an AI model for programs that let you choose your own "OpenAI-compatible" service. VS Code's chat, the Continue extension and the `openai` Python package can all do that.

## Before you start

1. In Swarmer, open **Settings**, then **Apps**, and make a key. Copy it: it's shown once.
2. The address is the one you open Swarmer with, plus `/v1`. For example `http://192.168.1.20:8080/v1`, or `http://localhost:8080/v1` on the same computer.

| Model | Use it for |
|---|---|
| `swarmer-code` | Writing and changing code in an editor. One strong coding model, with the editor's own tools |
| `swarmer-team` | Big questions in a chat. Several models share the work, so the first words take longer |
| `swarmer` | Chooses between one model and a team |
| `swarmer-quick` | Short questions |
| `swarmer-private` | Only services marked private |

## VS Code's own chat

1. Press Ctrl + Shift + P and run **Chat: Manage Language Models**.
2. Choose **Add Models**, then **Custom Endpoint**. Name it Swarmer, paste the key and choose **Chat Completions**.
3. VS Code opens a file. Put this in its `"models"` list, with your address, and save:

```json
{
  "id": "swarmer-code",
  "name": "Swarmer Code",
  "url": "http://192.168.1.20:8080/v1/chat/completions",
  "toolCalling": true,
  "vision": false,
  "maxInputTokens": 100000,
  "maxOutputTokens": 8000
}
```

4. Pick **Swarmer Code** in the model list of the chat. If it isn't there, restart VS Code.

Microsoft describes this in [Add model providers](https://code.visualstudio.com/docs/agent-customization/model-providers). The names of the menus can change.

## Continue, for VS Code and JetBrains

Open `~/.continue/config.yaml` and use this, with your address and key:

```yaml
name: Swarmer
version: 1.0.0
schema: v1
models:
  - name: Swarmer
    provider: openai
    model: swarmer-code
    apiBase: http://192.168.1.20:8080/v1
    apiKey: swk-your-key
    roles: [chat, edit, apply]
    capabilities: [tool_use]
```

## Python

```python
from openai import OpenAI

swarmer = OpenAI(base_url="http://192.168.1.20:8080/v1", api_key="swk-your-key")
answer = swarmer.chat.completions.create(model="swarmer-team", messages=[{"role": "user", "content": "..."}])
print(answer.choices[0].message.content)
```

## Good to know

- **Your code is sent** to the AI services connected to Swarmer. Some free ones may keep it. Use `swarmer-private` for work that mustn't leave the services you marked private.
- An agent in an editor asks the model many times for one job. Free daily limits run out faster than in the chat.
- Files and commands are handled by the editor, which asks you there. Swarmer's own plugins and your uploaded files are never reachable this way.
- These conversations aren't saved in Swarmer. Their requests do show up under Usage.
- Not offered: suggestions while you type, pictures, and the settings `temperature` and `max_tokens`, which are ignored.
- If a key leaks, delete it in Settings, under Apps.

## Work on Swarmer itself in VS Code

Open the folder, run the task **Install Swarmer**, and choose `venv` as the Python interpreter. **Run Swarmer** and **Run the tests** are in the Run and Debug list.
