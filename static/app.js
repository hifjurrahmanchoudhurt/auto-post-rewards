const state = {
  selectedFile: null,
  status: null,
  initializedForm: false,
  rewardsWebhookEnabled: false,
};

const el = (id) => document.getElementById(id);

function showToast(message) {
  const toast = el("toast");
  toast.textContent = message;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), 2600);
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function statusPillClass(status) {
  if (status === "posted" || status === "submitted" || status === "live") return "pill-green";
  if (status === "offline_waiting" || status === "pending" || status === "dry_run") return "pill-amber";
  if (status === "uploading" || status === "queued") return "pill-blue";
  if (status === "failed") return "pill-red";
  return "pill-neutral";
}

function showNotice(msg, isError = false) {
  const box = el("formNotice");
  box.textContent = msg;
  box.className = `notice ${isError ? "notice-err" : "notice-ok"}`;
  box.classList.remove("hidden");
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast("Copied link to clipboard");
  } catch {
    const tmp = document.createElement("textarea");
    tmp.value = text;
    document.body.appendChild(tmp);
    tmp.select();
    document.execCommand("copy");
    tmp.remove();
    showToast("Copied link to clipboard");
  }
}

async function loadStatus() {
  const res = await fetch("/api/status");
  if (!res.ok) return;
  const data = await res.json();
  state.status = data;
  state.rewardsWebhookEnabled = Boolean(data.notifications && data.notifications.rewards_webhook);

  const connPill = el("connPill");
  connPill.textContent = data.online ? "Online" : "Offline — Queuing Locally";
  connPill.className = `pill ${data.online ? "pill-green" : "pill-amber"}`;

  const modePill = el("modePill");
  modePill.textContent = data.dry_run ? "Dry-Run Mode" : "Live API Mode";
  modePill.className = `pill ${data.dry_run ? "pill-amber" : "pill-green"}`;

  el("watchFolderPath").textContent = data.watch_folder;
  el("statJobs").textContent = data.stats.total_jobs;
  el("statQueued").textContent = data.stats.queued + data.stats.offline_waiting + data.stats.uploading;
  el("statPosted").textContent = data.stats.posted;
  el("statPending").textContent = data.stats.rewards_pending;
  el("statSubmitted").textContent = data.stats.rewards_submitted;
  el("lastScanLabel").textContent = data.last_scan_at ? `Last scan: ${data.last_scan_at}` : "";

  const list = el("platformStatusList");
  list.innerHTML = Object.entries(data.platforms)
    .map(([key, info]) => {
      const badgeText = info.mode === "live" ? "Live" : "Dry-Run";
      return `
        <div class="status-item">
          <div>
            <strong>${escapeHtml(info.label)}</strong>
            <span class="muted small">${escapeHtml(info.note)}</span>
          </div>
          <span class="pill ${statusPillClass(info.mode)}">${badgeText}</span>
        </div>
      `;
    })
    .join("");

  if (!state.initializedForm) {
    state.initializedForm = true;
    el("dryRunToggle").checked = Boolean(data.dry_run);
    if (data.default_hashtags) el("hashtagsInput").value = data.default_hashtags;
    if (data.default_campaign_name) el("campaignInput").value = data.default_campaign_name;
    if (data.default_rewards_url) el("rewardsUrlInput").value = data.default_rewards_url;

    const grid = el("platformCheckboxes");
    grid.innerHTML = Object.entries(data.platforms)
      .map(([key, info]) => {
        const checked = (data.default_platforms || []).includes(key) ? "checked" : "";
        return `
          <label class="plat-choice">
            <input type="checkbox" name="platforms" value="${escapeHtml(key)}" ${checked} />
            <span>${escapeHtml(info.label)}</span>
          </label>
        `;
      })
      .join("");
  }
}

