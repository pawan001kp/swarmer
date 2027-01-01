"""Looks a subject up on Wikipedia, in any of its languages."""
import re
from urllib.parse import quote

from plugins._online import fetch_json, online, short

NAME = "wikipedia"
DESCRIPTION = "Look up a subject on Wikipedia in any language. Returns the start of the best matching articles."
GOES_ONLINE = True
PARAMETERS = {"type": "object", "properties": {
    "query": {"type": "string"}, "language": {"type": "string", "description": "Code such as en, kn or hi"}}, "required": ["query"]}


@online("Wikipedia")
async def run(ctx, query: str, language: str = "en") -> str:
    language = str(language or "en").strip().lower()
    if not re.fullmatch(r"simple|[a-z]{2,3}(-[a-z]{2,10}){0,2}", language):  # it becomes part of the web address
        return "The language must be a code such as en, kn or hi."
    query = short(query, 200)
    if not query:
        return "Give something to look up."
    site = f"https://{language}.wikipedia.org"
    found = await fetch_json(ctx, site + "/w/api.php", {
        "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": query, "gsrlimit": 3,
        "prop": "extracts", "exintro": 1, "explaintext": 1, "exlimit": 3})
    pages = sorted(found.get("query", {}).get("pages", []), key=lambda p: p.get("index", 99))[:3]
    out = []
    for n, page in enumerate(pages):
        link = f"{site}/wiki/" + quote(short(page["title"], 250).replace(" ", "_"))
        ctx.links.add(link)  # so read_page may open the whole article
        out.append(f"{short(page['title'], 250)}\n{link}\n{short(page.get('extract'), 600 if n else 3000)}")
    return "\n\n".join(out) or "Nothing was found."
