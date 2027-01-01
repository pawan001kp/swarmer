"""Facts and the README of a public GitHub repository. Only reads, and has no account, so it can't see private ones."""
import re

from plugins._online import Refused, fetch, fetch_json, online, short

NAME = "github_repo"
DESCRIPTION = "Get the facts and README of a public GitHub repository."
GOES_ONLINE = True
PARAMETERS = {"type": "object", "properties": {"repo": {"type": "string", "description": "owner/name or its link"}}, "required": ["repo"]}
README = 7000


@online("GitHub")
async def run(ctx, repo: str) -> str:
    match = re.fullmatch(r"(?:https?://(?:www\.)?github\.com/)?([A-Za-z0-9][A-Za-z0-9-]{0,38})/([\w.-]{1,100}?)(?:\.git)?(?:/.*|[?#].*)?",
                         str(repo).strip()[:300], re.ASCII)
    if not match or not match[2].strip("."):
        return "Write the repository as owner/name."
    api = f"https://api.github.com/repos/{match[1]}/{match[2]}"
    try:
        x = await fetch_json(ctx, api)
        stars = x["stargazers_count"]
    except Refused as e:
        if e.status == 404:
            return "There is no public repository with that name."
        raise
    try:
        readme = (await fetch(ctx, api + "/readme", accept="application/vnd.github.raw+json")).decode("utf-8", "replace").strip()
    except Refused as e:
        readme = "There is none." if e.status == 404 else "It could not be read just now."
    link = f"https://github.com/{match[1]}/{match[2]}"
    ctx.links.add(link)
    facts = {"About": x.get("description"), "Language": x.get("language"), "Stars": stars, "Forks": x.get("forks_count"),
             "Open issues and pull requests": x.get("open_issues_count"), "Licence": (x.get("license") or {}).get("name"),
             "Topics": ", ".join(map(str, x.get("topics") or [])), "Created": str(x.get("created_at") or "")[:10],
             "Last push": str(x.get("pushed_at") or "")[:10], "Archived": "yes, no longer worked on" if x.get("archived") else ""}
    lines = [f"{k}: {short(v, 300)}" for k, v in facts.items() if v not in (None, "")]
    return (link + "\n" + "\n".join(lines) + "\n\nREADME:\n" + readme[:README]
            + ("\n[cut here, the README is longer]" if len(readme) > README else ""))
