// Turns a chat's messages into stops: one per question, each with its answer and the parts it was split into.
import { colourParts } from "./map.js";

const short = text => { const line = text.trim().replace(/\s+/g, " "); return line.length > 90 ? line.slice(0, 88).trimEnd() + "..." : line; };

export function toStops(chat) {
  const stops = [];
  for (const message of chat.messages) {
    if (message.role === "user") stops.push({ question: message, answer: null, label: short(message.content), parts: [], status: "failed" });
    else if (stops.length) stops.at(-1).answer = message;
  }
  stops.forEach((stop, n) => {
    const detail = stop.answer?.detail;
    if (detail) {
      stop.status = detail.failed ? "failed" : "done";
      // A run that was stopped leaves parts halfway or not begun. They will never move again.
      const settled = { done: "done", waiting: "skipped" };
      const parts = (detail.tasks || []).map(part => ({ ...part, status: settled[part.status] || "failed" }));
      if (parts.length > 1) stop.parts = colourParts(parts);
    } else if (chat.running && n === stops.length - 1) stop.status = "planning";
  });
  return stops;
}
