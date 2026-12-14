/* Madrid Room Agent — Morning & Night Control Center Frontend */

const MADRID_DISTRICTS = [
  "Chamberí",
  "Salamanca",
  "Retiro",
  "Centro",
  "Arganzuela",
  "Tetuán",
  "Chamartín",
  "Moncloa-Aravaca",
  "Ciudad Lineal",
  "Latina",
  "Carabanchel",
  "Usera",
  "Puente de Vallecas",
  "Moratalaz",
  "Hortaleza",
  "Fuencarral-El Pardo",
  "San Blas-Canillejas",
  "Barajas",
];

const state = {
  status: null,
  listings: [],
  photoIndices: new Map(),
  pollTimer: null,
  lastPollWasRunning: false,
  detailListingId: null,
};

// --- Helpers ---

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = `Error ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || data.message || detail;
    } catch {
      // ignore parse errors
    }
    throw new Error(detail);
  }
  return res.json();
}

function showToast(message) {
  const region = document.getElementById("toastRegion");
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.textContent = message;
  region.appendChild(toast);
  setTimeout(() => toast.remove(), 3800);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function toArray(val) {
  if (Array.isArray(val)) return val.filter(Boolean);
  if (typeof val === "string" && val.trim()) {
    if (val.trim().startsWith("[")) {
      try {
        const parsed = JSON.parse(val);
        if (Array.isArray(parsed)) return parsed.filter(Boolean);
      } catch {
        // fallback below
      }
    }
    return val.split(",").map((s) => s.trim()).filter(Boolean);
  }
  return [];
}

function getListingField(item) {
  const id = item.id ?? item.listing_id ?? "";
  const title = item.title || "Habitación en Madrid";
  const url = item.url || "#";
  const portal = item.portal || "idealista";
  const zone = item.zone || item.district || item.neighborhood || "Madrid";
  const price = Number(item.price_eur ?? item.price ?? 0);
  const totalWithBills = Number(
    item.total_with_bills_eur ??
      item.real_total_eur ??
      item.estimated_total_eur ??
      item.total_price_eur ??
      (price > 0 && item.estimated_bills_eur ? price + Number(item.estimated_bills_eur) : price)
  );
  const score = Number(item.deep_score ?? item.score ?? item.triage_score ?? item.ai_score ?? 0);
  const summary = item.summary || item.ai_summary || "";
  const photos = toArray(item.photos ?? item.photo_urls ?? item.images);
  const visionTags = toArray(item.vision_tags ?? item.photo_tags ?? item.tags);
  const pros = toArray(item.pros);
  const cons = toArray(item.cons ?? item.red_flags ?? item.alerts);
  const messageStatus = (item.message_status || "none").toLowerCase();
  const draftMessage = item.draft_message || item.message_text || item.personalized_message || "";
  const isFavorite = Boolean(item.is_favorite);
  const isDiscarded = Boolean(item.is_discarded);
  const gotReply = Boolean(item.got_reply);

  return {
    id,
    title,
    url,
    portal,
    zone,
    price,
    totalWithBills,
    score,
    summary,
    photos,
    visionTags,
    pros,
    cons,
    messageStatus,
    draftMessage,
    isFavorite,
    isDiscarded,
    gotReply,
  };
}

function formatMessageStatus(status) {
  if (status === "sent") return { label: "Enviado", cls: "msg-status-sent" };
  if (status === "not_sendable") return { label: "No enviable", cls: "msg-status-none" };
  if (status === "queued" || status === "pending_1click" || status === "captcha_paused" || status === "draft") {
    return { label: "Pendiente 1-Click", cls: "msg-status-pending" };
  }
  if (status === "failed") return { label: "Error envío (1-Click)", cls: "msg-status-pending" };
  return { label: "Sin enviar", cls: "msg-status-none" };
}

function getScoreClass(score) {
  if (score >= 80) return "score-high";
  if (score >= 60) return "score-mid";
  return "score-low";
}

// --- Modern Web Guidance: Dialog Light-Dismiss Fallback & Form Controls Fallback ---

function initLightDismissFallback(dialog) {
  if (!dialog) return;
  // Fallback for browsers without closedby support
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    dialog.addEventListener("click", (event) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const isDialogContent =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (isDialogContent) return;
      dialog.close();
    });
  }
}

function initFormFallbacks() {
  if (!CSS.supports("accent-color", "auto")) {
    document.querySelectorAll('input[type="checkbox"].brand-checkbox').forEach((cb) => {
      cb.classList.add("visually-hidden");
    });

    const slider = document.getElementById("filterMinScore");
    if (slider) {
      slider.style.setProperty("--progress", `${slider.value}%`);
      slider.addEventListener("input", (e) => {
        e.target.style.setProperty("--progress", `${e.target.value}%`);
      });
    }
  }
}

// --- Status, KPIs & Polling ---

async function refreshStatus() {
  try {
    const data = await apiJson("/api/status");
    state.status = data;
    renderStatus(data);

    const isRunning = Boolean(data.is_running);
    if (isRunning && !state.pollTimer) {
      startLivePolling();
    } else if (!isRunning && state.pollTimer && !data.login_window_active) {
      stopLivePolling();
      await refreshListings();
    }
    state.lastPollWasRunning = isRunning;
  } catch (err) {
    console.error("Error refreshing status:", err);
  }
}

function renderStatus(data) {
  const kpis = data.kpis || {};
  const latestRun = kpis.latest_run || {};
  const maxMsgs = Number(data.max_messages_per_night || 50);
  const sent = Number(kpis.messages_sent || 0);

  // Pills
  const pillApi = document.getElementById("pillApi");
  if (data.env_configured) {
    pillApi.textContent = "Claude API: Configurada";
    pillApi.className = "pill pill-ok";
    document.getElementById("apiKeyAlert").classList.add("hidden");
  } else {
    pillApi.textContent = "Claude API: Falta clave";
    pillApi.className = "pill pill-warn";
    document.getElementById("apiKeyAlert").classList.remove("hidden");
  }

  const pillBrowser = document.getElementById("pillBrowser");
  if (data.browser_profile_ready) {
    pillBrowser.textContent = "Chrome (Idealista + Badi): Listo";
    pillBrowser.className = "pill pill-ok";
  } else {
    pillBrowser.textContent = "Chrome (Idealista + Badi): Abrir sesión";
    pillBrowser.className = "pill pill-warn";
  }

  const pillAgent = document.getElementById("pillAgent");
  const btnStop = document.getElementById("btnStopRun");
  const btnFull = document.getElementById("btnRunFullNight");
  const btnScrape = document.getElementById("btnRunScrapeEval");
  const btnQueued = document.getElementById("btnRunSendQueued");
  const liveDot = document.getElementById("consoleLiveDot");

  if (data.is_running) {
    pillAgent.textContent = "Estado del Agente: En ejecución";
    pillAgent.className = "pill pill-running";
    btnStop.classList.remove("hidden");
    btnFull.disabled = true;
    btnScrape.disabled = true;
    btnQueued.disabled = true;
    liveDot.classList.add("active");
  } else {
    pillAgent.textContent = "Estado del Agente: En espera";
    pillAgent.className = "pill pill-idle";
    btnStop.classList.add("hidden");
    btnFull.disabled = false;
    btnScrape.disabled = false;
    btnQueued.disabled = false;
    liveDot.classList.remove("active");
  }

  // CAPTCHA alert banner
  const captchaPaused =
    Boolean(latestRun.captcha_paused) ||
    ["captcha_paused", "paused_captcha"].includes(String(latestRun.status || "").toLowerCase());
  document.getElementById("captchaAlert").classList.toggle("hidden", !captchaPaused);

  // Progress bar & KPIs
  const progressEl = document.getElementById("overnightProgress");
  progressEl.max = maxMsgs;
  progressEl.value = Math.min(sent, maxMsgs);
  progressEl.textContent = `${sent} / ${maxMsgs}`;
  document.getElementById("overnightProgressText").textContent = `${sent} / ${maxMsgs} mensajes enviados`;

  document.getElementById("kpiTotal").textContent = kpis.total_listings ?? 0;
  document.getElementById("kpiEvaluated").textContent = kpis.evaluated_count ?? 0;
  document.getElementById("kpiSent").textContent = sent;
  document.getElementById("kpiPending").textContent = kpis.pending_1click ?? 0;
  document.getElementById("kpiFavReplies").textContent = `${kpis.favorites ?? 0} / ${kpis.replies ?? 0}`;
}

function startLivePolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    await refreshStatus();
    await refreshEvents();
    if (state.status?.is_running) {
      await refreshListings();
    }
  }, 3000);
}

function stopLivePolling() {
  if (!state.pollTimer) return;
  clearInterval(state.pollTimer);
  state.pollTimer = null;
}

// --- Listings Fetch, Filter & Render ---

async function refreshListings() {
  const statusVal = document.getElementById("filterStatus").value;
  const zoneVal = document.getElementById("filterZone").value;
  const minScoreVal = Number(document.getElementById("filterMinScore").value || 0);
  const includeDiscarded = document.getElementById("filterIncludeDiscarded").checked;

  const params = new URLSearchParams();
  params.set("min_score", String(statusVal === "top80" ? Math.max(minScoreVal, 80) : minScoreVal));
  if (zoneVal) params.set("zone", zoneVal);
  if (statusVal === "favorites") params.set("only_favorites", "true");
  if (statusVal === "sent") params.set("status", "sent");
  if (statusVal === "not_sendable") params.set("status", "not_sendable");
  if (includeDiscarded) params.set("include_discarded", "true");
  params.set("limit", "500");

  try {
    const data = await apiJson(`/api/listings?${params.toString()}`);
    state.listings = data.listings || [];
    populateZoneFilter(state.listings);
    renderListings();
  } catch (err) {
    showToast(`Error cargando habitaciones: ${err.message}`);
  }
}

function populateZoneFilter(items) {
  const select = document.getElementById("filterZone");
  const current = select.value;
  const zones = new Set(MADRID_DISTRICTS);
  items.forEach((raw) => {
    const z = raw.zone || raw.district || raw.neighborhood;
    if (z) zones.add(z);
  });

  const sorted = Array.from(zones).sort((a, b) => a.localeCompare(b, "es"));
  const existingOptions = Array.from(select.options).map((o) => o.value);
  if (existingOptions.length - 1 === sorted.length) return;

  select.innerHTML = `<option value="">Todos los distritos</option>`;
  sorted.forEach((z) => {
    const opt = document.createElement("option");
    opt.value = z;
    opt.textContent = z;
    select.appendChild(opt);
  });
  select.value = current;
}

function getFilteredListings() {
  const statusVal = document.getElementById("filterStatus").value;
  const searchVal = document.getElementById("filterSearch").value.trim().toLowerCase();

  return state.listings.filter((raw) => {
    const item = getListingField(raw);
    if (statusVal === "pending_1click") {
      const pendingStates = ["queued", "pending_1click", "captcha_paused", "draft", "failed", "none"];
      if (!pendingStates.includes(item.messageStatus) || !item.draftMessage) return false;
    } else if (statusVal === "replies") {
      if (!item.gotReply) return false;
    } else if (statusVal === "top80") {
      if (item.score < 80) return false;
    }

    if (searchVal) {
      const haystack = `${item.title} ${item.zone} ${item.summary} ${item.visionTags.join(" ")}`.toLowerCase();
      if (!haystack.includes(searchVal)) return false;
    }
    return true;
  });
}

function renderListings() {
  const grid = document.getElementById("listingsGrid");
  const empty = document.getElementById("emptyState");
  const filtered = getFilteredListings();

  document.getElementById("resultsCount").textContent = `${filtered.length} habitaciones`;

  if (filtered.length === 0) {
    grid.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");

  grid.innerHTML = filtered.map((raw) => renderRoomCard(raw)).join("");
}

function renderRoomCard(raw) {
  const item = getListingField(raw);
  const photoIdx = state.photoIndices.get(item.id) || 0;
  const currentPhoto = item.photos[photoIdx] || "";
  const msgBadge = formatMessageStatus(item.messageStatus);
  const scoreClass = getScoreClass(item.score);

  const billsText =
    item.totalWithBills > item.price
      ? `${item.price} € → ~${item.totalWithBills} € con gastos`
      : item.price > 0
      ? `${item.price} €/mes`
      : "Precio pendiente";

  const tagsHtml = item.visionTags
    .slice(0, 6)
    .map((tag) => `<span class="chip">${escapeHtml(tag)}</span>`)
    .join("");

  const prosHtml = item.pros
    .slice(0, 3)
    .map((p) => `<li>${escapeHtml(p)}</li>`)
    .join("");

  const consHtml = item.cons
    .slice(0, 3)
    .map((c) => `<li>${escapeHtml(c)}</li>`)
    .join("");

  return `
    <article class="room-card ${item.isDiscarded ? "is-discarded" : ""}" data-id="${escapeHtml(item.id)}">
      <div class="card-gallery" data-action="open-detail" data-id="${escapeHtml(item.id)}">
        ${
          currentPhoto
            ? `<img src="${escapeHtml(currentPhoto)}" alt="${escapeHtml(item.title)}" loading="lazy">`
            : `<div class="card-no-photo">Sin fotos disponibles</div>`
        }
        <div class="gallery-overlay-top">
          <span class="score-badge ${scoreClass}">${item.score}/100</span>
          <span class="portal-pill">${escapeHtml(item.portal)}</span>
        </div>
        ${
          item.photos.length > 1
            ? `
            <button type="button" class="gallery-nav-btn gallery-nav-prev" data-action="prev-photo" data-id="${escapeHtml(item.id)}" aria-label="Foto anterior">&lsaquo;</button>
            <button type="button" class="gallery-nav-btn gallery-nav-next" data-action="next-photo" data-id="${escapeHtml(item.id)}" aria-label="Siguiente foto">&rsaquo;</button>
            <span class="gallery-counter">${photoIdx + 1}/${item.photos.length}</span>
          `
            : ""
        }
      </div>

      <div class="card-body">
        <div class="card-price-row">
          <div class="price-block">
            <span class="price-main">${escapeHtml(billsText)}</span>
          </div>
          <span class="district-badge">${escapeHtml(item.zone)}</span>
        </div>

        <h3 class="card-title">
          <button type="button" class="card-title-btn" data-action="open-detail" data-id="${escapeHtml(item.id)}">
            ${escapeHtml(item.title)}
          </button>
        </h3>

        <div class="status-row">
          <span class="msg-status-badge ${msgBadge.cls}">${msgBadge.label}</span>
          ${item.messageStatus === "not_sendable" && raw.message_error ? `<span class="chip">${escapeHtml(raw.message_error)}</span>` : ""}
          ${item.isFavorite ? `<span class="msg-status-badge msg-status-sent">Favorito</span>` : ""}
          ${item.gotReply ? `<span class="msg-status-badge msg-status-sent">Con respuesta</span>` : ""}
        </div>

        ${tagsHtml ? `<div class="vision-chips">${tagsHtml}</div>` : ""}

        ${item.summary ? `<p class="card-summary">${escapeHtml(item.summary)}</p>` : ""}

        ${
          prosHtml || consHtml
            ? `
          <div class="pros-cons">
            <div class="pros-box">
              <strong>Pros</strong>
              <ul>${prosHtml || "<li>Sin pros destacados</li>"}</ul>
            </div>
            <div class="cons-box">
              <strong>Alertas / Contras</strong>
              <ul>${consHtml || "<li>Sin alertas graves</li>"}</ul>
            </div>
          </div>
        `
            : ""
        }

        <div class="message-box">
          <div class="message-box-header">
            <span>Mensaje personalizado de Claude</span>
            <button type="button" class="btn btn-sm btn-outline" data-action="save-draft" data-id="${escapeHtml(item.id)}">
              Guardar texto
            </button>
          </div>
          <textarea class="message-textarea" data-draft-id="${escapeHtml(item.id)}" placeholder="Aún no hay borrador de mensaje...">${escapeHtml(item.draftMessage)}</textarea>
        </div>

        <div class="card-actions">
          <button type="button" class="btn btn-sm btn-primary" data-action="copy-open-1click" data-id="${escapeHtml(item.id)}">
            Copiar + Abrir Anuncio (1-Click)
          </button>
          ${
            item.messageStatus !== "sent"
              ? `<button type="button" class="btn btn-sm btn-success" data-action="mark-sent" data-id="${escapeHtml(item.id)}">Marcar como Enviado (1-Click)</button>`
              : ""
          }
          <a href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-outline">
            Ver en ${escapeHtml(item.portal)}
          </a>
          <button type="button" class="btn btn-sm ${item.isFavorite ? "btn-success" : "btn-secondary"}" data-action="toggle-fav" data-id="${escapeHtml(item.id)}">
            ${item.isFavorite ? "★ Favorito" : "☆ Favorito"}
          </button>
          <button type="button" class="btn btn-sm ${item.gotReply ? "btn-success" : "btn-secondary"}" data-action="toggle-reply" data-id="${escapeHtml(item.id)}">
            ${item.gotReply ? "✓ Respondieron" : "Me respondieron"}
          </button>
          <button type="button" class="btn btn-sm btn-outline" data-action="toggle-discard" data-id="${escapeHtml(item.id)}">
            ${item.isDiscarded ? "Restaurar" : "Descartar"}
          </button>
        </div>
      </div>
    </article>
  `;
}

// --- Card & Detail Actions ---

async function patchListing(listingId, payload, toastMsg = null) {
  const res = await apiJson(`/api/listings/${encodeURIComponent(listingId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
  const idx = state.listings.findIndex((x) => (x.id ?? x.listing_id) === listingId);
  if (idx >= 0 && res.listing) {
    state.listings[idx] = res.listing;
  }
  renderListings();
  await refreshStatus();
  if (state.detailListingId === listingId && res.listing) {
    renderDetailModal(res.listing);
  }
  if (toastMsg) showToast(toastMsg);
}

function findRawListing(listingId) {
  return state.listings.find((x) => String(x.id ?? x.listing_id) === String(listingId));
}

async function handleCardClick(event) {
  const btn = event.target.closest("[data-action]");
  if (!btn) return;

  const action = btn.dataset.action;
  const id = btn.dataset.id;
  const raw = findRawListing(id);
  if (!raw) return;
  const item = getListingField(raw);

  if (action === "prev-photo" || action === "next-photo") {
    event.stopPropagation();
    if (item.photos.length <= 1) return;
    const current = state.photoIndices.get(id) || 0;
    const next =
      action === "next-photo"
        ? (current + 1) % item.photos.length
        : (current - 1 + item.photos.length) % item.photos.length;
    state.photoIndices.set(id, next);
    renderListings();
    return;
  }

  if (action === "open-detail") {
    openDetailModal(raw);
    return;
  }

  if (action === "save-draft") {
    const textarea = document.querySelector(`textarea[data-draft-id="${CSS.escape(id)}"]`);
    const text = textarea ? textarea.value : item.draftMessage;
    await patchListing(id, { draft_message: text }, "Mensaje guardado.");
    return;
  }

  if (action === "copy-open-1click") {
    const textarea = document.querySelector(`textarea[data-draft-id="${CSS.escape(id)}"]`);
    const text = textarea ? textarea.value : item.draftMessage;
    if (text) {
      try {
        await navigator.clipboard.writeText(text);
        showToast("Mensaje copiado. Pega y envía en el anuncio, luego confirma Enviado.");
      } catch {
        showToast("Abriendo anuncio. Copia el mensaje manualmente si el navegador bloqueó el portapapeles.");
      }
    }
    if (item.url && item.url !== "#") {
      window.open(item.url, "_blank", "noopener,noreferrer");
    }
    return;
  }

  if (action === "mark-sent") {
    const textarea = document.querySelector(`textarea[data-draft-id="${CSS.escape(id)}"]`);
    const text = textarea ? textarea.value : item.draftMessage;
    await patchListing(
      id,
      { message_status: "sent", draft_message: text },
      "Marcado como Enviado (1-Click)."
    );
    return;
  }

  if (action === "toggle-fav") {
    await patchListing(id, { is_favorite: !item.isFavorite });
    return;
  }

  if (action === "toggle-reply") {
    await patchListing(id, { got_reply: !item.gotReply });
    return;
  }

  if (action === "toggle-discard") {
    await patchListing(
      id,
      { is_discarded: !item.isDiscarded },
      !item.isDiscarded ? "Anuncio descartado." : "Anuncio restaurado."
    );
  }
}

// --- Detail Modal ---

function openDetailModal(raw) {
  const item = getListingField(raw);
  state.detailListingId = item.id;
  renderDetailModal(raw);
  const dialog = document.getElementById("detailDialog");
  dialog.showModal();
}

function renderDetailModal(raw) {
  const item = getListingField(raw);
  const photoIdx = state.photoIndices.get(item.id) || 0;
  const activePhoto = item.photos[photoIdx] || "";

  document.getElementById("detailDialogTitle").textContent = item.title;
  document.getElementById("detailSubtitle").textContent = `${item.zone} · ${item.portal} · Nota ${item.score}/100`;

  const body = document.getElementById("detailDialogBody");
  body.innerHTML = `
    <div class="detail-layout">
      <div>
        <div class="detail-photo-stage">
          ${
            activePhoto
              ? `<img src="${escapeHtml(activePhoto)}" alt="${escapeHtml(item.title)}">`
              : `<div class="card-no-photo">Sin fotos disponibles</div>`
          }
        </div>
        ${
          item.photos.length > 0
            ? `
          <div class="detail-thumbs">
            ${item.photos
              .map(
                (src, idx) => `
              <button type="button" class="detail-thumb-btn ${idx === photoIdx ? "active" : ""}" data-detail-thumb="${idx}">
                <img src="${escapeHtml(src)}" alt="Miniatura ${idx + 1}">
              </button>
            `
              )
              .join("")}
          </div>
        `
            : ""
        }
      </div>

      <div class="card-body" style="padding:0;">
        <div class="price-block">
          <span class="price-main">${item.price} €/mes</span>
          ${item.totalWithBills > item.price ? `<span class="price-bills">(~${item.totalWithBills} € con gastos)</span>` : ""}
        </div>
        ${item.visionTags.length ? `<div class="vision-chips">${item.visionTags.map((t) => `<span class="chip">${escapeHtml(t)}</span>`).join("")}</div>` : ""}
        ${item.summary ? `<p class="card-summary">${escapeHtml(item.summary)}</p>` : ""}
        <div class="pros-cons">
          <div class="pros-box">
            <strong>Pros</strong>
            <ul>${item.pros.map((p) => `<li>${escapeHtml(p)}</li>`).join("") || "<li>Sin pros</li>"}</ul>
          </div>
          <div class="cons-box">
            <strong>Alertas / Contras</strong>
            <ul>${item.cons.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>Sin alertas</li>"}</ul>
          </div>
        </div>
        <div class="message-box">
          <label for="detailDraftTextarea" class="message-box-header">Mensaje personalizado</label>
          <textarea id="detailDraftTextarea" class="message-textarea" rows="4">${escapeHtml(item.draftMessage)}</textarea>
        </div>
        <div class="card-actions">
          <button type="button" class="btn btn-sm btn-primary" id="detailCopyOpenBtn">Copiar + Abrir Anuncio (1-Click)</button>
          <button type="button" class="btn btn-sm btn-success" id="detailMarkSentBtn">Marcar como Enviado (1-Click)</button>
          <a href="${escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm btn-outline">Abrir enlace</a>
        </div>
      </div>
    </div>
  `;

  body.querySelectorAll("[data-detail-thumb]").forEach((thumbBtn) => {
    thumbBtn.addEventListener("click", () => {
      state.photoIndices.set(item.id, Number(thumbBtn.dataset.detailThumb));
      renderDetailModal(raw);
      renderListings();
    });
  });

  document.getElementById("detailCopyOpenBtn")?.addEventListener("click", async () => {
    const text = document.getElementById("detailDraftTextarea").value;
    if (text) {
      await navigator.clipboard.writeText(text).catch(() => {});
      showToast("Mensaje copiado al portapapeles.");
    }
    if (item.url && item.url !== "#") window.open(item.url, "_blank", "noopener,noreferrer");
  });

  document.getElementById("detailMarkSentBtn")?.addEventListener("click", async () => {
    const text = document.getElementById("detailDraftTextarea").value;
    await patchListing(
      item.id,
      { message_status: "sent", draft_message: text },
      "Marcado como Enviado (1-Click)."
    );
  });
}

// --- Configuration Dialog ---

async function openConfigModal() {
  try {
    const cfg = await apiJson("/api/config");
    populateConfigForm(cfg);
    document.getElementById("configDialog").showModal();
  } catch (err) {
    showToast(`No se pudo cargar la configuración: ${err.message}`);
  }
}

function populateConfigForm(cfg) {
  const filters = cfg.filters || {};
  const budget = filters.budget || {};
  const zones = filters.zones || {};
  const reqs = filters.room_requirements || {};
  const profile = cfg.profile || {};
  const lifestyle = profile.lifestyle || {};
  const settings = cfg.settings || {};
  const messaging = settings.messaging || {};
  const schedule = settings.schedule || {};
  const envStatus = cfg.env_status || {};

  // API keys
  document.getElementById("cfgAnthropicKey").value = "";
  document.getElementById("cfgApifyToken").value = "";
  document.getElementById("cfgAnthropicStatus").textContent = envStatus.anthropic_configured
    ? `Clave activa: ${envStatus.anthropic_masked}`
    : "Sin configurar todavía.";
  document.getElementById("cfgApifyStatus").textContent = envStatus.apify_configured
    ? `Token activo: ${envStatus.apify_masked}`
    : "Opcional: déjalo vacío si no usas Apify.";

  // Budget
  document.getElementById("cfgMaxMonthly").value = budget.max_monthly_eur ?? 650;
  document.getElementById("cfgMaxTotalBills").value = budget.max_total_with_bills_eur ?? 720;
  document.getElementById("cfgMinMonthly").value = budget.min_monthly_eur ?? 280;
  document.getElementById("cfgMaxDeposit").value = budget.max_deposit_months ?? 2;
  document.getElementById("cfgRejectAgency").checked = Boolean(budget.reject_agency_fee ?? true);

  // Districts checkboxes
  const preferred = new Set(zones.preferred || []);
  const allDistricts = Array.from(new Set([...MADRID_DISTRICTS, ...preferred]));
  const grid = document.getElementById("cfgDistrictsGrid");
  grid.innerHTML = allDistricts
    .map((d, idx) => {
      const checked = preferred.has(d) ? "checked" : "";
      const safeId = `cfgDist_${idx}`;
      return `
        <label class="checkbox-label" for="${safeId}">
          <input type="checkbox" id="${safeId}" class="brand-checkbox cfg-district-cb" value="${escapeHtml(d)}" ${checked}>
          <span>${escapeHtml(d)}</span>
        </label>
      `;
    })
    .join("");
  document.getElementById("cfgAcceptableDistricts").value = (zones.acceptable || []).join(", ");

  // Room requirements
  document.getElementById("cfgMustWindow").checked = Boolean(reqs.must_have_window ?? true);
  document.getElementById("cfgPreferExterior").checked = Boolean(reqs.prefer_exterior_light ?? true);
  document.getElementById("cfgNeedDesk").checked = Boolean(reqs.need_desk_or_space_for_desk ?? true);
  document.getElementById("cfgDoubleBed").checked = Boolean(reqs.prefer_double_bed ?? true);
  document.getElementById("cfgPrivateBath").checked = Boolean(reqs.private_bathroom_bonus ?? true);
  document.getElementById("cfgAllowCouples").checked = Boolean(reqs.allow_couples_needed ?? false);
  document.getElementById("cfgPetsAllowed").checked = Boolean(reqs.pets_allowed_needed ?? false);
  document.getElementById("cfgSmokingAllowed").checked = Boolean(reqs.smoking_allowed_needed ?? false);
  document.getElementById("cfgExcludeKeywords").value = (filters.hard_exclude_keywords || []).join(", ");

  // Profile
  document.getElementById("cfgName").value = profile.name || "";
  document.getElementById("cfgAge").value = profile.age ?? 27;
  document.getElementById("cfgGender").value = profile.gender || "chico";
  document.getElementById("cfgOccupation").value = profile.occupation || "";
  document.getElementById("cfgWorkModality").value = profile.work_modality || "";
  document.getElementById("cfgPhone").value = profile.contact_phone || "";
  document.getElementById("cfgIncome").value = profile.income_stability || "";
  document.getElementById("cfgStay").value = profile.intended_stay || "";
  document.getElementById("cfgVibe").value = lifestyle.vibe || "";
  document.getElementById("cfgMsgInstructions").value = profile.custom_instructions_for_message || "";

  // Messaging & schedule
  document.getElementById("cfgMaxMessages").value = messaging.max_messages_per_night ?? 50;
  document.getElementById("cfgMinScoreSend").value = messaging.min_score_to_send ?? 70;
  document.getElementById("cfgCronHour").value = schedule.auto_start_cron_hour ?? "";
  document.getElementById("cfgCronMinute").value = schedule.auto_start_cron_minute ?? 30;
  const modeVal = messaging.mode || "auto_hybrid";
  document.getElementById("cfgModeAuto").checked = modeVal === "auto_hybrid";
  document.getElementById("cfgModeManual").checked = modeVal === "manual_1click";

  if (!CSS.supports("accent-color", "auto")) {
    grid.querySelectorAll('input[type="checkbox"].brand-checkbox').forEach((cb) => {
      cb.classList.add("visually-hidden");
    });
  }
}

async function handleSaveConfig(event) {
  event.preventDefault();
  const saveBtn = document.getElementById("btnSaveConfig");
  saveBtn.disabled = true;

  try {
    const anthropicKey = document.getElementById("cfgAnthropicKey").value.trim();
    const apifyToken = document.getElementById("cfgApifyToken").value.trim();

    if (anthropicKey || apifyToken) {
      const apiPayload = {};
      if (anthropicKey) apiPayload.anthropic_api_key = anthropicKey;
      if (apifyToken) apiPayload.apify_api_token = apifyToken;
      await apiJson("/api/config/apikey", {
        method: "PUT",
        body: JSON.stringify(apiPayload),
      });
    }

    const preferredDistricts = Array.from(document.querySelectorAll(".cfg-district-cb:checked")).map((cb) => cb.value);
    const acceptableDistricts = document
      .getElementById("cfgAcceptableDistricts")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const excludeKeywords = document
      .getElementById("cfgExcludeKeywords")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const filtersPayload = {
      budget: {
        max_monthly_eur: Number(document.getElementById("cfgMaxMonthly").value || 650),
        max_total_with_bills_eur: Number(document.getElementById("cfgMaxTotalBills").value || 720),
        min_monthly_eur: Number(document.getElementById("cfgMinMonthly").value || 280),
        max_deposit_months: Number(document.getElementById("cfgMaxDeposit").value || 2),
        reject_agency_fee: document.getElementById("cfgRejectAgency").checked,
      },
      zones: {
        preferred: preferredDistricts,
        acceptable: acceptableDistricts,
      },
      room_requirements: {
        must_have_window: document.getElementById("cfgMustWindow").checked,
        prefer_exterior_light: document.getElementById("cfgPreferExterior").checked,
        need_desk_or_space_for_desk: document.getElementById("cfgNeedDesk").checked,
        prefer_double_bed: document.getElementById("cfgDoubleBed").checked,
        private_bathroom_bonus: document.getElementById("cfgPrivateBath").checked,
        allow_couples_needed: document.getElementById("cfgAllowCouples").checked,
        pets_allowed_needed: document.getElementById("cfgPetsAllowed").checked,
        smoking_allowed_needed: document.getElementById("cfgSmokingAllowed").checked,
      },
      hard_exclude_keywords: excludeKeywords,
    };

    const profilePayload = {
      name: document.getElementById("cfgName").value.trim(),
      age: Number(document.getElementById("cfgAge").value || 27),
      gender: document.getElementById("cfgGender").value,
      occupation: document.getElementById("cfgOccupation").value.trim(),
      work_modality: document.getElementById("cfgWorkModality").value.trim(),
      contact_phone: document.getElementById("cfgPhone").value.trim(),
      income_stability: document.getElementById("cfgIncome").value.trim(),
      intended_stay: document.getElementById("cfgStay").value.trim(),
      lifestyle: {
        vibe: document.getElementById("cfgVibe").value.trim(),
      },
      custom_instructions_for_message: document.getElementById("cfgMsgInstructions").value.trim(),
    };

    const cronHourRaw = document.getElementById("cfgCronHour").value.trim();
    const cronMinRaw = document.getElementById("cfgCronMinute").value.trim();
    const selectedMode =
      document.querySelector('input[name="cfgMessagingMode"]:checked')?.value || "auto_hybrid";

    const settingsPayload = {
      messaging: {
        max_messages_per_night: Number(document.getElementById("cfgMaxMessages").value || 50),
        min_score_to_send: Number(document.getElementById("cfgMinScoreSend").value || 70),
        mode: selectedMode,
      },
      schedule: {
        auto_start_cron_hour: cronHourRaw === "" ? null : Number(cronHourRaw),
        auto_start_cron_minute: cronMinRaw === "" ? 0 : Number(cronMinRaw),
      },
    };

    await Promise.all([
      apiJson("/api/config/filters", { method: "PUT", body: JSON.stringify(filtersPayload) }),
      apiJson("/api/config/profile", { method: "PUT", body: JSON.stringify(profilePayload) }),
      apiJson("/api/config/settings", { method: "PUT", body: JSON.stringify(settingsPayload) }),
    ]);

    document.getElementById("configDialog").close();
    await refreshStatus();
    showToast("Configuración guardada correctamente.");
  } catch (err) {
    showToast(`Error al guardar configuración: ${err.message}`);
  } finally {
    saveBtn.disabled = false;
  }
}

// --- Live Console Events ---

async function refreshEvents() {
  try {
    const data = await apiJson("/api/events?limit=100");
    const events = data.events || [];
    const container = document.getElementById("consoleEvents");
    const preview = document.getElementById("consoleLatestEvent");

    if (events.length === 0) {
      container.innerHTML = `<div class="console-line"><span class="console-ts">--:--:--</span><span>Sin eventos recientes todavía.</span></div>`;
      return;
    }

    const latest = events[0];
    if (latest) {
      preview.textContent = `[${latest.phase || "agent"}] ${latest.message || ""}`;
    }

    container.innerHTML = events
      .slice()
      .reverse()
      .map((ev) => {
        const ts = String(ev.created_at || ev.timestamp || "").slice(11, 19) || "--:--:--";
        const lvl = String(ev.level || "INFO").toUpperCase();
        const phase = ev.phase || "agent";
        return `
          <div class="console-line">
            <span class="console-ts">${escapeHtml(ts)}</span>
            <span class="console-lvl lvl-${escapeHtml(lvl)}">[${escapeHtml(lvl)}]</span>
            <span>[${escapeHtml(phase)}] ${escapeHtml(ev.message || "")}</span>
          </div>
        `;
      })
      .join("");
    container.scrollTop = container.scrollHeight;
  } catch {
    // quiet failure on background polling
  }
}

// --- Run Controls & Browser Login ---

async function triggerRun(mode) {
  try {
    await apiJson("/api/run/start", {
      method: "POST",
      body: JSON.stringify({ mode, dry_run: false }),
    });
    document.getElementById("consoleDrawer").open = true;
    showToast("Ejecución iniciada. Puedes seguir el progreso en la consola en vivo.");
    await refreshStatus();
    await refreshEvents();
    startLivePolling();
  } catch (err) {
    showToast(err.message);
  }
}

async function submitCustomSearch(event) {
  event.preventDefault();
  const promptText = document.getElementById("csPromptText")?.value.trim() || "";
  const zonesRaw = document.getElementById("csZones")?.value || "";
  const zones = zonesRaw
    .split(",")
    .map((z) => z.trim())
    .filter(Boolean);
  const maxPriceRaw = document.getElementById("csMaxPrice")?.value.trim() || "";
  const maxPrice = maxPriceRaw ? Number.parseInt(maxPriceRaw, 10) : null;
  const maxPagesRaw = document.getElementById("csMaxPages")?.value.trim() || "3";
  const maxPages = Math.min(10, Math.max(1, Number.parseInt(maxPagesRaw, 10) || 3));
  const urlsRaw = document.getElementById("csCustomUrls")?.value || "";
  const customUrls = urlsRaw
    .split(/\r?\n/)
    .map((u) => u.trim())
    .filter(Boolean);
  const sendMessages = document.getElementById("csSendYes")?.checked === true;

  if (!promptText && zones.length === 0 && customUrls.length === 0 && maxPrice === null) {
    showToast("Indica una descripción, alguna zona, precio o enlace directo para buscar.");
    return;
  }

  const submitBtn = document.getElementById("btnLaunchCustomSearch");
  if (submitBtn) submitBtn.disabled = true;

  try {
    await apiJson("/api/run/custom-search", {
      method: "POST",
      body: JSON.stringify({
        prompt_text: promptText,
        zones,
        max_price_eur: Number.isFinite(maxPrice) ? maxPrice : null,
        extra_requirements: [],
        custom_urls: customUrls,
        max_pages_per_zone: maxPages,
        send_messages: sendMessages,
      }),
    });
    document.getElementById("customSearchDialog")?.close();
    document.getElementById("consoleDrawer").open = true;
    showToast("Búsqueda aparte iniciada. Sigue el progreso en la consola en vivo.");
    await refreshStatus();
    await refreshEvents();
    startLivePolling();
  } catch (err) {
    showToast(err.message);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function triggerStop() {
  try {
    await apiJson("/api/run/stop", { method: "POST" });
    showToast("Parada solicitada; terminando paso actual de forma segura.");
    await refreshStatus();
  } catch (err) {
    showToast(err.message);
  }
}

async function triggerBrowserLogin() {
  try {
    const res = await apiJson("/api/browser/login", { method: "POST" });
    document.getElementById("consoleDrawer").open = true;
    showToast(res.message || "Abriendo Chrome para iniciar sesión en Idealista.");
    startLivePolling();
  } catch (err) {
    showToast(err.message);
  }
}

// --- Bootstrapping ---

function bindEvents() {
  // Dialogs: light-dismiss fallback + close buttons
  const configDialog = document.getElementById("configDialog");
  const detailDialog = document.getElementById("detailDialog");
  const customSearchDialog = document.getElementById("customSearchDialog");
  initLightDismissFallback(configDialog);
  initLightDismissFallback(detailDialog);
  initLightDismissFallback(customSearchDialog);

  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById(btn.dataset.closeDialog)?.close();
    });
  });

  // Topbar actions
  document.getElementById("btnLoginIdealista").addEventListener("click", triggerBrowserLogin);
  document.getElementById("btnOpenConfig").addEventListener("click", openConfigModal);
  document.getElementById("btnOpenCustomSearch")?.addEventListener("click", () => {
    customSearchDialog?.showModal();
  });
  document.getElementById("customSearchForm")?.addEventListener("submit", submitCustomSearch);
  document.getElementById("btnOpenConfigFromAlert").addEventListener("click", openConfigModal);
  document.getElementById("btnRunFullNight").addEventListener("click", () => triggerRun("full_night"));
  document.getElementById("btnRunScrapeEval").addEventListener("click", () => triggerRun("scrape_and_eval_only"));
  document.getElementById("btnRunSendQueued").addEventListener("click", () => triggerRun("send_queued_only"));
  document.getElementById("btnStopRun").addEventListener("click", triggerStop);

  // CAPTCHA alert quick filter
  document.getElementById("btnFilterPendingFromAlert").addEventListener("click", () => {
    document.getElementById("filterStatus").value = "pending_1click";
    renderListings();
    document.getElementById("listingsSection").scrollIntoView({ behavior: "smooth" });
  });

  // Filters
  document.getElementById("filterStatus").addEventListener("change", refreshListings);
  document.getElementById("filterZone").addEventListener("change", refreshListings);
  document.getElementById("filterIncludeDiscarded").addEventListener("change", refreshListings);
  document.getElementById("filterSearch").addEventListener("input", renderListings);

  const minScoreSlider = document.getElementById("filterMinScore");
  minScoreSlider.addEventListener("input", () => {
    document.getElementById("filterMinScoreVal").textContent = minScoreSlider.value;
  });
  minScoreSlider.addEventListener("change", refreshListings);

  document.getElementById("btnRefreshListings").addEventListener("click", async () => {
    await Promise.all([refreshStatus(), refreshListings(), refreshEvents()]);
  });

  // Room cards delegation
  document.getElementById("listingsGrid").addEventListener("click", handleCardClick);

  // Config save
  document.getElementById("configForm").addEventListener("submit", handleSaveConfig);
}

document.addEventListener("DOMContentLoaded", async () => {
  initFormFallbacks();
  bindEvents();
  await Promise.all([refreshStatus(), refreshListings(), refreshEvents()]);
});
