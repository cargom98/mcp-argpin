(() => {
  const token = window.ARGPIN_TOKEN;
  const search = document.getElementById("search");
  const suggestedOnly = document.getElementById("suggested-only");
  const review = document.getElementById("review");
  const summary = document.getElementById("selection-summary");
  const dialog = document.getElementById("confirm");
  const confirmList = document.getElementById("confirm-list");
  const confirmError = document.getElementById("confirm-error");
  const confirmSave = document.getElementById("confirm-save");
  const toast = document.getElementById("toast");

  function rows() {
    return Array.from(document.querySelectorAll(".arg"));
  }

  function selectedChanges() {
    const pins = [];
    const unpins = [];
    const seenPins = new Set();
    const seenUnpins = new Set();
    for (const row of rows()) {
      const toggle = row.querySelector(".pin-toggle");
      const valueInput = row.querySelector(".pin-value");
      const scope = row.querySelector(".pin-scope");
      if (!toggle || toggle.disabled) continue;
      const server = row.dataset.server;
      const arg = row.dataset.arg;
      const chosenTool = scope && scope.value ? scope.value : "*";
      const originalScope = scope?.dataset.original || chosenTool;
      const originalValue = valueInput?.dataset.original || "";
      const value = valueInput ? valueInput.value : "";
      const wasPinned = row.dataset.pinned === "true";
      const pinKey = `${server}::${chosenTool}::${arg}`;
      const unpinKey = `${server}::${originalScope}::${arg}`;
      if (toggle.checked) {
        const unchanged = wasPinned && chosenTool === originalScope && value === originalValue;
        if (!unchanged && !seenPins.has(pinKey)) {
          seenPins.add(pinKey);
          pins.push({
            server,
            tool: chosenTool,
            arg,
            value,
            type: row.dataset.type || "any",
          });
        }
        if (wasPinned && chosenTool !== originalScope && !seenUnpins.has(unpinKey)) {
          seenUnpins.add(unpinKey);
          unpins.push({ server, tool: originalScope, arg });
        }
      } else if (wasPinned && !seenUnpins.has(unpinKey)) {
        seenUnpins.add(unpinKey);
        unpins.push({ server, tool: originalScope, arg });
      }
    }
    return { pins, unpins };
  }

  function refreshSummary() {
    const { pins, unpins } = selectedChanges();
    const missing = pins.filter((item) => String(item.value).trim() === "");
    const count = pins.length + unpins.length;
    review.disabled = count === 0 || missing.length > 0;
    if (count === 0) {
      summary.textContent = "No pin changes selected.";
    } else if (missing.length > 0) {
      summary.textContent = "Enter a value for every selected pin.";
    } else {
      summary.textContent = `${pins.length} pin(s) to save, ${unpins.length} to remove.`;
    }
  }

  function applyFilters() {
    const query = (search.value || "").trim().toLowerCase();
    const onlySuggested = suggestedOnly.checked;
    for (const tool of document.querySelectorAll(".tool")) {
      let visibleArgs = 0;
      const args = tool.querySelectorAll(".arg");
      for (const row of args) {
        const hay = `${tool.dataset.tool} ${row.dataset.arg} ${row.dataset.server}`.toLowerCase();
        const matchesQuery = !query || hay.includes(query);
        const matchesSuggested = !onlySuggested || row.dataset.suggested === "true";
        const show = matchesQuery && matchesSuggested;
        row.classList.toggle("hidden", !show);
        if (show) visibleArgs += 1;
      }
      const toolName = (tool.dataset.tool || "").toLowerCase();
      const emptyToolVisible = args.length === 0 && !onlySuggested && (!query || toolName.includes(query));
      tool.classList.toggle("hidden", visibleArgs === 0 && !emptyToolVisible);
    }
  }

  document.querySelectorAll(".server-link").forEach((button) => {
    button.addEventListener("click", () => {
      const name = button.dataset.server;
      document.querySelectorAll(".server-link").forEach((item) => item.classList.toggle("current", item === button));
      document.querySelectorAll(".server-panel").forEach((panel) => {
        panel.classList.toggle("hidden", panel.dataset.serverPanel !== name);
      });
    });
  });

  document.querySelectorAll(".chip.jump").forEach((chip) => {
    chip.addEventListener("click", () => {
      const name = chip.dataset.jump;
      suggestedOnly.checked = true;
      search.value = name;
      applyFilters();
      const target = document.querySelector(`.arg[data-arg="${CSS.escape(name)}"]`);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  });

  document.querySelectorAll(".chip.suggestion").forEach((chip) => {
    chip.addEventListener("click", () => {
      const row = chip.closest(".arg");
      if (!row) return;
      const input = row.querySelector(".pin-value");
      const toggle = row.querySelector(".pin-toggle");
      let value = chip.dataset.value || "";
      try {
        const parsed = JSON.parse(value);
        value = typeof parsed === "string" ? parsed : JSON.stringify(parsed);
      } catch (_err) {
        // Keep the raw suggestion text.
      }
      if (input) input.value = value;
      refreshSummary();
    });
  });

  document.body.addEventListener("input", refreshSummary);
  document.body.addEventListener("change", refreshSummary);
  search.addEventListener("input", applyFilters);
  suggestedOnly.addEventListener("change", applyFilters);

  review.addEventListener("click", () => {
    const { pins, unpins } = selectedChanges();
    confirmError.hidden = true;
    confirmList.innerHTML = "";
    for (const item of pins) {
      const li = document.createElement("li");
      li.textContent = `${item.server}.${item.tool}.${item.arg} = ${item.value}`;
      confirmList.appendChild(li);
    }
    for (const item of unpins) {
      const li = document.createElement("li");
      li.textContent = `Remove ${item.server}.${item.tool}.${item.arg}`;
      confirmList.appendChild(li);
    }
    dialog.showModal();
  });

  confirmSave.addEventListener("click", async () => {
    const changes = selectedChanges();
    confirmSave.disabled = true;
    try {
      const response = await fetch(`/api/pins?token=${encodeURIComponent(token)}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Argpin-Token": token,
        },
        body: JSON.stringify({ confirm: true, pins: changes.pins, unpins: changes.unpins }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) {
        throw new Error(body.error || "Could not save pins");
      }
      dialog.close();
      toast.hidden = false;
      toast.textContent = `Saved pins to ${body.path}`;
      window.setTimeout(() => window.location.reload(), 700);
    } catch (err) {
      confirmError.hidden = false;
      confirmError.textContent = err instanceof Error ? err.message : String(err);
    } finally {
      confirmSave.disabled = false;
    }
  });

  for (const row of rows()) {
    const scope = row.querySelector(".pin-scope");
    const valueInput = row.querySelector(".pin-value");
    if (scope) scope.dataset.original = scope.value;
    if (valueInput) valueInput.dataset.original = valueInput.value;
  }
  refreshSummary();
})();
