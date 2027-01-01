# What could come next

Ideas for later, most useful first. None of this is built yet. Pick one and open a pull request.

| Idea | Why | How hard |
|---|---|---|
| Measure answer quality with real models | Speed is measured in `bench.py`, quality is not. Ask the same 20 questions to the team and to one model, and let people pick blind | Small, needs keys |
| Learn from thumbs up and down | Models that get good marks for code would move up in the code list | Medium |
| Pictures in questions | Several free models can read images, such as a photo of a circuit or a whiteboard | Medium |
| Search in your own documents | Ask about a folder of PDF notes. Needs a small search index on the server | Medium |
| Scheduled questions | For example a summary of new papers every Monday | Medium |
| Try the code it writes | Run it in a locked-down container and let the checker see the error. Risky, so it must stay optional and off | Large |
| Edit an answer like a document | Change one paragraph and ask for a rewrite of only that part | Medium |
| Several servers as one | Let the old laptop and the Arduino UNO Q each take small jobs | Large |
