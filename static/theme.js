// Runs before the page is drawn, so a saved look never flashes. Black unless this device chose something else.
try { const t = localStorage.getItem("theme"); if (t === "light" || t === "auto") document.documentElement.dataset.theme = t; } catch {}
