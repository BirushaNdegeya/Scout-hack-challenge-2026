(function (global) {
    "use strict";

    const ENTITY_DATA_TASK_TYPES = new Set(["missing_reference"]);
    const ENTITY_PROPERTY_BY_TASK_TYPE = {
        missing_reference: "P27"
    };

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
        const requiresPrerequisite = taskRequiresEntityData(task);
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
                <div class="task-editor-prerequisite" data-task-editor-prerequisite hidden>
                    <label for="${editorAttrId}-statement">Statement to reference</label>
                    <select id="${editorAttrId}-statement" name="statement" data-task-editor-statement></select>
                    <p class="task-editor-field-help">Select the statement that should receive the reference.</p>
                </div>
                <form class="task-editor-form" data-task-editor-form${requiresPrerequisite ? " hidden" : ""}>
                    <div class="task-editor-field">
                        <label for="${editorAttrId}-label">Task label</label>
                        <input id="${editorAttrId}-label" name="label" type="text" value="${escapeHtml(task.label || "")}">
                    </div>
                    <div class="task-editor-field">
                        <label for="${editorAttrId}-action">What to do</label>
                        <textarea id="${editorAttrId}-action" name="action" rows="2">${escapeHtml(task.action || "")}</textarea>
                    </div>
                    <div class="task-editor-field">
                        <label for="${editorAttrId}-hint">Where to look</label>
                        <textarea id="${editorAttrId}-hint" name="hint" rows="2">${escapeHtml(task.hint || "")}</textarea>
                    </div>
                    <div class="task-editor-actions">
                        <button type="submit" class="btn-primary task-editor-save">Save changes</button>
                        <button type="button" class="task-editor-cancel" data-task-editor-cancel>Cancel</button>
                    </div>
                </form>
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
        return (
            form.elements.label.value !== (task.label || "") ||
            form.elements.action.value !== (task.action || "") ||
            form.elements.hint.value !== (task.hint || "")
        );
    }

    function syncEditorFields(editor, task) {
        const form = editorForm(editor);
        if (!form || !task) return;
        form.elements.label.value = task.label || "";
        form.elements.action.value = task.action || "";
        form.elements.hint.value = task.hint || "";
    }

    function focusFirstEditorField(editor) {
        const field = editor.querySelector(
            "[data-task-editor-statement]:not([disabled]), input, textarea, button"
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
        return {
            label: form.elements.label.value.trim(),
            action: form.elements.action.value.trim(),
            hint: form.elements.hint.value.trim() || null
        };
    }

    function commitEditorForm(editor, task) {
        if (!editor || !task) return false;
        if (editor.dataset.prerequisiteState !== "ready") return false;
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
