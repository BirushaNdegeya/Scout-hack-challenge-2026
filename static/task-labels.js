// Shared helpers for showing Wikidata item labels in the interface language.
// Loaded in <head> so the page scripts below can use window.ScoutLabels.
window.ScoutLabels = (() => {
    const script = document.currentScript;
    const fallbackTitle = (script && script.dataset.fallbackTitle) || "";

    function escapeAttr(value) {
        return String(value ?? "").replace(/[&<>"']/g, ch => ({
            "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
        }[ch]));
    }

    // Labels are requested in the interface language; the API validates it
    // and falls back (mul -> English -> QID) when no label exists.
    function language() {
        return document.documentElement.lang || "en";
    }

    function withLanguage(path) {
        const url = new URL(path, window.location.origin);
        url.searchParams.set("lang", language());
        return url.pathname + url.search;
    }

    // Attributes for the element showing a label: its real language, so
    // screen readers pronounce it correctly, and dir="auto" for RTL scripts.
    function titleAttributes(task) {
        const code = task.labelLanguage;
        const lang = code && code !== "mul" ? ` lang="${escapeAttr(code)}"` : "";
        return `${lang} dir="auto"`;
    }

    // A small code badge (e.g. "EN") when the label had to fall back to
    // another language. "mul" labels are language-neutral, so no badge.
    function fallbackBadge(task) {
        const code = task.labelLanguage;
        if (!code || code === "mul" || code === language()) return "";
        return ` <span class="label-fallback" lang="${escapeAttr(language())}"`
            + ` title="${escapeAttr(fallbackTitle)}">${escapeAttr(code.toUpperCase())}</span>`;
    }

    return { language, withLanguage, titleAttributes, fallbackBadge };
})();