async function loadLinks() {
  const pendingOnly = el("pendingOnlyToggle").checked;
  const res = await fetch(`/api/links?pending_only=${pendingOnly ? "true" : "false"}`);
  if (!res.ok) return;
  const data = await res.json();
  const tbody = el("linksTableBody");

  if (!data.links.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty">${
      pendingOnly ? "All posted links have been submitted." : "No posted links yet. Upload a video above to test the full flow."
    }</td></tr>`;
    return;
  }

  tbody.innerHTML = data.links
    .map((item) => {
      const openBtn = item.rewards_url
        ? `<a class="btn btn-secondary btn-sm" href="${escapeHtml(item.rewards_url)}" target="_blank" rel="noopener">Open Campaign</a>`
        : "";
      const webhookBtn =
        state.rewardsWebhookEnabled && item.rewards_status === "pending" && item.mode === "live"
          ? `<button class="btn btn-secondary btn-sm" data-webhook="${escapeHtml(item.task_id)}">Auto Submit</button>`
          : "";
      const toggleBtn =
        item.rewards_status === "submitted"
          ? `<button class="btn btn-secondary btn-sm" data-status-task="${escapeHtml(item.task_id)}" data-next="pending">Mark Pending</button>`
          : `<button class="btn btn-success btn-sm" data-status-task="${escapeHtml(item.task_id)}" data-next="submitted">Mark Submitted</button>`;

      return `
        <tr>
          <td><strong>${escapeHtml(item.platform)}</strong></td>
          <td>
            <div>${escapeHtml(item.title)}</div>
            <div class="muted small">${escapeHtml(item.campaign_name || "—")}</div>
          </td>
          <td><a class="link-url" href="${escapeHtml(item.post_url)}" target="_blank" rel="noopener">${escapeHtml(item.post_url)}</a></td>
          <td><span class="pill ${statusPillClass(item.mode)}">${item.mode === "live" ? "Live" : "Dry-Run"}</span></td>
          <td>
            <span class="pill ${statusPillClass(item.rewards_status)}">${escapeHtml(item.rewards_status)}</span>
            ${item.rewards_note ? `<div class="muted small">${escapeHtml(item.rewards_note)}</div>` : ""}
          </td>
          <td>
            <div class="action-group">
              <button class="btn btn-secondary btn-sm" data-copy="${escapeHtml(item.post_url)}">Copy Link</button>
              ${openBtn}
              ${webhookBtn}
              ${toggleBtn}
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function loadJobs() {
  const res = await fetch("/api/jobs?limit=30");
  if (!res.ok) return;
  const data = await res.json();
  const container = el("jobsList");
  if (!data.jobs.length) {
    container.innerHTML = `<div class="empty">No queued jobs yet.</div>`;
    return;
  }

  container.innerHTML = data.jobs
    .map((job) => {
      const chips = (job.tasks || [])
        .map((task) => {
          const retryBtn =
            task.status === "failed" || task.status === "offline_waiting"
              ? `<button class="btn btn-secondary btn-sm" data-retry="${escapeHtml(task.id)}">Retry</button>`
              : "";
          const errTitle = task.error_message ? ` title="${escapeHtml(task.error_message)}"` : "";
          return `
            <span class="task-chip"${errTitle}>
              <strong>${escapeHtml(task.platform)}</strong>
              <span class="pill ${statusPillClass(task.status)}">${escapeHtml(task.status)}</span>
              ${retryBtn}
            </span>
          `;
        })
        .join("");

      return `
        <div class="job-card">
          <div class="job-top">
            <div>
              <span class="job-title">${escapeHtml(job.title)}</span>
              <span class="muted small"> · ${escapeHtml(job.original_name)} (${formatBytes(job.size_bytes)}) · source: ${escapeHtml(job.source)}</span>
            </div>
            <span class="muted small">${escapeHtml(job.created_at)}</span>
          </div>
          <div class="job-tasks">${chips}</div>
        </div>
      `;
    })
    .join("");
}

async function refreshAll() {
  await Promise.all([loadStatus(), loadLinks(), loadJobs()]);
}

function setSelectedFile(file) {
  state.selectedFile = file;
  const dz = el("dropZone");
  if (!file) {
    dz.classList.remove("has-file");
    el("dropTitle").textContent = "Drop a video here or click to browse";
    el("dropHint").textContent = "MP4, MOV, WEBM, MKV — saved locally & queued even if offline";
    return;
  }
  dz.classList.add("has-file");
  el("dropTitle").textContent = file.name;
  el("dropHint").textContent = `${formatBytes(file.size)} selected — ready to upload`;
  if (!el("titleInput").value.trim()) {
    el("titleInput").value = file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
  }
}

function uploadVideoWithProgress(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/files?filename=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("Content-Type", file.type || "video/mp4");
    xhr.upload.onprogress = (evt) => {
      if (evt.lengthComputable && onProgress) {
        onProgress(Math.round((evt.loaded / evt.total) * 100));
      }
    };
    xhr.onload = () => {
      try {
        const body = JSON.parse(xhr.responseText || "{}");
        if (xhr.status >= 200 && xhr.status < 300) resolve(body);
        else reject(new Error(body.detail || `Upload failed (${xhr.status})`));
      } catch {
        reject(new Error(`Upload failed (${xhr.status})`));
      }
    };
    xhr.onerror = () => reject(new Error("Network error while uploading file."));
    xhr.send(file);
  });
}

