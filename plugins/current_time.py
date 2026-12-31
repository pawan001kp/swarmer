"""Tells the model what day and time it is."""
from datetime import datetime

NAME = "current_time"                      # what the model calls it
DESCRIPTION = "Get the current date and time."  # tells the model when to use it
GOES_ONLINE = False  # it stays on this computer, so private chats may use it
PARAMETERS = {"type": "object", "properties": {}}  # the inputs, as a JSON schema
ADMIN_ONLY = False   # True: only you can use it, friends can't
ASK_FIRST = False    # True: the page shows Allow / Don't allow. Use it for anything that sends, deletes or changes


async def run(ctx) -> str:
    return datetime.now().strftime("%A %d %B %Y, %H:%M")
