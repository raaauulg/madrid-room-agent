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
  archMode: "full_night",
  archNode: "harvest_market",
};

// --- Helpers ---

function formatInt(value) {
  return Number(value || 0).toLocaleString("es-ES");
}

function formatPct(part, whole) {
  const num = Number(part || 0);
  const den = Number(whole || 0);
  if (!Number.isFinite(num) || !Number.isFinite(den) || den <= 0) return "0%";
  return `${Math.round((num / den) * 100)}%`;
}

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
  const priceValueScore = Number(item.price_value_score ?? item.priceValueScore ?? 0) || 0;
  const locationScore = Number(item.location_score ?? item.locationScore ?? 0) || 0;
  const roomQualityScore = Number(item.room_quality_score ?? item.roomQualityScore ?? 0) || 0;
  const vibeScore = Number(item.vibe_score ?? item.vibeScore ?? 0) || 0;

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
    priceValueScore,
    locationScore,
    roomQualityScore,
    vibeScore,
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

function getScoreFillClass(score) {
  if (score >= 80) return "fill-high";
  if (score >= 60) return "fill-mid";
  return "fill-low";
}

function getSubScores(item) {
  return [
    { label: "Calidad/Precio", value: Math.max(0, Math.min(100, Math.round(item.priceValueScore || 0))) },
    { label: "Ubicación", value: Math.max(0, Math.min(100, Math.round(item.locationScore || 0))) },
    { label: "Habitación", value: Math.max(0, Math.min(100, Math.round(item.roomQualityScore || 0))) },
    { label: "Convivencia", value: Math.max(0, Math.min(100, Math.round(item.vibeScore || 0))) },
  ];
}