function wireEvents() {
  const dz = el("dropZone");
  const input = el("videoInput");
  input.addEventListener("change", () => setSelectedFile(input.files[0] || null));

  ["dragenter", "dragover"].forEach((evt) => {
    dz.addEventListener(evt, (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    dz.addEventListener(evt, (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
    });
  });
  dz.addEventListener("drop", (e) => {
    const f = e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) setSelectedFile(f);
  });

  el("uploadForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedFile) {
      showNotice("Please select a video file first.", true);
      return;
    }
    const platforms = Array.from(document.querySelectorAll('input[name="platforms"]:checked')).map((c) => c.value);
    if (!platforms.length) {
      showNotice("Choose at least one target platform.", true);
      return;
    }

    const btn = el("submitBtn");
    btn.disabled = true;
    el("uploadProgressWrap").classList.remove("hidden");
    el("uploadProgressFill").style.width = "0%";
    el("uploadProgressText").textContent = "0%";
    el("formNotice").classList.add("hidden");

    try {
      const uploaded = await uploadVideoWithProgress(state.selectedFile, (pct) => {
        el("uploadProgressFill").style.width = `${pct}%`;
        el("uploadProgressText").textContent = `${pct}%`;
      });

      const res = await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_id: uploaded.id,
          title: el("titleInput").value.trim(),
          caption: el("captionInput").value.trim(),
          hashtags: el("hashtagsInput").value.trim(),
          campaign_name: el("campaignInput").value.trim(),
          rewards_url: el("rewardsUrlInput").value.trim(),
          platforms,
          dry_run: el("dryRunToggle").checked,
        }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || "Failed to create job");

      showNotice(`Queued for ${platforms.join(", ")}. Worker is processing now.`);
      showToast("Video queued!");
      setSelectedFile(null);
      input.value = "";
      el("titleInput").value = "";
      el("captionInput").value = "";
      await refreshAll();
    } catch (err) {
      showNotice(err.message, true);
    } finally {
      btn.disabled = false;
      setTimeout(() => el("uploadProgressWrap").classList.add("hidden"), 900);
    }
  });

  el("scanBtn").addEventListener("click", async () => {
    await fetch("/api/worker/tick", { method: "POST" });
    showToast("Queue scanned");
    await refreshAll();
  });

  el("pendingOnlyToggle").addEventListener("change", loadLinks);

  document.body.addEventListener("click", async (e) => {
    const copyBtn = e.target.closest("[data-copy]");
    if (copyBtn) {
      await copyText(copyBtn.dataset.copy);
      return;
    }

    const statusBtn = e.target.closest("[data-status-task]");
    if (statusBtn) {
      const taskId = statusBtn.dataset.statusTask;
      const next = statusBtn.dataset.next;
      const res = await fetch(`/api/tasks/${taskId}/rewards`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: next }),
      });
      if (res.ok) {
        showToast(next === "submitted" ? "Marked as submitted" : "Marked as pending");
        await refreshAll();
      }
      return;
    }

    const webhookBtn = e.target.closest("[data-webhook]");
    if (webhookBtn) {
      const taskId = webhookBtn.dataset.webhook;
      const res = await fetch(`/api/tasks/${taskId}/rewards/webhook`, { method: "POST" });
      const data = await res.json();
      showToast(data.message || (res.ok ? "Submitted via webhook" : "Webhook failed"));
      await refreshAll();
      return;
    }

    const retryBtn = e.target.closest("[data-retry]");
    if (retryBtn) {
      const taskId = retryBtn.dataset.retry;
      const res = await fetch(`/api/tasks/${taskId}/retry`, { method: "POST" });
      if (res.ok) {
        showToast("Task re-queued");
        await refreshAll();
      }
    }
  });
}

wireEvents();
refreshAll();
setInterval(refreshAll, 4000);
