"""Finds research papers on arXiv."""
import re
import xml.etree.ElementTree as ET

from plugins._online import fetch, online, short

NAME = "papers"
DESCRIPTION = "Find research papers on arXiv by topic, author or arXiv number. Cite only papers this returns."
GOES_ONLINE = True
PARAMETERS = {"type": "object", "properties": {"query": {"type": "string"}, "newest": {"type": "boolean", "description": "Newest first"}},
              "required": ["query"]}
ATOM = "{http://www.w3.org/2005/Atom}"
SMALL_WORDS = {"a", "an", "and", "andnot", "by", "for", "from", "in", "not", "of", "on", "or", "the", "to", "using", "with"}


@online("arXiv")
async def run(ctx, query: str, newest: bool = False) -> str:
    query = str(query)[:300]
    number = re.search(r"\b\d{4}\.\d{4,5}\b", query)
    words = [w for w in re.findall(r"\w+", query) if w.lower() not in SMALL_WORDS][:12]
    if not words:
        return "Give a topic to search for."
    ask = {"id_list": number[0]} if number else {"search_query": " AND ".join("all:" + w for w in words)}
    data = await fetch(ctx, "https://export.arxiv.org/api/query", {
        **ask, "max_results": 5, "sortBy": "submittedDate" if newest is True else "relevance"}, "application/atom+xml")
    text = data.decode("utf-8", "replace")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:  # arXiv never sends these, and they can make a small reply grow huge
        raise ValueError
    out = []
    for paper in ET.fromstring(text).findall(ATOM + "entry")[:5]:
        ident = re.search(r"arxiv\.org/abs/([\w./-]{5,40})$", paper.findtext(ATOM + "id", "").strip())
        if not ident:
            continue
        link = "https://arxiv.org/abs/" + ident[1]
        ctx.links.add(link)
        names = [short(a.findtext(ATOM + "name"), 60) for a in paper.findall(ATOM + "author")]
        people = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        out.append(f"{short(paper.findtext(ATOM + 'title'), 300)}\n{people} ({paper.findtext(ATOM + 'published', '')[:4]})\n{link}\n"
                   f"Abstract: {short(paper.findtext(ATOM + 'summary'), 700)}")
    return "\n\n".join(out) or "No papers were found. Try fewer or other words."