function renderSubScores(item, detailed = false) {
  const scores = getSubScores(item);
  if (!scores.some((s) => s.value > 0)) return "";

  if (!detailed) {
    return `
      <div class="subscores-mini-grid" aria-label="Desglose de sub-puntuaciones">
        ${scores
          .map(
            (s) => `
          <div class="subscore-mini">
            <div class="subscore-mini-head">
              <span class="subscore-label">${escapeHtml(s.label)}</span>
              <span class="subscore-value">${s.value}/100</span>
            </div>
            <div class="subscore-track" role="progressbar" aria-label="${escapeHtml(s.label)}" aria-valuenow="${s.value}" aria-valuemin="0" aria-valuemax="100">
              <div class="subscore-fill ${getScoreFillClass(s.value)}" style="width: ${s.value}%;"></div>
            </div>
          </div>
        `
          )
          .join("")}
      </div>
    `;
  }

  return `
    <section class="detail-subscores" aria-label="Desglose multimodal de sub-puntuaciones">
      <h3 class="detail-subscores-title">Desglose Multimodal (Visión + Texto)</h3>
      <div class="detail-subscores-list">
        ${scores
          .map(
            (s) => `
          <div class="subscore-detail-row">
            <div class="subscore-detail-top">
              <span class="subscore-detail-label">${escapeHtml(s.label)}</span>
              <span class="subscore-detail-badge ${getScoreClass(s.value)}">${s.value}/100</span>
            </div>
            <div class="subscore-detail-track" role="progressbar" aria-label="${escapeHtml(s.label)}" aria-valuenow="${s.value}" aria-valuemin="0" aria-valuemax="100">
              <div class="subscore-fill ${getScoreFillClass(s.value)}" style="width: ${s.value}%;"></div>
            </div>
          </div>
        `
          )
          .join("")}
      </div>
    </section>
  `;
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
  const hasLatestRun = Boolean(kpis.latest_run && typeof kpis.latest_run === "object");
  const isDemo = Boolean(data.demo_mode);
  const maxMsgs = Number(data.max_messages_per_night || 50);
  const sent = Number(kpis.messages_sent || 0);

  // Pills
  const pillApi = document.getElementById("pillApi");
  if (isDemo) {
    pillApi.textContent = "Claude API: Modo Demo";
    pillApi.className = "pill pill-ok";
    document.getElementById("apiKeyAlert").classList.add("hidden");
  } else if (data.env_configured) {
    pillApi.textContent = "Claude API: Configurada";
    pillApi.className = "pill pill-ok";
    document.getElementById("apiKeyAlert").classList.add("hidden");
  } else {
    pillApi.textContent = "Claude API: Falta clave";
    pillApi.className = "pill pill-warn";
    document.getElementById("apiKeyAlert").classList.remove("hidden");
  }

  const pillBrowser = document.getElementById("pillBrowser");
  if (isDemo) {
    pillBrowser.textContent = "Chrome (Idealista + Badi): Sesión Demo";
    pillBrowser.className = "pill pill-ok";
  } else if (data.browser_profile_ready) {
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
  progressEl.textContent = `${formatInt(sent)} / ${formatInt(maxMsgs)}`;
  document.getElementById("overnightProgressText").textContent = `${formatInt(sent)} / ${formatInt(maxMsgs)} mensajes enviados`;

  document.getElementById("kpiTotal").textContent = formatInt(kpis.total_listings ?? 0);
  document.getElementById("kpiEvaluated").textContent = formatInt(kpis.evaluated_count ?? 0);
  document.getElementById("kpiSent").textContent = formatInt(sent);
  document.getElementById("kpiPending").textContent = formatInt(kpis.pending_1click ?? 0);
  document.getElementById("kpiFavReplies").textContent = `${formatInt(kpis.favorites ?? 0)} / ${formatInt(kpis.replies ?? 0)}`;

  // 5-Stage LangGraph Conversion Funnel Strip
  const funnelScraped = hasLatestRun && latestRun.total_scraped != null
    ? Number(latestRun.total_scraped)
    : Number(kpis.total_listings ?? 0);
  const funnelHard = hasLatestRun && latestRun.passed_hard_filter != null
    ? Number(latestRun.passed_hard_filter)
    : Number(kpis.evaluated_count ?? 0);
  const funnelTriage = hasLatestRun && latestRun.passed_triage != null
    ? Number(latestRun.passed_triage)
    : Number(kpis.evaluated_count ?? 0);
  const funnelDeep = hasLatestRun && latestRun.deep_evaluated != null
    ? Number(latestRun.deep_evaluated)
    : Number(kpis.evaluated_count ?? 0);
  const funnelOutreach = hasLatestRun && (latestRun.messages_sent != null || latestRun.messages_pending_1click != null)
    ? Number(latestRun.messages_sent ?? 0) + Number(latestRun.messages_pending_1click ?? 0)
    : Number(kpis.messages_sent ?? 0) + Number(kpis.pending_1click ?? 0);

  document.getElementById("funnelScraped").textContent = formatInt(funnelScraped);
  document.getElementById("funnelHard").textContent = formatInt(funnelHard);
  document.getElementById("funnelTriage").textContent = formatInt(funnelTriage);
  document.getElementById("funnelDeep").textContent = formatInt(funnelDeep);
  document.getElementById("funnelOutreach").textContent = formatInt(funnelOutreach);

  document.getElementById("funnelScrapedPct").textContent = funnelScraped > 0 ? "100%" : "0%";
  document.getElementById("funnelHardPct").textContent = formatPct(funnelHard, funnelScraped);
  document.getElementById("funnelTriagePct").textContent = formatPct(funnelTriage, funnelHard);
  document.getElementById("funnelDeepPct").textContent = formatPct(funnelDeep, funnelTriage);
  document.getElementById("funnelOutreachPct").textContent = formatPct(funnelOutreach, funnelDeep);

  const funnelMeta = document.getElementById("funnelRunMeta");
  if (funnelMeta) {
    if (hasLatestRun && latestRun.run_id) {
      const statusLabel = latestRun.status ? ` · ${latestRun.status}` : "";
      funnelMeta.textContent = `Ejecución: ${latestRun.run_id}${statusLabel}`;
    } else {
      funnelMeta.textContent = "Totales acumulados";
    }
  }

  const archDialog = document.getElementById("archDialog");
  if (archDialog?.open) {
    renderArchModal();
  }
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

        ${renderSubScores(item, false)}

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
        ${renderSubScores(item, true)}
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

// --- Interactive LangGraph Architecture Modal ---

const ARCH_MODES = {
  full_night: {
    nodes: [
      "START",
      "harvest_market",
      "hard_filter",
      "fast_triage",
      "enrich_details",
      "deep_multimodal_eval",
      "draft_messages",
      "dispatch_messages",
      "finalize_run",
      "END",
    ],
    edges: [
      "START->harvest_market",
      "harvest_market->hard_filter",
      "hard_filter->fast_triage",
      "fast_triage->enrich_details",
      "enrich_details->deep_multimodal_eval",
      "deep_multimodal_eval->draft_messages",
      "draft_messages->dispatch_messages",
      "dispatch_messages->finalize_run",
      "finalize_run->END",
    ],
    defaultNode: "harvest_market",
  },
  scrape_and_eval_only: {
    nodes: [
      "START",
      "harvest_market",
      "hard_filter",
      "fast_triage",
      "enrich_details",
      "deep_multimodal_eval",
      "draft_messages",
      "mark_pending_1click",
      "finalize_run",
      "END",
    ],
    edges: [
      "START->harvest_market",
      "harvest_market->hard_filter",
      "hard_filter->fast_triage",
      "fast_triage->enrich_details",
      "enrich_details->deep_multimodal_eval",
      "deep_multimodal_eval->draft_messages",
      "draft_messages->mark_pending_1click",
      "mark_pending_1click->finalize_run",
      "finalize_run->END",
    ],
    defaultNode: "deep_multimodal_eval",
  },
  send_queued_only: {
    nodes: ["START", "dispatch_messages", "finalize_run", "END"],
    edges: [
      "START->dispatch_messages",
      "dispatch_messages->finalize_run",
      "finalize_run->END",
    ],
    defaultNode: "dispatch_messages",
  },
};

const ARCH_NODES = {
  START: {
    title: "START · _route_entry(state)",
    tier: "Router Condicional",
    tierCls: "",
    desc: "Punto de entrada de StateGraph(NightAgentState). Evalúa state['mode'] para decidir si ejecuta el pipeline completo desde la ingesta multi-fuente o salta directamente a la cola de envío.",
    module: "src/agent/graph.py · _route_entry()",
    concurrency: "Síncrono · O(1) en memoria",
    reads: "NightAgentState.mode, effective_filters, effective_settings",
    writes: "Enruta a harvest_market o dispatch_messages",
  },
  harvest_market: {
    title: "harvest_market",
    tier: "Multi-Fuente · 0 LLM",
    tierCls: "",
    desc: "Recolecta anuncios desde múltiples conectores configurados en settings.yaml (Idealista MCP, Apify multi-portal, alertas de correo IMAP y navegador Chrome CDP), normaliza URLs canónicas y deduplica por fingerprint.",
    module: "src/connectors/aggregator.py · harvest_all_sources()",
    concurrency: "Asyncio · Paginación configurable + CaptchaDetectedError guard",
    reads: "config/filters.yaml, config/settings.yaml",
    writes: "listings (upsert_listing), night_runs (total_scraped, new_listings), events_log",
  },
  hard_filter: {
    title: "hard_filter",
    tier: "Determinista · 0 tokens",
    tierCls: "",
    desc: "Aplica reglas duras configuradas por el usuario (presupuesto máximo con gastos, fianza máxima, comisión de agencia, distritos excluidos y palabras clave de descarte) antes de invocar cualquier modelo de lenguaje.",
    module: "src/agent/hard_filters.py · evaluate_hard_filters()",
    concurrency: "Secuencial en memoria · < 1 ms por anuncio",
    reads: "listings (WHERE hard_filter_passed IS NULL), filters.yaml",
    writes: "listings (hard_filter_passed, hard_filter_reason), night_runs.passed_hard_filter",
  },
  fast_triage: {
    title: "fast_triage",
    tier: "Claude Haiku 5.5",
    tierCls: "tier-haiku",
    desc: "Triaje rápido estructurado con Pydantic BatchTriageOutput. Estima gastos reales, detecta incompatibilidades de perfil o comisiones ocultas y filtra candidatos antes de descargar detalles o imágenes.",
    module: "src/agent/evaluator.py · run_fast_triage_batch()",
    concurrency: "Lotes de 10 anuncios · Semáforo asyncio (4 en paralelo)",
    reads: "listings (hard_filter_passed = 1 AND triage_passed IS NULL)",
    writes: "listings (triage_passed, triage_score, real_total_eur), night_runs.passed_triage",
  },
  enrich_details: {
    title: "enrich_details",
    tier: "MCP + Chrome CDP",
    tierCls: "",
    desc: "Completa ficha completa, reglas de convivencia y URLs de galería usando primero Idealista MCP (sin fricción anti-bot) y completando fotos faltantes vía Chrome CDP bajo demanda. Re-valida filtros duros post-enriquecimiento.",
    module: "src/connectors/idealista_mcp.py + src/sender/market_harvester.py",
    concurrency: "Por candidato elegible · Pausa segura ante verificación humana",
    reads: "listings (candidatos deep_eval sin detalle completo o sin fotos)",
    writes: "listings (description, photo_urls_json, details_enriched), night_runs.captcha_paused",
  },
  deep_multimodal_eval: {
    title: "deep_multimodal_eval",
    tier: "Visión RAM + Sonnet 5.5",
    tierCls: "tier-sonnet",
    desc: "Descarga imágenes en RAM (tope 4 MB por imagen, sin escritura en disco), ejecuta inspección visual factual con Haiku Vision y puntúa con Claude Sonnet 5.5 generando nota global y 4 sub-scores (Calidad/Precio, Ubicación, Habitación, Convivencia).",
    module: "src/agent/evaluator.py · evaluate_room_multimodal()",
    concurrency: "Semáforo asyncio (_DEEP_EVAL_CONCURRENCY = 3) · Calibrado con ejemplos propios",
    reads: "listings (candidatos enriquecidos), ejemplos recientes favoritos/descartados",
    writes: "listings (deep_score, sub-scores, pros, cons, vision_tags, ai_summary), night_runs.deep_evaluated",
  },
  draft_messages: {
    title: "draft_messages",
    tier: "Claude Sonnet 5.5",
    tierCls: "tier-sonnet",
    desc: "Redacta mensajes personalizados en español adaptados al perfil configurado y los detalles reales de la habitación. Marca el top elegible en cola automática y deja la reserva ampliada lista en estado pending_1click.",
    module: "src/agent/evaluator.py · draft_personalized_message()",
    concurrency: "Semáforo asyncio (_DRAFT_CONCURRENCY = 4)",
    reads: "listings (deep_evaluated = 1 AND deep_score >= min_score_to_draft), profile.yaml",
    writes: "listings (draft_message, message_status: queued | pending_1click)",
  },
  mark_pending_1click: {
    title: "mark_pending_1click",
    tier: "Modo Solo Evaluar",
    tierCls: "",
    desc: "Rama condicional para scrape_and_eval_only o parada solicitada. Convierte la cola preparada en pending_1click para revisión y envío asistido en 1 clic desde el Dashboard sin automatizar el navegador.",
    module: "src/agent/graph.py · mark_pending_1click_node()",
    concurrency: "Transacción batch SQLite",
    reads: "listings (message_status IN ('queued', 'pending_1click'))",
    writes: "listings.message_status = 'pending_1click', night_runs.messages_pending_1click",
  },
  dispatch_messages: {
    title: "dispatch_messages",
    tier: "Playwright CDP · Anti-CAPTCHA",
    tierCls: "",
    desc: "Envía mensajes escalonados sobre la sesión de Chrome CDP con pausas aleatorias humanizadas y detección temprana de anuncios dados de baja o verificación humana. Ante CAPTCHA, pausa de inmediato y pasa el resto a pending_1click.",
    module: "src/sender/message_dispatcher.py · dispatch_night_messages()",
    concurrency: "Secuencial 1 a 1 · Pacing humanizado + tope duro 50/noche",
    reads: "listings (queued / pending_1click ordenados por deep_score DESC), settings.yaml",
    writes: "listings (message_status: sent | pending_1click | not_sendable), night_runs",
  },
  finalize_run: {
    title: "finalize_run",
    tier: "Cierre & Auditoría",
    tierCls: "",
    desc: "Consolida los contadores finales de NightAgentState en la tabla night_runs (status: completed | paused_captcha | stopped), registra la marca temporal de cierre y emite el resumen operativo en la consola.",
    module: "src/agent/graph.py · finalize_run_node()",
    concurrency: "Operación atómica única al término del grafo",
    reads: "NightAgentState completo",
    writes: "night_runs (status, finished_at, métricas de embudo), events_log",
  },
  END: {
    title: "END",
    tier: "Estado Terminal",
    tierCls: "",
    desc: "Finalización limpia del StateGraph compilado. El controlador NightRunManager libera el bloqueo de ejecución para permitir nuevas ejecuciones manuales o programadas por APScheduler.",
    module: "langgraph.graph.END",
    concurrency: "Terminal",
    reads: "Estado final consolidado en SQLite WAL",
    writes: "NightRunManager.is_running = False",
  },
};

function renderArchModal() {
  const modeConfig = ARCH_MODES[state.archMode] || ARCH_MODES.full_night;
  const activeNodes = new Set(modeConfig.nodes);
  const activeEdges = new Set(modeConfig.edges);

  if (!ARCH_NODES[state.archNode]) {
    state.archNode = modeConfig.defaultNode;
  }

  document.querySelectorAll(".arch-mode-btn").forEach((btn) => {
    const isMatch = btn.dataset.archMode === state.archMode;
    btn.classList.toggle("active", isMatch);
    btn.setAttribute("aria-pressed", String(isMatch));
  });

  document.querySelectorAll("#archGraphSvg .arch-node").forEach((nodeEl) => {
    const nodeId = nodeEl.dataset.archNode;
    const isActive = activeNodes.has(nodeId);
    const isSelected = nodeId === state.archNode;
    nodeEl.classList.toggle("is-active", isActive);
    nodeEl.classList.toggle("is-dimmed", !isActive);
    nodeEl.classList.toggle("is-selected", isSelected);
  });

  document.querySelectorAll("#archGraphSvg .arch-edge").forEach((edgeEl) => {
    const edgeId = edgeEl.dataset.archEdge;
    const isActive = activeEdges.has(edgeId);
    edgeEl.classList.toggle("is-active", isActive);
    edgeEl.classList.toggle("is-dimmed", !isActive);
  });

  const info = ARCH_NODES[state.archNode] || ARCH_NODES.harvest_market;
  document.getElementById("archNodeTitle").textContent = info.title;
  const tierEl = document.getElementById("archNodeTier");
  tierEl.textContent = info.tier;
  tierEl.className = `arch-tier-badge ${info.tierCls || ""}`.trim();
  document.getElementById("archNodeDesc").textContent = info.desc;
  document.getElementById("archNodeModule").textContent = info.module;
  document.getElementById("archNodeConcurrency").textContent = info.concurrency;
  document.getElementById("archNodeReads").textContent = info.reads;
  document.getElementById("archNodeWrites").textContent = info.writes;

  const kpis = state.status?.kpis || {};
  const latestRun = kpis.latest_run || {};
  const stateChips = [
    {
      key: "run_id / mode",
      val: `${latestRun.run_id || "run_local"} · ${state.archMode}`,
    },
    {
      key: "effective_filters",
      val: "config/filters.yaml (activo)",
    },
    {
      key: "scraped / new_count",
      val: `${formatInt(latestRun.total_scraped ?? kpis.total_listings ?? 0)} / ${formatInt(latestRun.new_listings ?? 0)}`,
    },
    {
      key: "hard_passed / triage",
      val: `${formatInt(latestRun.passed_hard_filter ?? 0)} / ${formatInt(latestRun.passed_triage ?? 0)}`,
    },
    {
      key: "deep_evaluated / drafted",
      val: `${formatInt(latestRun.deep_evaluated ?? kpis.evaluated_count ?? 0)} / ${formatInt((latestRun.messages_sent ?? 0) + (latestRun.messages_pending_1click ?? kpis.pending_1click ?? 0))}`,
    },
    {
      key: "messages_sent",
      val: formatInt(latestRun.messages_sent ?? kpis.messages_sent ?? 0),
    },
    {
      key: "captcha_paused",
      val: String(Boolean(latestRun.captcha_paused)),
    },
  ];

  const chipsEl = document.getElementById("archStateChips");
  if (chipsEl) {
    chipsEl.innerHTML = stateChips
      .map(
        (c) => `
        <div class="arch-chip">
          <span class="arch-chip-key">${escapeHtml(c.key)}</span>
          <span class="arch-chip-val">${escapeHtml(c.val)}</span>
        </div>
      `
      )
      .join("");
  }
}

function openArchModal() {
  renderArchModal();
  document.getElementById("archDialog")?.showModal();
}

// --- Bootstrapping ---

function bindEvents() {
  // Dialogs: light-dismiss fallback + close buttons
  const configDialog = document.getElementById("configDialog");
  const detailDialog = document.getElementById("detailDialog");
  const customSearchDialog = document.getElementById("customSearchDialog");
  const archDialog = document.getElementById("archDialog");
  initLightDismissFallback(configDialog);
  initLightDismissFallback(detailDialog);
  initLightDismissFallback(customSearchDialog);
  initLightDismissFallback(archDialog);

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
  document.getElementById("btnOpenArch")?.addEventListener("click", openArchModal);
  document.getElementById("customSearchForm")?.addEventListener("submit", submitCustomSearch);

  // LangGraph Architecture Modal interactions
  document.querySelectorAll(".arch-mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextMode = btn.dataset.archMode;
      if (!ARCH_MODES[nextMode]) return;
      state.archMode = nextMode;
      const modeNodes = ARCH_MODES[nextMode].nodes;
      if (!modeNodes.includes(state.archNode)) {
        state.archNode = ARCH_MODES[nextMode].defaultNode;
      }
      renderArchModal();
    });
  });

  document.querySelectorAll("#archGraphSvg .arch-node").forEach((nodeEl) => {
    const selectNode = () => {
      const nodeId = nodeEl.dataset.archNode;
      if (!ARCH_NODES[nodeId]) return;
      state.archNode = nodeId;
      renderArchModal();
    };
    nodeEl.addEventListener("click", selectNode);
    nodeEl.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectNode();
      }
    });
  });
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
