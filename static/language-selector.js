// Enhances the <details> language menu in templates/_language_selector.html.
// Without JavaScript the menu still opens and every language still submits.

// Return to the page exactly as it is now, including state other scripts
// keep in the address bar (e.g. the task finder's current search).
document.querySelectorAll(".language-form").forEach(form => {
    form.addEventListener("submit", () => {
        const { pathname, search, hash } = window.location;
        form.elements.next.value = pathname + search + hash;
    });
});

document.querySelectorAll("[data-language-menu]").forEach(menu => {
    const trigger = menu.querySelector("summary");
    const options = Array.from(menu.querySelectorAll(".language-option"));
    const current = options.find(option => option.getAttribute("aria-current") === "true");
    let openedByKeyboard = false;

    function close({ focusTrigger = false } = {}) {
        if (!menu.open) return;
        menu.open = false;
        if (focusTrigger) trigger.focus();
    }

    trigger.addEventListener("keydown", event => {
        if (["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key)) {
            openedByKeyboard = true;
        }
        if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !menu.open) {
            event.preventDefault();
            menu.open = true;
        }
    });

    menu.addEventListener("toggle", () => {
        if (menu.open && openedByKeyboard) {
            (current || options[0]).focus();
        }
        openedByKeyboard = false;
    });

    menu.addEventListener("keydown", event => {
        if (!menu.open) return;
        const index = options.indexOf(document.activeElement);
        let next = null;

        if (event.key === "Escape") {
            event.preventDefault();
            close({ focusTrigger: true });
            return;
        }
        if (event.key === "ArrowDown") next = options[(index + 1) % options.length];
        if (event.key === "ArrowUp") next = options[(index - 1 + options.length) % options.length];
        if (event.key === "Home") next = options[0];
        if (event.key === "End") next = options[options.length - 1];

        if (next) {
            event.preventDefault();
            next.focus();
        }
    });

    // Close when focus or a click moves outside the menu.
    document.addEventListener("click", event => {
        if (!menu.contains(event.target)) close();
    });
    menu.addEventListener("focusout", event => {
        if (event.relatedTarget && !menu.contains(event.relatedTarget)) close();
    });

    options.forEach(option => {
        option.addEventListener("click", event => {
            if (option === current) {
                // Already in this language: just close, no reload.
                event.preventDefault();
                close({ focusTrigger: true });
                return;
            }
            menu.classList.add("is-switching");
            menu.setAttribute("aria-busy", "true");
            option.classList.add("is-loading");
        });
    });
});
