# Security

## Report a problem

Please don't open a public issue for a way to reach someone else's account, chats, files or keys. On the project's GitHub page, open the **Security** tab and choose **Report a vulnerability**. Say what you did, what happened and which version you used. This is a small project run by one person, so there is no bounty and no promised reply time. Only the newest version gets fixes.

## What Swarmer protects

- **Accounts.** Passwords are stored only as salted scrypt hashes. After several wrong passwords, sign-in stops for 10 minutes. Sign-in cookies can't be read by scripts, and other websites can't act with them.
- **The first account.** From another device, making it needs the setup code shown in Swarmer's window, so someone on your network can't take over a new server.
- **Chats and files.** Each person sees only their own, and chats shared with them.
- **API keys.** Keys saved in the browser are encrypted in the database and never shown again. Each is sent only to its own service.
- **The page.** Model answers are shown as text and never run as code in your browser. The page loads nothing from other sites.
- **Keys for other programs.** Each is shown once and stored only as a fingerprint. It can ask questions at `/v1`, and can't open chats, files, plugins or settings.
- **Web pages models read.** A model can open only links you gave or a search returned, and no addresses inside your network.

## What it doesn't protect

- **The connection is plain http.** Anyone who can watch the network can read passwords and chats. Use it on a home network you trust or through Tailscale, which encrypts the traffic. Don't use it on public Wi-Fi, and never open its port to the internet. If you know how to run a reverse proxy with https, put Swarmer behind one and set `SWARM_HOST=127.0.0.1`. Make the owner's account before you add the proxy.
- **The computer itself.** Whoever can read the `data` folder has every chat, and the key that opens the saved API keys is in the same folder. A key in `.env` is plain text. Encrypt the disk if the computer could be stolen.
- **MCP servers are programs.** One can do anything your user account can. Only a file on the server adds one, never the web page, and Swarmer asks before using its tools unless you marked them as trusted.
- **Plugins have full access.** A plugin can read, change and delete anything your user account can. Only add code you have read.
- **AI services see what you send.** Free tiers may keep your prompts, train on them or let people review them. Private mode only narrows down which services are used.
- **Models can be tricked.** Text in a web page or file can mislead a model. The link rule above, and the Allow question before plugins that change things, reduce the damage. They can't rule it out.
- **The owner is trusted.** The owner can add and remove people, and can read the database.

## If a key leaks

Delete it on the service's own website first, then make a new one. If it was ever committed to Git, deleting the file isn't enough, because the history keeps it.
