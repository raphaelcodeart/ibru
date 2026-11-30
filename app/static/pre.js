// Runs before the page is drawn: restores the collapsed sidebar without a flash.
try { if (localStorage.getItem("ibru-side") === "1") document.documentElement.classList.add("side-mini"); } catch (e) { /* private mode */ }
