(function (global) {
    "use strict";

    const ENTITY_DATA_TASK_TYPES = new Set(["missing_reference"]);
    const ENTITY_PROPERTY_BY_TASK_TYPE = {
        missing_reference: "P27"
    };
    const COMMON_TASK_FIELDS = [
        {
            name: "label",
            label: "Task label",
            type: "text",
            required: true,
            help: "Shown as the task title in results."
        },
        {
            name: "action",
            label: "What to do",
            type: "textarea",
            rows: 2,
            required: true,
            help: "Guidance shown to editors working on this task."
        },
        {
            name: "hint",
            label: "Where to look",
            type: "textarea",
            rows: 2,
            required: false,
            help: "Optional suggestions for finding a reliable source."
        }
    ];
    const TASK_FORM_PROFILES = {
        missing_birthdate: {
            fields: [
                COMMON_TASK_FIELDS[0],
                {
                    ...COMMON_TASK_FIELDS[1],
                    help: (
                        "Tell editors which birth date to add and that it " +
                        "needs a reliable source."
                    )
                },
                COMMON_TASK_FIELDS[2]
            ]
        },
        missing_reference: {
            fields: [
                {
                    name: "statement",
                    label: "Statement to reference",
                    type: "select",
                    required: true,
                    prerequisite: true,
                    help: "Select the statement that should receive the reference.",
                    requiredMessage: "Select a statement to reference."
                },
                ...COMMON_TASK_FIELDS
            ]
        }
    };
    const DEFAULT_TASK_FORM_PROFILE = { fields: COMMON_TASK_FIELDS };

    let pendingClose = null;

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, ch => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        }[ch]));
    }

    function taskRequiresEntityData(task) {
        return Boolean(task && ENTITY_DATA_TASK_TYPES.has(task.taskType));
    }

    function formProfileForTask(task) {
        if (
            task &&
            Object.prototype.hasOwnProperty.call(
                TASK_FORM_PROFILES,
                task.taskType
            )
        ) {
            return TASK_FORM_PROFILES[task.taskType];
        }
        return DEFAULT_TASK_FORM_PROFILE;
    }

    function formFieldsForTask(task) {
        const values = {
            label: task ? (task.label || "") : "",
            action: task ? (task.action || "") : "",
            hint: task ? (task.hint || "") : "",
            statement: ""
        };
        return formProfileForTask(task).fields.map(field => ({
            ...field,
            value: values[field.name] || ""
        }));
    }

    function renderFormField(field, editorAttrId) {
        const fieldId = `${editorAttrId}-${field.name}`;
        const helpId = field.help ? `${fieldId}-help` : "";
        const errorId = `${fieldId}-error`;
        const describedBy = [helpId, errorId].filter(Boolean).join(" ");
        const required = Boolean(field.required);
        const requiredMarkup = required
            ? ' <span class="task-editor-required" aria-hidden="true">*</span>' +
              '<span class="sr-only"> (required)</span>'
            : "";
        const requiredAttrs = required
            ? ' required aria-required="true"'
            : "";
        const describedAttrs = describedBy
            ? ` aria-describedby="${describedBy}"`
            : "";
        const classes = ["task-editor-field"];
        if (field.prerequisite) classes.push("task-editor-prerequisite");
        const prerequisiteAttrs = field.prerequisite
            ? " data-task-editor-prerequisite hidden"
            : "";
        let control;
        if (field.type === "textarea") {
            control = (
                `<textarea id="${fieldId}" name="${field.name}" ` +
                `rows="${field.rows || 2}"${requiredAttrs}${describedAttrs}>` +
                `${escapeHtml(field.value)}</textarea>`
            );
        } else if (field.type === "select") {
            control = (
                `<select id="${fieldId}" name="${field.name}" ` +
                `data-task-editor-statement${requiredAttrs}${describedAttrs}>` +
                "</select>"
            );
        } else {
            control = (
                `<input id="${fieldId}" name="${field.name}" type="text" ` +
                `value="${escapeHtml(field.value)}"${requiredAttrs}` +
                `${describedAttrs}>`
            );
        }
        const help = field.help
            ? `<p class="task-editor-field-help" id="${helpId}">` +
              `${escapeHtml(field.help)}</p>`
            : "";
        return `
            <div class="${classes.join(" ")}" data-task-editor-field="${escapeHtml(field.name)}"${prerequisiteAttrs}>
                <label for="${fieldId}">${escapeHtml(field.label)}${requiredMarkup}</label>
                ${control}
                ${help}
                <p class="task-editor-field-error" id="${errorId}" data-field-error="${escapeHtml(field.name)}" role="alert" hidden></p>
            </div>`;
    }

    function renderFormScaffold(task, editorAttrId) {
        const requiresPrerequisite = taskRequiresEntityData(task);
        const fields = formFieldsForTask(task);
        return `
                <form class="task-editor-form" data-task-editor-form data-submitting="false" novalidate${requiresPrerequisite ? " hidden" : ""}>
                    <div class="task-editor-validation" data-task-editor-validation role="alert" aria-live="assertive" tabindex="-1" hidden></div>
                    ${fields.map(field => renderFormField(field, editorAttrId)).join("")}
                    <div class="task-editor-actions">
                        <button type="submit" class="btn-primary task-editor-save" data-task-editor-submit>Save changes</button>
                        <button type="button" class="task-editor-cancel" data-task-editor-cancel>Cancel</button>
                    </div>
                </form>`;
    }

    function editorId(task) {
        const safeQid = String(task.qid || "").replace(
            /[^A-Za-z0-9_-]/g,
            "-"
        );
        const safeType = String(task.taskType || "").replace(
            /[^A-Za-z0-9_-]/g,
            "-"
        );
        return `task-editor-${safeQid}-${safeType}`;
    }

    function triggerMarkup(task) {
        const editorIdValue = editorId(task);
        const label = escapeHtml(task.label || task.qid);
        const taskType = escapeHtml(task.taskType);
        return (
            `<button type="button" class="task-edit" data-task-edit ` +
            `data-task-type="${taskType}" data-task-qid="${escapeHtml(task.qid)}" ` +
            `aria-controls="${escapeHtml(editorIdValue)}" aria-expanded="false" ` +
            `aria-label="Edit task: ${taskType} for ${label}">` +
            "Edit task</button>"
        );
    }

    function editorMarkup(task, options = {}) {
        const editorIdValue = options.editorId || editorId(task);
        const label = escapeHtml(task.label || task.qid);
        const taskType = escapeHtml(task.taskType);
        const editorAttrId = escapeHtml(editorIdValue);
        return `
            <section class="task-editor" id="${editorAttrId}" data-task-editor data-task-type="${taskType}" data-task-qid="${escapeHtml(task.qid)}" role="region" aria-label="Edit task: ${taskType} for ${label}" hidden>
                <h3 class="task-editor-heading">Edit task: ${taskType}</h3>
                <p class="task-editor-meta"><code>${escapeHtml(task.qid)}</code> · ${escapeHtml(task.property || "")}</p>
                <div class="task-editor-loading" data-task-editor-loading role="status" aria-live="polite" hidden>
                    <span class="task-editor-spinner" aria-hidden="true"></span>
                    <div>
                        <p class="task-editor-loading-title">Loading task data…</p>
                        <p class="task-editor-loading-detail" data-task-editor-loading-detail>Fetching current Wikidata information.</p>
                    </div>
                </div>
                <div class="task-editor-error" data-task-editor-error role="alert" hidden>
                    <p data-task-editor-error-message>Could not load current Wikidata data for this task.</p>
                    <button type="button" class="task-editor-retry" data-task-editor-retry>Retry</button>
                </div>
                ${renderFormScaffold(task, editorAttrId)}
            </section>`;
    }

    function overlayMarkup() {
        return `
        <div class="task-discard-overlay" data-task-discard-overlay hidden>
            <div class="task-discard-dialog" role="alertdialog" aria-modal="true" aria-labelledby="taskDiscardTitle" aria-describedby="taskDiscardDescription">
                <h2 id="taskDiscardTitle">Discard unsaved changes?</h2>
                <p id="taskDiscardDescription">You have unsaved changes to this task. Closing the editor will discard them.</p>
                <div class="task-discard-actions">
                    <button type="button" class="btn-primary" data-task-discard-continue>Continue editing</button>
                    <button type="button" class="task-discard-danger" data-task-discard-confirm>Discard changes</button>
                </div>
            </div>
        </div>`;
    }

    function ensureOverlay() {
        let overlay = document.querySelector("[data-task-discard-overlay]");
        if (!overlay) {
            const wrapper = document.createElement("div");
            wrapper.innerHTML = overlayMarkup();
            overlay = wrapper.firstElementChild;
            document.body.appendChild(overlay);
        }
        if (overlay.dataset.scoutBound === "true") return overlay;
        overlay.dataset.scoutBound = "true";
        overlay.addEventListener("click", function (event) {
            if (event.target === overlay) continueEditing();
        });
        const continueButton = overlay.querySelector(
            "[data-task-discard-continue]"
        );
        if (continueButton) {
            continueButton.addEventListener("click", continueEditing);
        }
        const discardButton = overlay.querySelector(
            "[data-task-discard-confirm]"
        );
        if (discardButton) {
            discardButton.addEventListener("click", confirmDiscard);
        }
        return overlay;
    }

    function editorForm(editor) {
        return editor ? editor.querySelector("[data-task-editor-form]") : null;
    }

    function isEditorDirty(editor, task) {
        const form = editorForm(editor);
        if (!form || !task) return false;
        return ["label", "action", "hint"].some(name => {
            const control = form.elements[name];
            return Boolean(control) && control.value !== (task[name] || "");
        });
    }

    function syncEditorFields(editor, task) {
        const form = editorForm(editor);
        if (!form || !task) return;
        ["label", "action", "hint"].forEach(name => {
            const control = form.elements[name];
            if (control) control.value = task[name] || "";
        });
    }

    function clearEditorValidation(editor) {
        const summary = editor ? editor.querySelector(
            "[data-task-editor-validation]"
        ) : null;
        if (summary) {
            summary.hidden = true;
            summary.replaceChildren();
        }
        if (!editor) return;
        Array.from(
            editor.querySelectorAll("[data-task-editor-field]")
        ).forEach(field => {
            field.classList.remove("is-invalid");
            const error = field.querySelector("[data-field-error]");
            if (error) {
                error.hidden = true;
                error.textContent = "";
            }
            const control = field.querySelector("input, textarea, select");
            if (control) control.removeAttribute("aria-invalid");
        });
    }

    function setFieldValidationError(editor, field, message) {
        const wrapper = editor.querySelector(
            `[data-task-editor-field="${field.name}"]`
        );
        if (!wrapper) return;
        wrapper.classList.add("is-invalid");
        const control = wrapper.querySelector("input, textarea, select");
        if (control) control.setAttribute("aria-invalid", "true");
        const error = wrapper.querySelector("[data-field-error]");
        if (error) {
            error.textContent = message;
            error.hidden = false;
        }
    }

    function validateEditorForm(editor, task) {
        clearEditorValidation(editor);
        const form = editorForm(editor);
        if (!form) return false;
        const fields = formFieldsForTask(task || {
            taskType: editor.dataset.taskType || ""
        });
        const messages = [];
        fields.forEach(field => {
            if (!field.required) return;
            const control = form.elements[field.name];
            if (!control) return;
            if (!String(control.value || "").trim()) {
                const message = (
                    field.requiredMessage || `${field.label} is required.`
                );
                setFieldValidationError(editor, field, message);
                messages.push(message);
            }
        });
        if (!messages.length) return true;
        const summary = editor.querySelector("[data-task-editor-validation]");
        if (summary) {
            summary.replaceChildren();
            const intro = document.createElement("p");
            intro.textContent = "Please fix the following before saving:";
            summary.appendChild(intro);
            const list = document.createElement("ul");
            messages.forEach(message => {
                const item = document.createElement("li");
                item.textContent = message;
                list.appendChild(item);
            });
            summary.appendChild(list);
            summary.hidden = false;
            summary.focus({ preventScroll: true });
        }
        return false;
    }

    function setEditorSubmitting(editor, submitting) {
        const value = submitting ? "true" : "false";
        editor.dataset.submitting = value;
        const form = editorForm(editor);
        if (!form) return;
        form.dataset.submitting = value;
        form.setAttribute("aria-busy", submitting ? "true" : "false");
        const submitButton = form.querySelector(
            "[data-task-editor-submit]"
        );
        if (submitButton) {
            submitButton.disabled = (
                submitting || editor.dataset.prerequisiteState !== "ready"
            );
            submitButton.textContent = submitting ? "Saving…" : "Save changes";
            submitButton.setAttribute(
                "aria-busy",
                submitting ? "true" : "false"
            );
        }
    }

    function clearFieldError(control) {
        if (!control || !control.closest) return;
        const field = control.closest("[data-task-editor-field]");
        if (!field) return;
        field.classList.remove("is-invalid");
        const error = field.querySelector("[data-field-error]");
        if (error) {
            error.hidden = true;
            error.textContent = "";
        }
        control.removeAttribute("aria-invalid");
        const form = control.form;
        if (form && !form.querySelector("[data-task-editor-field].is-invalid")) {
            const summary = form.querySelector(
                "[data-task-editor-validation]"
            );
            if (summary) {
                summary.hidden = true;
                summary.replaceChildren();
            }
        }
    }

    function focusFirstEditorField(editor) {
        const field = editor.querySelector(
            "[data-task-editor-statement]:not([disabled]), " +
            "input, textarea, [data-task-editor-submit]"
        );
        if (field && !field.disabled && !field.hidden) {
            field.focus({ preventScroll: true });
        }
    }

    function closeEditor(trigger, editor, options = {}) {
        const restoreScroll = options.restoreScroll !== false;
        let scrollTarget = null;
        if (editor) {
            editor.hidden = true;
            if (restoreScroll && editor.dataset.returnScroll !== undefined) {
                const target = Number(editor.dataset.returnScroll);
                if (Number.isFinite(target)) scrollTarget = target;
                delete editor.dataset.returnScroll;
            }
        }
        if (trigger) {
            trigger.setAttribute("aria-expanded", "false");
            trigger.focus({ preventScroll: true });
        }
        if (scrollTarget !== null) {
            window.scrollTo({
                top: scrollTarget,
                left: 0,
                behavior: "instant"
            });
        }
    }

    function setPrerequisiteState(editor, state, required) {
        editor.dataset.prerequisiteState = state;
        editor.dataset.prerequisiteRequired = required ? "true" : "false";
        const loading = editor.querySelector("[data-task-editor-loading]");
        const error = editor.querySelector("[data-task-editor-error]");
        const prerequisite = editor.querySelector(
            "[data-task-editor-prerequisite]"
        );
        const form = editorForm(editor);
        if (loading) loading.hidden = state !== "loading";
        if (error) error.hidden = state !== "error";
        if (form) {
            form.hidden = state !== "ready";
            Array.from(form.querySelectorAll(
                "input, textarea, select, button"
            )).forEach(control => {
                control.disabled = state !== "ready";
            });
        }
        if (prerequisite) {
            prerequisite.hidden = !(state === "ready" && required);
        }
        setEditorSubmitting(editor, false);
        editor.setAttribute(
            "aria-busy",
            state === "loading" ? "true" : "false"
        );
    }

    function statementOptionLabel(statement, index) {
        const statementId = (
            statement && statement.id
                ? statement.id
                : `statement-${index + 1}`
        );
        const snak = statement && statement.mainsnak;
        const dataValue = snak && snak.datavalue
            ? snak.datavalue.value
            : null;
        let valueLabel = "";
        if (dataValue && typeof dataValue === "object" && dataValue.id) {
            valueLabel = dataValue.id;
        } else if (typeof dataValue === "string") {
            valueLabel = dataValue;
        }
        return valueLabel ? `${statementId} — ${valueLabel}` : statementId;
    }

    function populateStatementSelect(editor, task, entity) {
        const select = editor.querySelector("[data-task-editor-statement]");
        const prerequisite = editor.querySelector(
            "[data-task-editor-prerequisite]"
        );
        if (!select || !prerequisite) return;
        const propertyId = ENTITY_PROPERTY_BY_TASK_TYPE[task.taskType];
        const claims = (
            entity && entity.claims && typeof entity.claims === "object"
                ? entity.claims
                : {}
        );
        const statements = (
            propertyId && Array.isArray(claims[propertyId])
                ? claims[propertyId]
                : []
        );
        select.replaceChildren();
        if (!statements.length) {
            const option = document.createElement("option");
            option.value = "";
            option.textContent = "No statements available";
            select.appendChild(option);
            select.disabled = true;
        } else {
            statements.forEach((statement, index) => {
                const option = document.createElement("option");
                option.value = (
                    statement && statement.id
                        ? statement.id
                        : `statement-${index + 1}`
                );
                option.textContent = statementOptionLabel(statement, index);
                select.appendChild(option);
            });
            select.disabled = false;
        }
        prerequisite.hidden = false;
    }

    function loadEditorPrerequisite(editor, task, options = {}) {
        if (!editor || !task) return Promise.resolve(false);
        clearEditorValidation(editor);
        const required = taskRequiresEntityData(task);
        setPrerequisiteState(editor, required ? "loading" : "ready", required);
        if (!required) {
            if (options.focusFirst !== false) focusFirstEditorField(editor);
            return Promise.resolve(true);
        }

        const requestId = String(
            (Number(editor.dataset.entityRequestId) || 0) + 1
        );
        editor.dataset.entityRequestId = requestId;
        const loadingDetail = editor.querySelector(
            "[data-task-editor-loading-detail]"
        );
        if (loadingDetail) {
            loadingDetail.textContent = (
                `Loading current Wikidata statement data for ` +
                `${task.taskType} (${task.qid})…`
            );
        }
        const errorMessage = editor.querySelector(
            "[data-task-editor-error-message]"
        );
        if (errorMessage) errorMessage.textContent = "";

        return fetch(`/api/tasks/entities/${encodeURIComponent(task.qid)}`, {
            headers: { Accept: "application/json" }
        })
            .then(async response => {
                let payload = null;
                try {
                    payload = await response.json();
                } catch (error) {
                    payload = null;
                }
                if (!response.ok) {
                    const detail = (
                        payload && payload.error
                            ? payload.error
                            : `Request failed (${response.status}).`
                    );
                    throw new Error(detail);
                }
                if (!payload || typeof payload !== "object") {
                    throw new Error("Empty Wikidata response.");
                }
                return payload;
            })
            .then(payload => {
                if (
                    editor.hidden ||
                    editor.dataset.entityRequestId !== requestId
                ) {
                    return false;
                }
                const entity = (
                    payload.entity && typeof payload.entity === "object"
                        ? payload.entity
                        : payload
                );
                setPrerequisiteState(editor, "ready", true);
                populateStatementSelect(editor, task, entity);
                if (options.focusFirst !== false) {
                    focusFirstEditorField(editor);
                }
                if (options.onReady) options.onReady(editor, task);
                return true;
            })
            .catch(error => {
                if (
                    editor.hidden ||
                    editor.dataset.entityRequestId !== requestId
                ) {
                    return false;
                }
                const detail = (
                    error && error.message
                        ? error.message
                        : "Please try again."
                );
                if (errorMessage) {
                    errorMessage.textContent = (
                        `Could not load current Wikidata data for ` +
                        `${task.taskType} (${task.qid}). ${detail}`
                    );
                }
                setPrerequisiteState(editor, "error", true);
                const retry = editor.querySelector(
                    "[data-task-editor-retry]"
                );
                if (retry) retry.focus({ preventScroll: true });
                if (options.onError) options.onError(editor, task, error);
                return false;
            });
    }

    function readEditorValues(form) {
        const value = name => (
            form.elements[name] ? form.elements[name].value.trim() : ""
        );
        return {
            label: value("label"),
            action: value("action"),
            hint: value("hint") || null
        };
    }

    function commitEditorForm(editor, task) {
        if (!editor || !task) return false;
        if (editor.dataset.submitting === "true") return false;
        if (editor.dataset.prerequisiteState !== "ready") return false;
        if (!validateEditorForm(editor, task)) return false;
        setEditorSubmitting(editor, true);
        const form = editorForm(editor);
        if (!form) return false;
        const values = readEditorValues(form);
        task.label = values.label || task.qid;
        task.action = values.action || task.action || "";
        task.hint = values.hint;
        return true;
    }

    function syncAccessibleLabels(editor, trigger, task) {
        const label = `Edit task: ${task.taskType} for ${task.label || task.qid}`;
        if (trigger) trigger.setAttribute("aria-label", label);
        if (editor) editor.setAttribute("aria-label", label);
    }

    function showDiscardConfirmation(trigger, editor, task, intent, close) {
        pendingClose = { trigger, editor, task, intent, close };
        const overlay = ensureOverlay();
        overlay.hidden = false;
        const continueButton = overlay.querySelector(
            "[data-task-discard-continue]"
        );
        if (continueButton) continueButton.focus({ preventScroll: true });
    }

    function hideDiscardConfirmation() {
        const overlay = document.querySelector("[data-task-discard-overlay]");
        if (overlay) overlay.hidden = true;
    }

    function hasPendingDiscard() {
        return Boolean(pendingClose);
    }

    function continueEditing() {
        const pending = pendingClose;
        pendingClose = null;
        hideDiscardConfirmation();
        if (pending && pending.editor && !pending.editor.hidden) {
            const firstField = pending.editor.querySelector(
                "input, textarea, button"
            );
            if (firstField && !firstField.disabled) {
                firstField.focus({ preventScroll: true });
            }
        }
    }

    function confirmDiscard() {
        const pending = pendingClose;
        pendingClose = null;
        hideDiscardConfirmation();
        if (!pending) return;
        const intent = { ...(pending.intent || {}), discarded: true };
        if (typeof pending.close === "function") {
            pending.close(
                pending.trigger,
                pending.editor,
                pending.task,
                intent
            );
        }
    }

    function requestClose(trigger, editor, task, intent, close) {
        if (editor && isEditorDirty(editor, task)) {
            showDiscardConfirmation(trigger, editor, task, intent, close);
            return false;
        }
        if (typeof close === "function") {
            close(trigger, editor, task, intent || {});
        }
        return true;
    }

    function mountSingle(options) {
        const task = options.task;
        const trigger = options.trigger;
        const container = options.editorContainer;
        if (!task || !trigger || !container) return null;
        ensureOverlay();
        const editorIdValue = (
            options.editorId ||
            trigger.getAttribute("aria-controls") ||
            editorId(task)
        );
        trigger.setAttribute("aria-controls", editorIdValue);
        container.innerHTML = editorMarkup(task, { editorId: editorIdValue });
        const editor = document.getElementById(editorIdValue);
        let isOpen = false;

        function finishClose() {
            closeEditor(trigger, editor);
            trigger.setAttribute("aria-expanded", "false");
            isOpen = false;
            if (options.onClose) options.onClose();
        }

        function requestEditorClose(intent) {
            requestClose(
                trigger,
                editor,
                task,
                intent,
                function () { finishClose(); }
            );
        }

        function openEditor() {
            syncEditorFields(editor, task);
            editor.dataset.returnScroll = String(window.scrollY);
            editor.hidden = false;
            trigger.setAttribute("aria-expanded", "true");
            isOpen = true;
            loadEditorPrerequisite(editor, task);
            if (options.onOpen) options.onOpen(editor, task);
        }

        trigger.addEventListener("click", function (event) {
            event.preventDefault();
            if (isOpen) {
                requestEditorClose({ source: "toggle" });
            } else {
                openEditor();
            }
        });

        container.addEventListener("click", function (event) {
            const retry = event.target.closest("[data-task-editor-retry]");
            if (retry) {
                event.preventDefault();
                loadEditorPrerequisite(editor, task);
                return;
            }
            const cancel = event.target.closest("[data-task-editor-cancel]");
            if (cancel) {
                event.preventDefault();
                requestEditorClose({ source: "cancel" });
            }
        });

        container.addEventListener("input", function (event) {
            clearFieldError(event.target);
        });

        container.addEventListener("change", function (event) {
            clearFieldError(event.target);
        });

        container.addEventListener("submit", function (event) {
            const form = event.target.closest("[data-task-editor-form]");
            if (!form) return;
            event.preventDefault();
            if (!commitEditorForm(editor, task)) return;
            syncAccessibleLabels(editor, trigger, task);
            if (options.onSave) options.onSave(task, editor);
            finishClose();
        });

        document.addEventListener("keydown", function (event) {
            if (event.key !== "Escape") return;
            if (hasPendingDiscard()) {
                event.preventDefault();
                continueEditing();
                return;
            }
            if (!isOpen || editor.hidden) return;
            event.preventDefault();
            requestEditorClose({ source: "escape" });
        });

        return {
            editor,
            trigger,
            task,
            open: openEditor,
            close: function () {
                if (isOpen) finishClose();
            }
        };
    }

    global.ScoutTaskEditor = {
        escapeHtml,
        taskRequiresEntityData,
        editorId,
        triggerMarkup,
        editorMarkup,
        formProfileForTask,
        formFieldsForTask,
        renderFormScaffold,
        validateEditorForm,
        clearEditorValidation,
        clearFieldError,
        setEditorSubmitting,
        ensureOverlay,
        isEditorDirty,
        syncEditorFields,
        closeEditor,
        setPrerequisiteState,
        populateStatementSelect,
        loadEditorPrerequisite,
        readEditorValues,
        commitEditorForm,
        syncAccessibleLabels,
        requestClose,
        hasPendingDiscard,
        continueEditing,
        mountSingle
    };

    if (document.body) {
        ensureOverlay();
    } else {
        document.addEventListener("DOMContentLoaded", ensureOverlay);
    }
})(window);
