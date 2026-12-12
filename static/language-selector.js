// Apply the interface language as soon as it is picked; the form still
// works without JavaScript through its <noscript> submit button.
document.querySelectorAll("select[data-autosubmit]").forEach(select => {
    select.addEventListener("change", () => {
        if (select.form.requestSubmit) {
            select.form.requestSubmit();
        } else {
            select.form.submit();
        }
    });
});
