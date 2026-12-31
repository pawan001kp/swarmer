"""Makes a PDF and reads it back with the read_file plugin, which opens PDFs in a separate process.

Run it with Swarm's own Python, from Swarm's folder:  python - < .github/pdf_check.py
"""
import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from swarm.export import to_pdf
from swarm.tools import Tools

with tempfile.TemporaryDirectory() as folder:
    Path(folder, "a b.pdf").write_bytes(to_pdf("Swarm can read this."))
    who = SimpleNamespace(user={"id": 1, "admin": 1}, private=False, files=Path(folder))
    text = asyncio.run(Tools().run("read_file", json.dumps({"name": "a b.pdf"}), who, None))
print(text)
assert "Swarm can read this." in text
