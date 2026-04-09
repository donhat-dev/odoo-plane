const statusBanner = document.getElementById("statusBanner");
const instanceGrid = document.getElementById("instanceGrid");
const refreshButton = document.getElementById("refreshButton");
const instanceCardTemplate = document.getElementById("instanceCardTemplate");

function showStatus(message, tone = "info") {
    statusBanner.hidden = false;
    statusBanner.textContent = message;
    statusBanner.dataset.tone = tone;
}

function clearStatus() {
    statusBanner.hidden = true;
    statusBanner.textContent = "";
    delete statusBanner.dataset.tone;
}

function formatCommits(commitMap) {
    return JSON.stringify(commitMap || {}, null, 2);
}

function createTagPill(text) {
    const pill = document.createElement("span");
    pill.className = "tag-pill";
    pill.textContent = text;
    return pill;
}

function normalizeComposeStatus(rawStatus) {
    const status = String(rawStatus || "").toLowerCase();
    if (!status) {
        return "unknown";
    }
    if (status === "idle" || status.includes("running")) {
        return "running";
    }
    if (["stopped", "exited", "dead", "created"].includes(status)) {
        return "stopped";
    }
    return status;
}

function shouldShowAction(action, composeStatus) {
    if (composeStatus === "running") {
        return action === "restart" || action === "down";
    }
    if (composeStatus === "stopped") {
        return action === "up";
    }
    return true;
}

async function fetchJson(url, options = {}) {
    const response = await fetch(url, {
        headers: {
            "Content-Type": "application/json",
        },
        ...options,
    });
    const payload = await response.json();
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.error || `Request failed (${response.status})`);
    }
    return payload;
}

async function loadInstances() {
    refreshButton.disabled = true;
    clearStatus();
    try {
        const payload = await fetchJson("/api/instances");
        const items = payload.items || payload.instances || [];
        renderInstances(items);
        if (items.length === 0) {
            showStatus("No managed instances found yet.", "warning");
        }
    } catch (error) {
        showStatus(error.message, "error");
        instanceGrid.replaceChildren();
    } finally {
        refreshButton.disabled = false;
    }
}

async function handleAction(instanceId, action) {
    showStatus(`Running '${action}' for ${instanceId}...`);
    try {
        await fetchJson(`/api/instances/${instanceId}/actions/${action}`, {
            method: "POST",
            body: JSON.stringify({ holder: "manual-ui" }),
        });
        showStatus(`Action '${action}' completed for ${instanceId}.`, "success");
        await loadInstances();
    } catch (error) {
        showStatus(error.message, "error");
    }
}

function renderInstances(items) {
    instanceGrid.replaceChildren();
    const fragment = document.createDocumentFragment();

    items.forEach((item) => {
        const node = instanceCardTemplate.content.cloneNode(true);
        const runtime = item.runtime || {};
        const metadata = item.metadata || {};
        const compose = item.compose || {};
        const composeStatus = normalizeComposeStatus(item.runtime_status || runtime.state);
        node.querySelector(".instance-name").textContent = item.name;
        node.querySelector(".instance-id").textContent = item.id;
        node.querySelector(".state-badge").textContent = composeStatus;
        node.querySelector(".state-badge").dataset.state = composeStatus;
        node.querySelector(".lock-value").textContent = item.lock || "free";
        node.querySelector(".holder-value").textContent = item.holder || "—";
        node.querySelector(".runtime-value").textContent = composeStatus;
        node.querySelector(".compose-value").textContent = compose.file || item.compose_file || "—";
        node.querySelector(".commit-block").textContent = formatCommits(metadata.commit);

        const tagList = node.querySelector(".tag-list");
        (item.tags || []).forEach((tag) => {
            tagList.appendChild(createTagPill(tag));
        });

        node.querySelectorAll("[data-action]").forEach((button) => {
            button.hidden = !shouldShowAction(button.dataset.action, composeStatus);
            button.addEventListener("click", () => handleAction(item.id, button.dataset.action));
        });

        fragment.appendChild(node);
    });

    instanceGrid.appendChild(fragment);
}

refreshButton.addEventListener("click", loadInstances);
loadInstances();
