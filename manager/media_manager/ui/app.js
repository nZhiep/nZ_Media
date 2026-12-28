(() => {
  const TOKEN = window.__NZ_TOKEN__;
  const state = {
    tab: "apps",
    overview: null,
    models: null,
    runtime: null,
    doctor: null,
    storage: null,
    voices: null,
    docSlug: "roadmap_ai",
    docCache: {},
    studioOp: "transcribe",
    studioResult: null,
    category: "Tất cả",
    search: "",
    activeJobId: null,
    jobPollTimer: null,
    jobPollSeq: 0,
    consoleHideTimer: null,
    jobLogOffset: 0,
    jobsCache: [],
    queueData: null,
    queuePollTimer: null,
    filmStudioProjects: [],
    filmStudioPath: "",
    filmStudioData: null,
    filmSelectedKind: "",
    filmSelectedId: "",
    filmPreviewUrl: "",
    filmPreviewAt: 0.2,
    filmQaData: null,
  };

  const JOB_STATUS_LABELS = {
    queued: "Đang chờ",
    running: "Đang chạy",
    done: "Hoàn tất",
    error: "Lỗi",
    cancelled: "Đã hủy",
  };
  const isActiveStatus = (st) => st === "queued" || st === "running";
  const isTerminalStatus = (st) => st === "done" || st === "error" || st === "cancelled";

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  async function api(path, method = "GET", body = null) {
    const opts = {
      method,
      headers: { "X-NZ-Token": TOKEN, "Content-Type": "application/json" },
    };
    if (body !== null) opts.body = JSON.stringify(body);
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("toast-wrap").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function openModal(title, sub, bodyHtml, footerHtml) {
    $("modal-title").textContent = title;
    $("modal-sub").textContent = sub || "";
    $("modal-body").innerHTML = bodyHtml;
    $("modal-footer").innerHTML = footerHtml;
    $("modal-backdrop").classList.remove("hidden");
  }

  function closeModal() {
    $("modal-backdrop").classList.add("hidden");
  }

  $("modal-close").onclick = closeModal;
  $("modal-backdrop").addEventListener("click", (e) => {
    if (e.target === $("modal-backdrop")) closeModal();
  });

  // --- Job Console ---
  function openConsole(jobId = null) {
    $("console-drawer").classList.remove("hidden");
    if (jobId) watchJob(jobId);
    else if (state.activeJobId) watchJob(state.activeJobId);
    else refreshJobSelector();
  }

  $("btn-open-console").onclick = () => openConsole();
  $("console-close").onclick = () => $("console-drawer").classList.add("hidden");
  $("console-job-select").onchange = (e) => {
    if (e.target.value) watchJob(e.target.value, { fromSelector: true });
  };
  $("console-cancel").onclick = async () => {
    const jid = state.activeJobId;
    if (!jid) return;
    const btn = $("console-cancel");
    btn.disabled = true;
    btn.textContent = "Đang hủy...";
    try {
      await api(`/api/jobs/${jid}/cancel`, "POST");
      if (state.activeJobId === jid) {
        if (typeof state.activeJobPoll === "function") {
          await state.activeJobPoll();
        } else {
          watchJob(jid, { fromCancel: true });
        }
      }
    } catch (e) {
      toast(e.message || "Không hủy được tác vụ.", "error");
      if (state.activeJobId === jid) {
        btn.disabled = false;
        btn.textContent = "■ Hủy";
      }
    }
  };

  function updateCancelButton(status) {
    const btn = $("console-cancel");
    if (!btn) return;
    if (state.activeJobId && isActiveStatus(status)) {
      btn.classList.remove("hidden");
      btn.disabled = false;
      btn.textContent = "■ Hủy";
    } else {
      btn.classList.add("hidden");
      btn.disabled = false;
      btn.textContent = "■ Hủy";
    }
  }

  async function refreshJobSelector() {
    try {
      const { jobs } = await api("/api/jobs");
      state.jobsCache = jobs || [];
      const sel = $("console-job-select");
      sel.innerHTML = state.jobsCache.length
        ? state.jobsCache
            .map((j) => {
              const lbl = JOB_STATUS_LABELS[j.status] || j.status;
              return `<option value="${esc(j.id)}">[${esc(j.created_at)}] ${esc(j.title)} (${esc(lbl)})</option>`;
            })
            .join("")
        : `<option value="">Chưa có tác vụ</option>`;
      if (state.activeJobId) sel.value = state.activeJobId;
    } catch {}
  }

  function updateDock(job) {
    const dot = $("dock-dot");
    const lbl = $("dock-label");
    const pct = $("dock-pct");
    dot.className = `job-dock-dot ${job.status}`;
    if (isActiveStatus(job.status)) {
      lbl.textContent = job.title;
      pct.textContent = `${job.progress}%`;
    } else if (job.status === "done") {
      lbl.textContent = "Hoàn tất tác vụ";
      pct.textContent = "100%";
    } else if (job.status === "cancelled") {
      lbl.textContent = "Đã hủy tác vụ";
      pct.textContent = "⊘";
    } else {
      lbl.textContent = "Tác vụ có lỗi";
      pct.textContent = "!";
    }
  }

  function watchJob(jobId, opts = {}) {
    if (state.jobPollTimer) {
      clearInterval(state.jobPollTimer);
      state.jobPollTimer = null;
    }
    clearTimeout(state.consoleHideTimer);
    const seq = ++state.jobPollSeq;
    state.activeJobId = jobId;
    state.jobLogOffset = 0;
    state.activeJobPoll = null;
    let sawActive = false;
    let handledTerminal = false;
    $("console-log").textContent = "";
    $("console-drawer").classList.remove("hidden");
    updateCancelButton("");
    refreshJobSelector();

    const stopPolling = () => {
      if (state.jobPollSeq === seq && state.jobPollTimer) {
        clearInterval(state.jobPollTimer);
        state.jobPollTimer = null;
      }
      if (state.jobPollSeq === seq) {
        state.activeJobPoll = null;
      }
    };

    const poll = async () => {
      if (state.jobPollSeq !== seq || state.activeJobId !== jobId) return;
      try {
        const job = await api(`/api/jobs/${jobId}?since=${state.jobLogOffset}`);
        if (state.jobPollSeq !== seq || state.activeJobId !== jobId) return;
        $("console-title").textContent = job.title;
        $("console-step").textContent = job.step || "";
        $("console-progress").style.width = `${job.progress}%`;
        const stEl = $("console-status");
        stEl.textContent = JOB_STATUS_LABELS[job.status] || job.status;
        stEl.className = `console-status-badge ${job.status}`;
        updateDock(job);
        updateCancelButton(job.status);
        if (isActiveStatus(job.status)) sawActive = true;

        if (job.logs && job.logs.length) {
          const logEl = $("console-log");
          logEl.textContent += (logEl.textContent ? "\n" : "") + job.logs.join("\n");
          logEl.scrollTop = logEl.scrollHeight;
          state.jobLogOffset = job.log_count;
        }
        if (isTerminalStatus(job.status)) {
          stopPolling();
          updateCancelButton(job.status);
          if (!handledTerminal) {
            handledTerminal = true;
            const notify = sawActive || !opts.fromSelector;
            if (notify) {
              if (job.status === "done") toast(`Hoàn tất: ${job.title}`, "ok");
              else if (job.status === "cancelled") toast(`Đã hủy: ${job.title}`, "warn");
              else toast(`Lỗi: ${job.error || job.title}`, "error");
              if (opts.onDone) opts.onDone(job);
            }
            if (job.status === "done" && sawActive && !opts.keepOpen) {
              state.consoleHideTimer = setTimeout(() => {
                if (state.activeJobId === jobId) $("console-drawer").classList.add("hidden");
              }, 1800);
            }
            await refreshJobSelector();
            if (notify && state.jobPollSeq === seq) {
              await refreshCurrentTab(true);
            }
          }
        }
      } catch {
        stopPolling();
      }
    };
    state.activeJobPoll = poll;
    state.jobPollTimer = setInterval(poll, 700);
    poll();
  }

  // --- Data Loader ---
  async function loadOverview(refresh = false) {
    const ov = await api(refresh ? "/api/overview?refresh=1" : "/api/overview");
    state.overview = ov;
    $("brand-version").textContent = `v${ov.app.version} • Zero-CUDA Studio`;

    const hw = ov.hardware || {};
    const pill = $("gpu-pill");
    pill.classList.toggle("ready", Boolean(hw.d3d11 || hw.directml_ready));
    const vram = hw.vram_mb ? ` • ${(hw.vram_mb / 1024).toFixed(1)} GB` : "";
    $("gpu-pill-text").textContent = `${hw.gpu_name || "CPU"}${vram}`;

    const regApps = (ov.apps || []).filter((a) => !a.service);
    $("badge-apps").textContent = `${regApps.length}`;
    if (ov.models_summary) {
      $("badge-models").textContent = `${ov.models_summary.installed}/${ov.models_summary.total}`;
    }
    $("badge-runtime").textContent = hw.directml_ready && hw.nzm_found ? "OK" : "!";
    if (ov.queue_summary && $("badge-queue")) {
      const qs = ov.queue_summary;
      const active = (qs.running || 0) + (qs.waiting_resource || 0) + (qs.queued || 0);
      $("badge-queue").textContent = active > 0 ? `${active}` : `${qs.total || 0}`;
    }
  }

  function stopQueuePolling() {
    if (state.queuePollTimer) {
      clearInterval(state.queuePollTimer);
      state.queuePollTimer = null;
    }
  }

  async function refreshCurrentTab(force = false) {
    if (state.tab !== "queue") stopQueuePolling();
    await loadOverview(force);
    if (state.tab === "queue") state.queueData = await api("/api/queue");
    if (state.tab === "film_studio") {
      const lp = await api("/api/studio/projects").catch(() => ({ projects: [] }));
      state.filmStudioProjects = lp.projects || [];
      if (!state.filmStudioPath && state.filmStudioProjects.length) {
        state.filmStudioPath = state.filmStudioProjects[0].path;
      }
      if (state.filmStudioPath) {
        state.filmStudioData = await api(`/api/studio/project?path=${encodeURIComponent(state.filmStudioPath)}`).catch(() => null);
      }
    }
    if (state.tab === "ai") state.models = await api("/api/models");
    if (state.tab === "runtime") state.runtime = await api("/api/runtime");
    if (state.tab === "studio" && !state.voices) {
      state.voices = await api("/api/tts/voices").catch(() => ({ voices: [], tones: {} }));
    }
    if (state.tab === "system") {
      const [d, st, res] = await Promise.all([
        api(force ? "/api/doctor?refresh=1" : "/api/doctor"),
        api("/api/storage"),
        api(force ? "/api/resources?refresh=1" : "/api/resources").catch(() => null),
      ]);
      state.doctor = d;
      state.storage = st;
      state.resources = res;
    }
    if (state.tab === "docs") {
      await loadDoc(state.docSlug);
    }
    renderTab();
  }

  async function loadDoc(slug) {
    state.docSlug = slug;
    if (!state.docCache[slug]) {
      state.docCache[slug] = await api(`/api/docs/${slug}`);
    }
  }

  // --- Navigation ---
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.onclick = async () => {
      document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.tab = btn.dataset.tab;
      $("content").innerHTML = `<div class="loading-box">Đang tải...</div>`;
      try {
        await refreshCurrentTab(false);
      } catch (e) {
        $("content").innerHTML = `<div class="loading-box">Lỗi: ${esc(e.message)}</div>`;
      }
    };
  });

  $("brand-header").onclick = async () => {
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === "apps"));
    state.tab = "apps";
    await refreshCurrentTab(true);
  };

  function setHeader(title, sub, actionsHtml = "") {
    $("page-title").textContent = title;
    $("page-sub").textContent = sub;
    $("topbar-actions").innerHTML = actionsHtml;
  }

  function renderTab() {
    if (!state.overview) return;
    if (state.tab === "apps") renderApps();
    else if (state.tab === "queue") renderQueue();
    else if (state.tab === "film_studio") renderFilmStudio();
    else if (state.tab === "ai") renderAiTab();
    else if (state.tab === "studio") renderStudio();
    else if (state.tab === "runtime") renderRuntime();
    else if (state.tab === "docs") renderDocs();
    else if (state.tab === "system") renderSystem();
  }

  // --- Tab: Visual Film Studio (S0-S2) ---
  function renderFilmStudio() {
    setHeader(
      "Studio dựng phim trực quan",
      "Xem trước khung hình, chỉnh phụ đề/giọng/cảnh trên timeline 4 track và duyệt QA trước khi xuất MP4.",
      `
        <button class="btn btn-sm" id="fs-btn-demo">＋ Tạo phim mẫu</button>
        <button class="btn btn-sm" id="fs-btn-refresh">↻ Làm mới</button>
      `
    );

    const data = state.filmStudioData;
    const projOpts = (state.filmStudioProjects || []).map((p) =>
      `<option value="${esc(p.path)}" ${p.path === state.filmStudioPath ? "selected" : ""}>${esc(p.name)} (${p.scenes_count} cảnh)</option>`
    ).join("");

    const projectBar = `
      <div class="panel">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <select id="fs-proj-select" class="input-sm" style="min-width:220px">
            <option value="">— Chọn dự án có sẵn —</option>
            ${projOpts}
          </select>
          <input id="fs-proj-path" class="input-sm" style="flex:1;min-width:240px" placeholder="Hoặc dán đường dẫn *.nzmproject..." value="${esc(state.filmStudioPath)}" />
          <button class="btn btn-primary btn-sm" id="fs-btn-open">📂 Mở dự án</button>
        </div>
      </div>
    `;

    if (!data || !data.project) {
      $("content").innerHTML = `
        ${projectBar}
        <div class="panel">
          <div class="loading-box" style="padding:36px 16px">
            Chưa mở dự án <code>*.nzmproject</code> nào. Nhấn <strong>＋ Tạo phim mẫu</strong> để trải nghiệm Studio 3 cảnh ngay!
          </div>
        </div>
      `;
      bindFilmStudioBar();
      return;
    }

    const totalDur = Math.max(0.5, Number(data.total_duration_s || 1));
    const tr = data.tracks || { video_scenes: [], audio_voices: [], subtitles: [], camera: [] };
    const dirty = data.dirty || {};
    const plan = data.plan || {};
    const qa = state.filmQaData || data.qa || {};

    if (!state.filmSelectedId && tr.subtitles.length) {
      state.filmSelectedKind = "segment";
      state.filmSelectedId = tr.subtitles[0].id;
    }

    const pct = (t) => `${Math.max(0, Math.min(100, (Number(t || 0) / totalDur) * 100)).toFixed(2)}%`;
    const widthPct = (s, e) => `${Math.max(4, Math.min(100, ((Number(e || 0) - Number(s || 0)) / totalDur) * 100)).toFixed(2)}%`;

    const sceneClips = tr.video_scenes.map((sc) => {
      const sel = state.filmSelectedKind === "scene" && state.filmSelectedId === sc.id ? "clip-selected" : "";
      const drt = sc.dirty ? "clip-dirty" : "";
      return `<div class="timeline-clip clip-scene ${sel} ${drt}" data-kind="scene" data-id="${esc(sc.id)}" style="left:${pct(sc.start)};width:${widthPct(sc.start, sc.end)}" title="${esc(sc.id)} (${sc.duration}s)">${sc.dirty ? "● " : ""}${esc(sc.id)} (${sc.duration}s)</div>`;
    }).join("");

    const voiceClips = tr.audio_voices.map((v) => {
      const sel = state.filmSelectedKind === "segment" && state.filmSelectedId === v.id ? "clip-selected" : "";
      const drt = v.dirty ? "clip-dirty" : "";
      return `<div class="timeline-clip clip-voice ${sel} ${drt}" data-kind="segment" data-id="${esc(v.id)}" style="left:${pct(v.start)};width:${widthPct(v.start, v.end)}" title="${esc(v.speaker)} · ${esc(v.voice_id)}">${v.dirty ? "● " : ""}${esc(v.speaker || v.id)} (${esc(v.voice_id)})</div>`;
    }).join("");

    const subClips = tr.subtitles.map((s) => {
      const sel = state.filmSelectedKind === "segment" && state.filmSelectedId === s.id ? "clip-selected" : "";
      const drt = (s.dirty_reasons || []).length ? "clip-dirty" : "";
      return `<div class="timeline-clip clip-sub ${sel} ${drt}" data-kind="segment" data-id="${esc(s.id)}" style="left:${pct(s.start)};width:${widthPct(s.start, s.end)}" title="${esc(s.dst_text)}">${esc(s.dst_text || s.src_text || s.id)}</div>`;
    }).join("");

    const camClips = tr.camera.map((c) => {
      const sel = state.filmSelectedKind === "scene" && state.filmSelectedId === c.scene_id ? "clip-selected" : "";
      const effCnt = (c.effects || []).length;
      return `<div class="timeline-clip clip-cam ${sel}" data-kind="scene" data-id="${esc(c.scene_id)}" style="left:${pct(c.start)};width:${widthPct(c.start, c.end)}" title="${esc(c.shot_type)} (${effCnt} hiệu ứng)">${esc(c.shot_type)}${effCnt ? ` · ${effCnt}fx` : ""}</div>`;
    }).join("");

    let inspectorHtml = `<div class="row-desc">Chọn một cảnh hoặc câu thoại trên timeline để chỉnh sửa.</div>`;
    if (state.filmSelectedKind === "segment") {
      const seg = tr.subtitles.find((s) => s.id === state.filmSelectedId);
      if (seg) {
        inspectorHtml = `
          <div class="inspector-card">
            <div class="row-title"><strong>Câu thoại: ${esc(seg.id)}</strong> ${(seg.dirty_reasons || []).length ? `<span class="badge badge-warn">● Bẩn: ${esc(seg.dirty_reasons.join(", "))}</span>` : `<span class="badge badge-ok">Sạch</span>`}</div>
            <label class="field-lbl">Phụ đề hiển thị (dst_text)</label>
            <textarea id="fs-edit-dst" class="input-sm" rows="3">${esc(seg.dst_text)}</textarea>
            <div class="inspector-row">
              <div>
                <label class="field-lbl">Người nói</label>
                <input id="fs-edit-spk" class="input-sm" value="${esc(seg.speaker)}" />
              </div>
              <div>
                <label class="field-lbl">Bắt đầu / Kết thúc (s)</label>
                <div style="display:flex;gap:6px">
                  <input id="fs-edit-start" class="input-sm" type="number" step="0.1" value="${esc(seg.start)}" />
                  <input id="fs-edit-end" class="input-sm" type="number" step="0.1" value="${esc(seg.end)}" />
                </div>
              </div>
            </div>
            <button class="btn btn-primary btn-sm" id="fs-btn-save-seg">💾 Lưu &amp; Cập nhật Dirty Graph</button>
          </div>
        `;
      }
    } else if (state.filmSelectedKind === "scene") {
      const sc = tr.video_scenes.find((x) => x.id === state.filmSelectedId);
      if (sc) {
        inspectorHtml = `
          <div class="inspector-card">
            <div class="row-title"><strong>Cảnh: ${esc(sc.id)}</strong> ${sc.dirty ? `<span class="badge badge-warn">● Bẩn</span>` : `<span class="badge badge-ok">Sạch</span>`}</div>
            <div class="inspector-row">
              <div>
                <label class="field-lbl">Thời lượng cảnh (s)</label>
                <input id="fs-sc-dur" class="input-sm" type="number" step="0.1" min="0.2" value="${esc(sc.duration)}" />
              </div>
              <div>
                <label class="field-lbl">Chế độ Camera</label>
                <select id="fs-sc-cam" class="input-sm">
                  <option value="hold">Giữ yên (hold)</option>
                  <option value="zoom_in">Phóng vào (zoom_in)</option>
                  <option value="zoom_out">Thu ra (zoom_out)</option>
                  <option value="pan_lr">Lia ngang (pan_lr)</option>
                </select>
              </div>
            </div>
            <div class="row-desc">Loại góc máy: <strong>${esc(sc.shot_type)}</strong> · Địa điểm: <strong>${esc(sc.location || "—")}</strong> · Ánh sáng: <strong>${esc(sc.lighting || "—")}</strong></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn btn-primary btn-sm" id="fs-btn-save-sc">💾 Lưu cảnh</button>
              <button class="btn btn-sm" id="fs-btn-auto-cam">🎥 Tự đạo diễn Camera</button>
            </div>
          </div>
        `;
      }
    }

    const subQa = qa.subtitle_qa || { ok: true, issue_count: 0, issues: [] };
    const contQa = qa.continuity_qa || { ok: true, issue_count: 0, issues: [] };
    const avWarns = qa.av_sync_warnings || [];
    const diff = qa.history_diff || { snapshot_count: 0, changed_segments: [] };
    const diffRows = (diff.changed_segments || []).map((c) => `
      <div class="diff-row">
        <div><strong>${esc(c.id)}</strong> · <code>${esc(c.field)}</code></div>
        <div class="row-desc">Trước: ${esc(c.before)} → Sau: <strong>${esc(c.after)}</strong></div>
      </div>
    `).join("") || `<div class="row-desc">Chưa có thay đổi nào so với bản chụp gần nhất (${diff.snapshot_count || 0} bản lưu).</div>`;

    $("content").innerHTML = `
      ${projectBar}
      <div class="film-studio-grid">
        <div class="panel">
          <div class="panel-head">
            <h2 class="panel-title">Xem trước khung hình (${esc(data.project.name)})</h2>
            <span class="badge ${dirty.is_clean ? "badge-ok" : "badge-warn"}">${dirty.is_clean ? "Sạch" : `${(plan.rebuild_scenes || []).length} cảnh cần dựng`}</span>
          </div>
          <div class="preview-stage">
            ${state.filmPreviewUrl
              ? `<img id="fs-preview-img" src="${state.filmPreviewUrl}" alt="Khung xem trước nzm" />`
              : `<div class="preview-placeholder">Nhấn <strong>🖼 Xem trước khung</strong> để gọi <code>nzm.exe preview</code> dựng PNG thật.</div>`}
          </div>
          <div class="preview-controls">
            <label class="field-lbl" style="margin:0">Mốc (giây):</label>
            <input id="fs-preview-at" class="input-sm" type="number" step="0.1" min="0" value="${esc(state.filmPreviewAt)}" style="width:90px" />
            <button class="btn btn-primary btn-sm" id="fs-btn-preview">🖼 Xem trước khung</button>
            <span class="row-desc">Tổng thời lượng: ${esc(totalDur)}s</span>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><h2 class="panel-title">Bảng thuộc tính</h2></div>
          ${inspectorHtml}
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <h2 class="panel-title">Timeline 4 Track</h2>
          <div class="row-desc">Nhấn vào clip để chỉnh sửa · Viền vàng (●) là phần đang bẩn</div>
        </div>
        <div class="timeline-board">
          <div class="timeline-track"><div class="timeline-label">Hình / Cảnh</div><div class="timeline-lane">${sceneClips}</div></div>
          <div class="timeline-track"><div class="timeline-label">Giọng đọc</div><div class="timeline-lane">${voiceClips}</div></div>
          <div class="timeline-track"><div class="timeline-label">Phụ đề</div><div class="timeline-lane">${subClips}</div></div>
          <div class="timeline-track"><div class="timeline-label">Camera</div><div class="timeline-lane">${camClips}</div></div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Duyệt QA trước khi xuất MP4 &amp; So sánh Trước/Sau</h2>
            <p class="panel-sub">Tỷ lệ cảnh tái sử dụng được: ${Math.round((plan.saved_scenes_ratio || 0) * 100)}%</p>
          </div>
          <div class="row-actions" style="flex-wrap:wrap">
            <button class="btn btn-sm" id="fs-btn-qa">🔍 Chạy QA</button>
            <select id="fs-export-mode" class="input-sm">
              <option value="incremental">Xuất gia tăng (Incremental)</option>
              <option value="full">Xuất toàn tập (Full)</option>
            </select>
            <select id="fs-export-backend" class="input-sm">
              <option value="auto">Backend: auto</option>
              <option value="gpu">Backend: gpu (nghiêm ngặt)</option>
              <option value="cpu">Backend: cpu</option>
            </select>
            <button class="btn btn-primary btn-sm" id="fs-btn-export">🚀 Đưa vào Dây chuyền xuất</button>
          </div>
        </div>
        <div class="qa-panel">
          <div class="qa-card">
            <div class="row-title"><strong>Phụ đề</strong> <span class="badge ${subQa.ok ? "badge-ok" : "badge-danger"}">${subQa.ok ? "OK" : `${subQa.issue_count} lỗi`}</span></div>
            <div class="row-desc">${(subQa.issues || []).map((i) => esc(i.message)).join(" · ") || "Bố cục phụ đề đạt chuẩn an toàn."}</div>
          </div>
          <div class="qa-card">
            <div class="row-title"><strong>Continuity (5 luật)</strong> <span class="badge ${contQa.ok ? "badge-ok" : "badge-warn"}">${contQa.ok ? "OK" : `${contQa.issue_count} cảnh báo`}</span></div>
            <div class="row-desc">${(contQa.issues || []).map((i) => esc(i.message || i.code)).join(" · ") || "Nhất quán hướng nhìn/ánh sáng/vị trí."}</div>
          </div>
          <div class="qa-card">
            <div class="row-title"><strong>Đồng bộ A/V</strong> <span class="badge ${avWarns.length ? "badge-warn" : "badge-ok"}">${avWarns.length ? `${avWarns.length} cảnh báo` : "OK"}</span></div>
            <div class="row-desc">${avWarns.map((w) => esc(w.message)).join(" · ") || "Thời lượng lời thoại khớp khung cảnh."}</div>
          </div>
        </div>
        <div style="margin-top:12px">
          <div class="field-lbl">Thay đổi so với bản chụp trước (${esc(diff.compared_with || "—")})</div>
          <div class="list-stack" style="margin-top:6px">${diffRows}</div>
        </div>
      </div>
    `;

    bindFilmStudioBar();
    document.querySelectorAll(".timeline-clip").forEach((el) => {
      el.onclick = () => {
        state.filmSelectedKind = el.dataset.kind;
        state.filmSelectedId = el.dataset.id;
        renderFilmStudio();
      };
    });
    if ($("fs-btn-preview")) {
      $("fs-btn-preview").onclick = async () => {
        const at = Number($("fs-preview-at").value || 0);
        state.filmPreviewAt = at;
        const scId = state.filmSelectedKind === "scene" ? state.filmSelectedId : "";
        try {
          const res = await api("/api/studio/preview", "POST", { project_dir: state.filmStudioPath, scene_id: scId, at_sec: at });
          state.filmPreviewUrl = res.png_data_url || "";
          toast(`Đã dựng khung xem trước ${res.scene_id} (${res.elapsed_ms} ms).`);
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-save-seg")) {
      $("fs-btn-save-seg").onclick = async () => {
        try {
          const res = await api("/api/studio/segment/update", "POST", {
            project_dir: state.filmStudioPath,
            segment_id: state.filmSelectedId,
            dst_text: $("fs-edit-dst").value,
            speaker: $("fs-edit-spk").value,
            start: Number($("fs-edit-start").value),
            end: Number($("fs-edit-end").value),
          });
          state.filmStudioData = res.state;
          state.filmQaData = null;
          toast("Đã lưu câu thoại & cập nhật Dirty Graph.");
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-save-sc")) {
      $("fs-btn-save-sc").onclick = async () => {
        try {
          const res = await api("/api/studio/scene/update", "POST", {
            project_dir: state.filmStudioPath,
            scene_id: state.filmSelectedId,
            duration: Number($("fs-sc-dur").value),
            camera_preset: $("fs-sc-cam").value,
          });
          state.filmStudioData = res.state;
          state.filmQaData = null;
          toast("Đã lưu cảnh & camera.");
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-auto-cam")) {
      $("fs-btn-auto-cam").onclick = async () => {
        try {
          const res = await api("/api/studio/scene/update", "POST", {
            project_dir: state.filmStudioPath,
            scene_id: state.filmSelectedId,
            auto_direct_camera: true,
          });
          state.filmStudioData = res.state;
          toast("Đã chạy Camera Director cho cảnh.");
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-qa")) {
      $("fs-btn-qa").onclick = async () => {
        try {
          state.filmQaData = await api("/api/studio/qa", "POST", { project_dir: state.filmStudioPath });
          toast(state.filmQaData.ok ? "QA đạt chuẩn!" : "QA phát hiện cảnh báo/lỗi.", state.filmQaData.ok ? "ok" : "warn");
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-export")) {
      $("fs-btn-export").onclick = async () => {
        try {
          const mode = $("fs-export-mode").value;
          const backend = $("fs-export-backend").value;
          const res = await api("/api/studio/export", "POST", { project_dir: state.filmStudioPath, mode, backend });
          if (res.reused_all) toast("Toàn bộ cảnh đều sạch — không cần dựng lại!");
          else toast(`Đã đưa job xuất (${mode}, ${backend}) vào Dây chuyền: ${res.job.id}`);
        } catch (e) { toast(e.message, "error"); }
      };
    }
  }

  function bindFilmStudioBar() {
    if ($("fs-proj-select")) {
      $("fs-proj-select").onchange = async (e) => {
        if (!e.target.value) return;
        state.filmStudioPath = e.target.value;
        state.filmPreviewUrl = "";
        state.filmQaData = null;
        state.filmSelectedId = "";
        await refreshCurrentTab(false);
      };
    }
    if ($("fs-btn-open")) {
      $("fs-btn-open").onclick = async () => {
        const p = $("fs-proj-path").value.trim();
        if (!p) return toast("Nhập đường dẫn dự án *.nzmproject.", "warn");
        try {
          state.filmStudioData = await api(`/api/studio/project?path=${encodeURIComponent(p)}`);
          state.filmStudioPath = state.filmStudioData.project.project_dir;
          state.filmPreviewUrl = "";
          state.filmQaData = null;
          state.filmSelectedId = "";
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-demo")) {
      $("fs-btn-demo").onclick = async () => {
        try {
          const res = await api("/api/studio/project/create-demo", "POST", {});
          state.filmStudioData = res;
          state.filmStudioPath = res.project.project_dir;
          state.filmPreviewUrl = "";
          state.filmQaData = null;
          state.filmSelectedId = "";
          const lp = await api("/api/studio/projects").catch(() => ({ projects: [] }));
          state.filmStudioProjects = lp.projects || [];
          toast("Đã tạo dự án phim mẫu Studio (3 cảnh).");
          renderFilmStudio();
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("fs-btn-refresh")) {
      $("fs-btn-refresh").onclick = () => refreshCurrentTab(false);
    }
  }

  // --- Tab: Production Queue (Q3) ---
  const QUEUE_STATUS_META = {
    done: { label: "Hoàn tất", cls: "badge-ok", icon: "🟢" },
    running: { label: "Đang chạy", cls: "badge-cyan", icon: "🔵" },
    waiting_resource: { label: "Chờ GPU", cls: "badge-warn", icon: "🟡" },
    paused: { label: "Tạm dừng", cls: "badge-warn", icon: "🟠" },
    interrupted: { label: "Bị ngắt", cls: "badge-warn", icon: "🟠" },
    error: { label: "Lỗi", cls: "badge-danger", icon: "🔴" },
    queued: { label: "Chờ xử lý", cls: "badge-muted", icon: "⚪" },
    cancelled: { label: "Đã hủy", cls: "badge-muted", icon: "⊘" },
  };

  function fmtEta(sec) {
    if (!sec || sec <= 0) return "—";
    if (sec < 60) return `~${Math.round(sec)}s`;
    const m = Math.floor(sec / 60);
    const s = Math.round(sec % 60);
    return `~${m}p${s ? `${s}s` : ""}`;
  }

  function renderQueue() {
    const qd = state.queueData || { jobs: [], summary: {} };
    const sm = qd.summary || {};
    const qjobs = qd.jobs || [];

    setHeader(
      "Dây chuyền sản xuất (Production Queue)",
      "Hàng đợi SQLite WAL lưu bền qua khởi động lại, hỗ trợ DAG bước, bỏ qua bước hợp lệ, tạm dừng, thử lại & khôi phục.",
      `
        <button class="btn btn-primary btn-sm" id="tb-q-add">➕ Thêm lô mẫu</button>
        <button class="btn btn-sm" id="tb-q-refresh">↻ Làm mới</button>
      `
    );
    $("tb-q-refresh").onclick = async () => { await refreshCurrentTab(true); toast("Đã làm mới hàng đợi."); };
    $("tb-q-add").onclick = () => openQueueAddModal();

    const rowsHtml = qjobs.map((j) => {
      const m = QUEUE_STATUS_META[j.status] || { label: j.status, cls: "badge-muted", icon: "⚪" };
      const canPause = j.status === "queued" || j.status === "running" || j.status === "waiting_resource";
      const canResume = j.status === "paused" || j.status === "interrupted";
      const canRetry = j.status === "error" || j.status === "cancelled" || j.status === "interrupted";
      const canCancel = j.status === "queued" || j.status === "running" || j.status === "waiting_resource" || j.status === "paused";
      const canDel = j.status === "done" || j.status === "error" || j.status === "cancelled";
      const stepDesc = j.current_step_title || j.current_step || `${j.steps_done}/${j.steps_total} bước`;
      return `
        <div class="row-item">
          <div class="row-main">
            <div class="row-title">
              <strong>${esc(j.title)}</strong>
              <span class="badge ${m.cls}">${m.icon} ${esc(m.label)}</span>
              <span class="badge badge-muted">P${esc(j.priority)}</span>
              <span class="badge badge-muted">${esc(j.steps_done)}/${esc(j.steps_total)} bước</span>
              ${j.eta_s > 0 ? `<span class="badge badge-info">ETA ${esc(fmtEta(j.eta_s))}</span>` : ""}
            </div>
            <div class="row-desc">
              ${esc(stepDesc)}${j.current_resource ? ` • Slot: <code>${esc(j.current_resource)}</code>` : ""}${j.project_path ? ` • <code>${esc(j.project_path)}</code>` : ""}
              ${j.error ? `<span style="color:#fca5a5"> • ${esc(j.error)}</span>` : ""}
            </div>
            <div class="q-progress-track">
              <div class="q-progress-fill ${esc(j.status)}" style="width:${esc(j.progress_pct)}%"></div>
            </div>
          </div>
          <div class="row-actions">
            <strong style="min-width:38px;text-align:right;font-size:12.5px">${esc(j.progress_pct)}%</strong>
            ${canPause ? `<button class="btn btn-sm" data-q-act="pause" data-q-id="${esc(j.id)}">⏸ Tạm dừng</button>` : ""}
            ${canResume ? `<button class="btn btn-ok btn-sm" data-q-act="resume" data-q-id="${esc(j.id)}">▶ Tiếp tục</button>` : ""}
            ${canRetry ? `<button class="btn btn-warn btn-sm" data-q-act="retry" data-q-id="${esc(j.id)}">↻ Thử lại</button>` : ""}
            ${canCancel ? `<button class="btn btn-danger btn-sm" data-q-act="cancel" data-q-id="${esc(j.id)}">■ Hủy</button>` : ""}
            <button class="btn btn-sm" data-q-detail="${esc(j.id)}">▤ Chi tiết</button>
            ${canDel ? `<button class="btn btn-sm" data-q-act="delete" data-q-id="${esc(j.id)}" title="Xóa khỏi lịch sử">🗑</button>` : ""}
          </div>
        </div>
      `;
    }).join("");

    $("content").innerHTML = `
      <div class="stats-grid">
        <div class="stat-card"><div class="stat-label">Đang chạy</div><div class="stat-value">${esc(sm.running || 0)}</div><div class="stat-sub">${esc(sm.queued || 0)} chờ xử lý</div></div>
        <div class="stat-card"><div class="stat-label">Chờ GPU / Slot</div><div class="stat-value">${esc(sm.waiting_resource || 0)}</div><div class="stat-sub">Điều phối qua Resource Governor</div></div>
        <div class="stat-card"><div class="stat-label">Tạm dừng / Bị ngắt</div><div class="stat-value">${esc((sm.paused || 0) + (sm.interrupted || 0))}</div><div class="stat-sub">${esc(sm.error || 0)} lỗi</div></div>
        <div class="stat-card"><div class="stat-label">Hoàn tất</div><div class="stat-value">${esc(sm.done || 0)}</div><div class="stat-sub">Tổng ${esc(sm.total || 0)} công việc</div></div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Danh sách lô sản xuất</h2>
            <p class="panel-sub">Tự động cập nhật khi có tác vụ đang hoạt động. An toàn khi đóng/mở lại ứng dụng.</p>
          </div>
        </div>
        <div class="list-stack">${rowsHtml || `<div class="loading-box">Chưa có công việc nào trong dây chuyền. Bấm <strong>➕ Thêm lô mẫu</strong> để thử nghiệm.</div>`}</div>
      </div>
    `;

    document.querySelectorAll("[data-q-act]").forEach((btn) => {
      btn.onclick = async () => {
        const jid = btn.dataset.qId;
        const act = btn.dataset.qAct;
        try {
          await api(`/api/queue/${jid}/${act}`, "POST", {});
          toast(`Đã thực hiện: ${act} (${jid.slice(0, 6)}).`);
          await refreshCurrentTab(false);
        } catch (e) { toast(e.message, "error"); }
      };
    });
    document.querySelectorAll("[data-q-detail]").forEach((btn) => {
      btn.onclick = () => openQueueDetailModal(btn.dataset.qDetail);
    });

    const hasActive = (sm.running || 0) + (sm.waiting_resource || 0) + (sm.queued || 0) > 0;
    if (hasActive && !state.queuePollTimer) {
      state.queuePollTimer = setInterval(async () => {
        if (state.tab !== "queue") { stopQueuePolling(); return; }
        try {
          state.queueData = await api("/api/queue");
          await loadOverview(false);
          renderQueue();
        } catch { stopQueuePolling(); }
      }, 1500);
    } else if (!hasActive) {
      stopQueuePolling();
    }
  }

  function openQueueAddModal() {
    openModal(
      "Thêm công việc vào dây chuyền",
      "Tạo một công việc DAG mẫu (kiểm tra → dịch → TTS → render) lưu bền trong SQLite.",
      `
        <div class="form-grid">
          <div class="form-group">
            <label class="form-label">Tên công việc</label>
            <input class="input" id="q-new-title" value="Tập mẫu 01" />
          </div>
          <div class="form-group">
            <label class="form-label">Độ ưu tiên (1 cao nhất – 5 thấp nhất)</label>
            <select id="q-new-prio">
              <option value="1">P1 — Rất cao</option>
              <option value="2">P2 — Cao</option>
              <option value="3" selected>P3 — Bình thường</option>
              <option value="4">P4 — Thấp</option>
              <option value="5">P5 — Chạy nền</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">Đường dẫn dự án *.nzmproject (tùy chọn)</label>
          <input class="input" id="q-new-proj" placeholder="D:\\Projects\\Tap_01.nzmproject" />
        </div>
      `,
      `
        <button class="btn btn-sm" id="q-new-cancel">Đóng</button>
        <button class="btn btn-primary btn-sm" id="q-new-submit">➕ Đưa vào hàng đợi</button>
      `
    );
    $("q-new-cancel").onclick = closeModal;
    $("q-new-submit").onclick = async () => {
      const title = ($("q-new-title").value || "").trim() || "Tập mẫu";
      const priority = Number($("q-new-prio").value || 3);
      const project_path = ($("q-new-proj").value || "").trim();
      const steps = [
        { step_key: "prepare", title: "Chuẩn bị dự án", depends_on: [], handler_kind: "noop" },
        { step_key: "asr", title: "Nhận dạng lời nói", depends_on: ["prepare"], resource_class: "cpu_worker", handler_kind: "noop" },
        { step_key: "tts", title: "Tạo giọng đọc", depends_on: ["asr"], resource_class: "gpu_light", handler_kind: "noop" },
        { step_key: "render", title: "Dựng video MP4", depends_on: ["tts"], resource_class: "gpu_heavy", handler_kind: "noop" },
      ];
      try {
        await api("/api/queue/submit", "POST", { title, priority, project_path, steps });
        toast(`Đã thêm "${title}" vào dây chuyền.`);
        closeModal();
        await refreshCurrentTab(false);
      } catch (e) { toast(e.message, "error"); }
    };
  }

  async function openQueueDetailModal(jobId) {
    try {
      const j = await api(`/api/queue/${jobId}`);
      const stepsHtml = (j.steps || []).map((s) => {
        const m = QUEUE_STATUS_META[s.status] || { label: s.status, cls: "badge-muted", icon: "⚪" };
        const deps = (s.depends_on || []).length ? `chờ: ${s.depends_on.join(", ")}` : "bước đầu";
        return `
          <div class="row-item" style="padding:8px 12px">
            <div class="row-main">
              <div class="row-title">
                <code>${esc(s.step_key)}</code>
                <span class="badge ${m.cls}">${m.icon} ${esc(m.label)}</span>
                <span class="badge badge-muted">${esc(deps)}</span>
                ${s.resource_class ? `<span class="badge badge-info">${esc(s.resource_class)}</span>` : ""}
              </div>
              <div class="row-desc">${esc(s.title)} • Lần thử: ${esc(s.attempts)}/${esc(s.max_retries + 1)} • ${esc(s.duration_ms)} ms${s.error ? ` • <span style="color:#fca5a5">${esc(s.error)}</span>` : ""}</div>
            </div>
            <strong>${esc(s.progress)}%</strong>
          </div>
        `;
      }).join("");
      const evTxt = (j.events || []).map((e) => `[${e.level.toUpperCase()}]${e.step_key ? ` (${e.step_key})` : ""} ${e.message}`).join("\n");
      openModal(
        j.title,
        `ID: ${j.id} • Ưu tiên P${j.priority} • ${j.progress_pct}%`,
        `
          <div class="list-stack">${stepsHtml}</div>
          <pre class="studio-result" style="max-height:200px">${esc(evTxt || "Chưa có sự kiện.")}</pre>
        `,
        `<button class="btn btn-sm" onclick="document.getElementById('modal-close').click()">Đóng</button>`
      );
    } catch (e) { toast(e.message, "error"); }
  }

  // --- Tab 1: Apps ---
  function renderApps() {
    const ov = state.overview;
    const hw = ov.hardware || {};
    const regApps = (ov.apps || []).filter((a) => !a.service);
    const readyCount = regApps.filter((a) => a.ready).length;
    const runningCount = regApps.filter((a) => a.running).length;
    const cats = ["Tất cả", ...new Set(regApps.map((a) => a.category))];

    setHeader(
      "Ứng dụng nZ Media",
      "Quản lý, cấu hình Zero-CUDA / Legacy và mở nhanh toàn bộ các app media trong bộ nZ_Media.",
      `
        <button class="btn btn-sm" id="tb-open-root">📂 Mở thư mục</button>
        <button class="btn btn-sm" id="tb-refresh">↻ Làm mới</button>
      `
    );
    $("tb-open-root").onclick = () => api("/api/system/open-folder", "POST", { key: "root" });
    $("tb-refresh").onclick = async () => { await refreshCurrentTab(true); toast("Đã làm mới trạng thái."); };

    const q = state.search.trim().toLowerCase();
    const filtered = regApps.filter((a) => {
      if (state.category !== "Tất cả" && a.category !== state.category) return false;
      if (q && !`${a.name} ${a.tagline} ${a.id}`.toLowerCase().includes(q)) return false;
      return true;
    });

    const initials = (name) => {
      const parts = String(name).replace(/^nZ\s+/i, "").split(/[\sA-Z]/).filter(Boolean);
      const raw = String(name).replace(/^nZ\s+/i, "");
      return (raw.slice(0, 2) || "nM").toUpperCase();
    };

    const tilesHtml = filtered.map((a) => {
      const dotCls = a.running ? "running" : (a.ready ? "ready" : "warn");
      const dotTitle = a.running ? `Đang chạy (PID ${a.running_info?.pid})` : (a.ready ? "Sẵn sàng" : `Thiếu gói: ${a.missing.join(", ")}`);
      const iconHtml = a.has_icon
        ? `<img class="app-icon" src="/icon/${esc(a.id)}" alt="${esc(a.name)}" />`
        : `<div class="app-icon-fallback" style="--accent:${esc(a.accent)}">${esc(initials(a.name))}</div>`;
      const badges = [
        a.running ? `<span class="badge badge-cyan">● Đang chạy</span>` : "",
        a.ready ? `<span class="badge badge-ok">Sẵn sàng</span>` : `<span class="badge badge-warn">Thiếu ${a.missing.length} gói</span>`,
        a.is_zero_torch ? `<span class="badge badge-info">0% CUDA</span>` : `<span class="badge badge-muted">venv app</span>`,
      ].filter(Boolean).join(" ");

      return `
        <article class="app-tile ${a.running ? "running" : ""}" style="--accent:${esc(a.accent)}">
          <div class="tile-top-bar">
            <span class="tile-status-dot ${dotCls}" title="${esc(dotTitle)}"></span>
            <button class="tile-detail-btn" data-detail="${esc(a.id)}" title="Chi tiết & cấu hình">ⓘ</button>
          </div>
          <div class="tile-main" data-detail="${esc(a.id)}">
            ${iconHtml}
            <div class="tile-name">${esc(a.name)}</div>
            <div class="tile-tagline">${esc(a.tagline)}</div>
            <div class="chips" style="justify-content:center">${badges}</div>
          </div>
          <div class="tile-actions">
            ${
              a.running
                ? `<button class="btn btn-danger btn-tile-main" data-stop="${esc(a.id)}">■ Dừng</button>`
                : `<button class="btn btn-primary btn-tile-main" data-launch="${esc(a.id)}">▶ Mở</button>`
            }
            <button class="btn btn-sm" data-folder="${esc(a.id)}" title="Mở thư mục ứng dụng">📂</button>
          </div>
        </article>
      `;
    }).join("");

    $("content").innerHTML = `
      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">Ứng dụng tích hợp</div>
          <div class="stat-value">${readyCount} / ${regApps.length}</div>
          <div class="stat-sub">${runningCount} đang chạy • kèm dịch vụ VisionAI</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Lõi Media (nzm.exe)</div>
          <div class="stat-value">${hw.nzm_found ? esc(hw.nzm_size_mb + " MB") : "Thiếu"}</div>
          <div class="stat-sub">${esc(hw.nzm_version || "Cần build")} • ${hw.nvenc ? "NVENC OK" : "D3D11/CPU"}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Engine AI Zero-CUDA</div>
          <div class="stat-value">${hw.directml_ready && hw.tts_deps_ready ? "Sẵn sàng" : "Thiếu"}</div>
          <div class="stat-sub">DirectML: ${hw.directml_ready ? "OK" : "Không"} • tts_deps: ${hw.tts_deps_ready ? "OK" : "Không"}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Kho Models AI</div>
          <div class="stat-value">${ov.models_summary.installed} / ${ov.models_summary.total}</div>
          <div class="stat-sub">Whisper • VAD • MDX-Net • YAMNet • TTS</div>
        </div>
      </div>

      <div class="toolbar">
        <div class="filter-pills">
          ${cats.map((c) => `<button class="pill ${state.category === c ? "active" : ""}" data-cat="${esc(c)}">${esc(c)}</button>`).join("")}
        </div>
        <input class="input" id="app-search" style="min-width:240px" placeholder="Tìm ứng dụng..." value="${esc(state.search)}" />
      </div>

      <div class="apps-grid">${tilesHtml || `<div class="loading-box">Không khớp ứng dụng nào.</div>`}</div>
    `;

    document.querySelectorAll("[data-cat]").forEach((b) => {
      b.onclick = () => { state.category = b.dataset.cat; renderApps(); };
    });
    $("app-search").oninput = (e) => { state.search = e.target.value; renderApps(); };
    document.querySelectorAll("[data-detail]").forEach((el) => {
      el.onclick = () => openAppModal(el.dataset.detail);
    });
    document.querySelectorAll("[data-launch]").forEach((btn) => {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const r = await api(`/api/apps/${btn.dataset.launch}/launch`, "POST");
          toast(`Đã mở ứng dụng (PID ${r.pid}).`);
          await refreshCurrentTab(false);
        } catch (e) {
          toast(e.message, "error");
          btn.disabled = false;
        }
      };
    });
    document.querySelectorAll("[data-stop]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api(`/api/apps/${btn.dataset.stop}/stop`, "POST");
          toast("Đã dừng ứng dụng.");
          await refreshCurrentTab(false);
        } catch (e) { toast(e.message, "error"); }
      };
    });
    document.querySelectorAll("[data-folder]").forEach((btn) => {
      btn.onclick = () => api("/api/system/open-folder", "POST", { app_id: btn.dataset.folder });
    });
  }

  function openAppModal(appId) {
    const a = (state.overview.apps || []).find((x) => x.id === appId);
    if (!a) return;
    const modChips = Object.entries(a.checked || {})
      .map(([m, ok]) => `<span class="chip ${ok ? "ok" : "missing"}">${ok ? "✓" : "⚠"} ${esc(m)}</span>`)
      .join("");
    const overrideRows = (a.ai_env_keys || []).map((k) => {
      const cur = a.overrides[k] || "default";
      return `
        <div class="form-group">
          <label class="form-label"><code>${esc(k)}</code></label>
          <select data-ov-key="${esc(k)}">
            <option value="default" ${cur === "default" ? "selected" : ""}>Theo mặc định hệ thống</option>
            <option value="auto" ${cur === "auto" ? "selected" : ""}>auto (nzm ưu tiên)</option>
            <option value="nzm" ${cur === "nzm" ? "selected" : ""}>nzm (bắt buộc 0% CUDA)</option>
            <option value="legacy" ${cur === "legacy" ? "selected" : ""}>legacy (quay lại cũ)</option>
          </select>
        </div>
      `;
    }).join("");

    const iconHtml = a.has_icon
      ? `<img class="app-icon" src="/icon/${esc(a.id)}" alt="${esc(a.name)}" />`
      : `<div class="app-icon-fallback" style="--accent:${esc(a.accent)}">TV</div>`;

    openModal(
      a.name,
      `ID: ${a.id} • v${a.version} • ${a.category}`,
      `
        <div class="app-head">
          ${iconHtml}
          <div class="app-meta">
            <div class="app-title-row">
              <span class="app-name">${esc(a.name)}</span>
              <span class="badge ${a.ready ? "badge-ok" : "badge-warn"}">${a.ready ? "Sẵn sàng" : "Thiếu gói"}</span>
              ${a.running ? `<span class="badge badge-cyan">Đang chạy PID ${esc(a.running_info?.pid)}</span>` : ""}
            </div>
            <div class="app-tagline">${esc(a.description)}</div>
          </div>
        </div>
        <div class="panel" style="margin:0;padding:12px 14px">
          <div class="form-label" style="margin-bottom:6px">Môi trường Python thực thi (${esc(a.python_source)})</div>
          <div style="font-size:12px;color:var(--text-dim);word-break:break-all;margin-bottom:8px"><code>${esc(a.python || "Chưa có")}</code></div>
          <div class="chips">${modChips || `<span class="chip ok">Không yêu cầu kiểm tra thêm</span>`}</div>
          ${a.cli_name ? `<div style="margin-top:8px;font-size:12px;color:var(--text-dim)">Lệnh CLI: <code>bin\\${esc(a.cli_name)}.bat</code></div>` : ""}
        </div>
        ${overrideRows ? `
          <div class="panel" style="margin:0;padding:12px 14px">
            <div class="form-label" style="margin-bottom:8px">Ghi đè backend AI riêng cho ứng dụng</div>
            <div class="form-grid">${overrideRows}</div>
          </div>
        ` : ""}
        <div id="modal-log-wrap"></div>
      `,
      `
        <button class="btn btn-sm" id="m-open-dir">📂 Thư mục</button>
        <button class="btn btn-sm" id="m-view-log">▤ Xem log</button>
        ${overrideRows ? `<button class="btn btn-ok btn-sm" id="m-save-ov">💾 Lưu cấu hình</button>` : ""}
        ${
          a.running
            ? `<button class="btn btn-danger" id="m-stop">■ Dừng</button>`
            : `<button class="btn btn-primary" id="m-launch">▶ Mở ứng dụng</button>`
        }
      `
    );

    $("m-open-dir").onclick = () => api("/api/system/open-folder", "POST", { app_id: a.id });
    $("m-view-log").onclick = async () => {
      const r = await api(`/api/apps/${a.id}/log`);
      $("modal-log-wrap").innerHTML = `<pre class="studio-result" style="max-height:180px">${esc(r.log)}</pre>`;
    };
    if ($("m-save-ov")) {
      $("m-save-ov").onclick = async () => {
        const kv = {};
        document.querySelectorAll("[data-ov-key]").forEach((s) => { kv[s.dataset.ovKey] = s.value; });
        await api("/api/settings", "POST", { app_overrides: { [a.id]: kv } });
        toast(`Đã lưu cấu hình AI cho ${a.name}.`);
        await refreshCurrentTab(false);
        closeModal();
      };
    }
    if ($("m-launch")) {
      $("m-launch").onclick = async () => {
        try {
          const r = await api(`/api/apps/${a.id}/launch`, "POST");
          toast(`Đã mở ${a.name} (PID ${r.pid}).`);
          closeModal();
          await refreshCurrentTab(false);
        } catch (e) { toast(e.message, "error"); }
      };
    }
    if ($("m-stop")) {
      $("m-stop").onclick = async () => {
        await api(`/api/apps/${a.id}/stop`, "POST");
        toast(`Đã dừng ${a.name}.`);
        closeModal();
        await refreshCurrentTab(false);
      };
    }
  }

  // --- Tab 2: AI Engine & Models ---
  function renderAiTab() {
    const ad = (state.overview.settings || {}).ai_defaults || {};
    const m = state.models || { nzm_models: [], onnx_models: [], tts_models: [], vision_ai: {} };
    const vis = m.vision_ai || {};

    setHeader(
      "Engine AI & Models (Zero-CUDA)",
      "Quản lý backend mặc định, dịch vụ nZ VisionAI (Qwen3-VL-4B), kho model ASR/VAD & DirectML ONNX.",
      `
        <button class="btn btn-sm" id="tb-verify-all">✓ Kiểm SHA-256</button>
        <button class="btn btn-sm" id="tb-open-models">📂 models/</button>
      `
    );
    $("tb-open-models").onclick = () => api("/api/system/open-folder", "POST", { key: "models" });
    $("tb-verify-all").onclick = async () => {
      const { job } = await api("/api/models/verify", "POST", {});
      watchJob(job.id, { keepOpen: true });
    };

    const opt = (val, cur) => `<option value="${val}" ${cur === val ? "selected" : ""}>${val}</option>`;
    const nzmRows = (m.nzm_models || []).map((x) => {
      const stCls = x.verify_status === "ok" ? "badge-ok" : (x.installed ? "badge-warn" : (x.verify_status === "other_variant" ? "badge-info" : "badge-muted"));
      return `
        <div class="row-item">
          <div class="row-main">
            <div class="row-title">
              <code>${esc(x.id)}</code>
              <span class="badge ${stCls}">${esc(x.verify_status || (x.installed ? "đã cài" : "chưa có"))}</span>
              <span class="badge badge-muted">${esc(x.size_mb)} MB</span>
            </div>
            <div class="row-desc">${esc(x.description || "")}</div>
          </div>
          <div class="row-actions">
            ${x.installed
              ? `<button class="btn btn-sm" data-m-verify="${esc(x.id)}">✓ Kiểm</button>
                 <button class="btn btn-danger btn-sm" data-m-remove="${esc(x.id)}">🗑 Xóa</button>`
              : `<button class="btn btn-primary btn-sm" data-m-dl="${esc(x.id)}">⬇ Tải</button>`}
          </div>
        </div>
      `;
    }).join("");

    const onnxRows = (m.onnx_models || []).map((x) => {
      const vSt = x.verify_status || (x.installed ? "installed" : "missing");
      const badgeCls = vSt === "verified" ? "badge-ok" : (vSt === "missing" ? "badge-muted" : "badge-danger");
      const badgeTxt = vSt === "verified" ? "Đã xác minh SHA-256" : (vSt === "missing" ? "Chưa có" : `Hỏng SHA-256 (${vSt})`);
      return `
      <div class="row-item">
        <div class="row-main">
          <div class="row-title">
            <strong>${esc(x.name)}</strong>
            <span class="badge ${badgeCls}">${esc(badgeTxt)}</span>
            <span class="badge badge-cyan">${esc(x.size_mb)} MB</span>
          </div>
          <div class="row-desc">${esc(x.description)} • <code>${esc(x.rel_path)}</code></div>
        </div>
        <div class="row-actions">
          <button class="btn ${x.verified ? "btn-sm" : "btn-primary btn-sm"}" data-m-dl="${esc(x.id)}">${x.installed ? "↻ Kiểm/Tải lại" : "⬇ Tải"}</button>
        </div>
      </div>
    `;
    }).join("");

    const ttsRows = (m.tts_models || []).map((x) => {
      const vSt = x.verify_status || (x.installed ? "installed_unverified" : "missing");
      const badgeCls = vSt === "installed_unverified" ? "badge-ok" : (vSt === "incomplete" ? "badge-warn" : "badge-muted");
      const badgeTxt = vSt === "installed_unverified" ? `${x.source} · chưa hash` : (vSt === "incomplete" ? "Thiếu file" : "Chưa có");
      return `
      <div class="row-item">
        <div class="row-main">
          <div class="row-title">
            <strong>${esc(x.name)}</strong>
            <span class="badge ${badgeCls}">${esc(badgeTxt)}</span>
            <span class="badge badge-muted">${esc(x.size_mb)} MB</span>
          </div>
          <div class="row-desc">${esc(x.note)}</div>
        </div>
      </div>
    `;
    }).join("");

    $("content").innerHTML = `
      ${resPanelHtml}
      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Cấu hình backend AI mặc định toàn hệ</h2>
            <p class="panel-sub">Áp dụng khi mở app từ nZ Media System. Đổi về <code>legacy</code> nếu cần đối chiếu/quay lại PyTorch cũ.</p>
          </div>
          <button class="btn btn-ok btn-sm" id="btn-save-ai">💾 Lưu mặc định</button>
        </div>
        <div class="form-grid">
          <div class="form-group"><label class="form-label">ASR (Nhận dạng lời nói)</label><select id="ai-asr">${opt("auto", ad.asr)}${opt("nzm", ad.asr)}${opt("legacy", ad.asr)}</select></div>
          <div class="form-group"><label class="form-label">Tách giọng / nhạc nền</label><select id="ai-sep">${opt("auto", ad.separate)}${opt("nzm", ad.separate)}${opt("legacy", ad.separate)}</select></div>
          <div class="form-group"><label class="form-label">Phân loại âm thanh</label><select id="ai-cls">${opt("auto", ad.classify)}${opt("nzm", ad.classify)}${opt("legacy", ad.classify)}</select></div>
          <div class="form-group"><label class="form-label">TTS Tiếng Việt</label><select id="ai-tts">${opt("auto", ad.tts)}${opt("nzm", ad.tts)}${opt("legacy", ad.tts)}</select></div>
          <div class="form-group"><label class="form-label">Profile TTS ONNX</label><select id="ai-tts-mode">${opt("auto", ad.tts_mode)}${opt("dml", ad.tts_mode)}${opt("cpu-int8", ad.tts_mode)}${opt("cpu-nano", ad.tts_mode)}${opt("nano-dml", ad.tts_mode)}</select></div>
          <div class="form-group" style="justify-content:center">
            <label class="form-label">Hậu kỳ TTS --polish (-16 LUFS)</label>
            <label class="switch"><input type="checkbox" id="ai-tts-polish" ${ad.tts_polish ? "checked" : ""} /><span class="switch-slider"></span></label>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">nZ VisionAI (Qwen3-VL-4B Local)</h2>
            <p class="panel-sub">Dịch vụ AI nhìn ảnh & dịch Trung→Việt dùng chung cho nZ TranslateVideo & nZ ComicVideoEditor.</p>
          </div>
          <div class="row-actions">
            <span class="badge ${vis.running ? "badge-ok" : "badge-muted"}">${vis.running ? `Đang chạy :${vis.server_port}` : "Đang nghỉ"}</span>
            <button class="btn btn-primary btn-sm" id="btn-vis-start">▶ Bật</button>
            <button class="btn btn-danger btn-sm" id="btn-vis-stop">■ Tắt</button>
            <button class="btn btn-sm" id="btn-vis-install">⬇ Cài đặt</button>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Whisper & VAD (nzm models — SHA-256 ghim gốc)</h2>
            <p class="panel-sub">Lưu tại <code>${esc(m.models_dir)}</code> • Sidecar <code>${esc(m.ai_dir)}</code></p>
          </div>
        </div>
        <div class="list-stack">${nzmRows}</div>
      </div>

      <div class="panel">
        <div class="panel-head"><div><h2 class="panel-title">ONNX DirectML (Tách nhạc & Phân loại âm)</h2><p class="panel-sub">Chạy trên NVIDIA, AMD, Intel DX12 hoặc CPU dự phòng.</p></div></div>
        <div class="list-stack">${onnxRows}</div>
      </div>

      <div class="panel">
        <div class="panel-head"><div><h2 class="panel-title">VieNeu-TTS ONNX Snapshots</h2><p class="panel-sub">Tự động nhận từ <code>models/tts/</code> hoặc cache Hugging Face.</p></div></div>
        <div class="list-stack">${ttsRows}</div>
      </div>
    `;

    $("btn-save-ai").onclick = async () => {
      await api("/api/settings", "POST", {
        ai_defaults: {
          asr: $("ai-asr").value,
          separate: $("ai-sep").value,
          classify: $("ai-cls").value,
          tts: $("ai-tts").value,
          tts_mode: $("ai-tts-mode").value,
          tts_polish: $("ai-tts-polish").checked,
        },
      });
      toast("Đã lưu cấu hình AI mặc định.");
      await loadOverview(false);
    };
    $("btn-vis-start").onclick = async () => watchJob((await api("/api/vision/start", "POST")).job.id);
    $("btn-vis-stop").onclick = async () => watchJob((await api("/api/vision/stop", "POST")).job.id);
    $("btn-vis-install").onclick = async () => watchJob((await api("/api/vision/install", "POST")).job.id, { keepOpen: true });

    document.querySelectorAll("[data-m-dl]").forEach((b) => {
      b.onclick = async () => watchJob((await api("/api/models/download", "POST", { id: b.dataset.mDl })).job.id);
    });
    document.querySelectorAll("[data-m-verify]").forEach((b) => {
      b.onclick = async () => watchJob((await api("/api/models/verify", "POST", { id: b.dataset.mVerify })).job.id, { keepOpen: true });
    });
    document.querySelectorAll("[data-m-remove]").forEach((b) => {
      b.onclick = async () => {
        if (!confirm(`Xóa model \`${b.dataset.mRemove}\`?`)) return;
        watchJob((await api("/api/models/remove", "POST", { id: b.dataset.mRemove })).job.id);
      };
    });
  }

  // --- Tab 3: Quick Studio ---
  function renderStudio() {
    setHeader(
      "Thử nhanh nzm (Zero-CUDA Studio)",
      "Chạy trực tiếp các lệnh nzm transcribe, separate, classify, tts và info kèm log tiến trình thật."
    );
    const voices = (state.voices && state.voices.voices) || [];
    const tones = (state.voices && state.voices.tones) || {};
    const op = state.studioOp;

    const ops = [
      ["transcribe", "Nhận dạng lời nói"],
      ["separate", "Tách giọng/nhạc"],
      ["classify", "Phân loại âm"],
      ["tts", "Đọc tiếng Việt"],
      ["info", "Đo LUFS/Info"],
    ];

    const root = (state.overview && state.overview.root_dir) || "";
    const sepJoin = (...parts) => (root ? [root, ...parts].join("\\") : parts.join("\\"));

    let formHtml = "";
    if (op === "transcribe") {
      formHtml = `
        <div class="form-grid">
          <div class="form-group" style="grid-column:1/-1"><label class="form-label">Đường dẫn audio / video</label><input class="input" id="st-in" value="${esc(sepJoin("examples", "mai", "voice0.wav"))}" /></div>
          <div class="form-group"><label class="form-label">Model</label><select id="st-model"><option value="small-q5">small-q5</option><option value="tiny-q5">tiny-q5</option><option value="large-v3-turbo-q5">large-v3-turbo-q5</option></select></div>
          <div class="form-group"><label class="form-label">Ngôn ngữ</label><input class="input" id="st-lang" value="vi" /></div>
          <div class="form-group"><label class="form-label">Backend</label><select id="st-backend"><option value="auto">auto</option><option value="cpu">cpu</option><option value="gpu">gpu</option></select></div>
          <div class="form-group"><label class="form-label">Hotwords</label><input class="input" id="st-hot" placeholder="tên riêng, thuật ngữ..." /></div>
        </div>
      `;
    } else if (op === "separate") {
      formHtml = `
        <div class="form-grid">
          <div class="form-group" style="grid-column:1/-1"><label class="form-label">File audio / video</label><input class="input" id="st-in" value="${esc(sepJoin("examples", "mai", "mix.wav"))}" /></div>
          <div class="form-group" style="grid-column:1/-1"><label class="form-label">Thư mục đầu ra</label><input class="input" id="st-outdir" value="${esc(sepJoin("data", "_system", "studio_out", "sep"))}" /></div>
          <div class="form-group"><label class="form-label">Stem</label><select id="st-stem"><option value="both">both</option><option value="vocals">vocals</option><option value="music">music</option></select></div>
          <div class="form-group"><label class="form-label">Sample rate</label><select id="st-sr"><option value="44100">44100</option><option value="16000">16000</option><option value="48000">48000</option></select></div>
          <div class="form-group"><label class="form-label">Backend</label><select id="st-backend"><option value="auto">auto</option><option value="gpu">gpu</option><option value="cpu">cpu</option></select></div>
        </div>
      `;
    } else if (op === "classify") {
      formHtml = `
        <div class="form-grid">
          <div class="form-group" style="grid-column:1/-1"><label class="form-label">File audio / video</label><input class="input" id="st-in" value="${esc(sepJoin("examples", "mai", "voice0.wav"))}" /></div>
          <div class="form-group"><label class="form-label">Spans</label><input class="input" id="st-spans" value="prescan" /></div>
          <div class="form-group"><label class="form-label">Backend</label><select id="st-backend"><option value="auto">auto</option><option value="gpu">gpu</option><option value="cpu">cpu</option></select></div>
        </div>
      `;
    } else if (op === "tts") {
      const vOpts = voices.length
        ? voices.map((v) => `<option value="${esc(v.id)}">${esc(v.label || v.id)}</option>`).join("")
        : `<option value="mai_anh">mai_anh</option>`;
      const tOpts = Object.keys(tones).length
        ? Object.entries(tones).map(([k, v]) => `<option value="${esc(k)}">${esc(v.label || k)}</option>`).join("")
        : `<option value="goc">Gốc</option>`;
      formHtml = `
        <div class="form-grid">
          <div class="form-group" style="grid-column:1/-1"><label class="form-label">Văn bản tiếng Việt</label><textarea id="st-text" rows="3">Xin chào, đây là bản đọc thử hoàn toàn không dùng CUDA từ nZ Media System.</textarea></div>
          <div class="form-group"><label class="form-label">Giọng đọc (${voices.length || 18})</label><select id="st-voice">${vOpts}</select></div>
          <div class="form-group"><label class="form-label">Sắc thái</label><select id="st-tone">${tOpts}</select></div>
          <div class="form-group"><label class="form-label">Profile</label><select id="st-mode"><option value="auto">auto (Turbo int8 + MOSS DML)</option><option value="cpu-nano">cpu-nano (nhẹ nhất)</option><option value="dml">dml (fp32)</option><option value="cpu-int8">cpu-int8</option></select></div>
          <div class="form-group"><label class="form-label">Tốc độ</label><input class="input" id="st-speed" value="1.0" /></div>
        </div>
      `;
    } else {
      formHtml = `
        <div class="form-group"><label class="form-label">Đường dẫn file WAV / MP3</label><input class="input" id="st-in" value="${esc(sepJoin("examples", "mai", "voice0.wav"))}" /></div>
      `;
    }

    $("content").innerHTML = `
      <div class="toolbar">
        <div class="filter-pills">
          ${ops.map(([k, lbl]) => `<button class="pill ${op === k ? "active" : ""}" data-op="${k}">${esc(lbl)}</button>`).join("")}
        </div>
        <button class="btn btn-sm" id="st-open-out">📂 studio_out/</button>
      </div>
      <div class="panel">
        ${formHtml}
        <div style="margin-top:14px;display:flex;gap:8px;align-items:center">
          <button class="btn btn-primary" id="st-run">▶ Chạy tác vụ</button>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2 class="panel-title">Kết quả JSON</h2></div>
        <pre class="studio-result" id="st-result">${esc(state.studioResult ? JSON.stringify(state.studioResult, null, 2) : "Chưa chạy tác vụ nào.")}</pre>
      </div>
    `;

    document.querySelectorAll("[data-op]").forEach((b) => {
      b.onclick = () => { state.studioOp = b.dataset.op; renderStudio(); };
    });
    $("st-open-out").onclick = () => api("/api/system/open-folder", "POST", { key: "data" });
    $("st-run").onclick = async () => {
      let params = {};
      if (op === "transcribe") {
        params = { input: $("st-in").value, model: $("st-model").value, lang: $("st-lang").value, backend: $("st-backend").value, hotwords: $("st-hot").value, vad: true };
      } else if (op === "separate") {
        params = { input: $("st-in").value, out_dir: $("st-outdir").value, stem: $("st-stem").value, sr: Number($("st-sr").value), backend: $("st-backend").value };
      } else if (op === "classify") {
        params = { input: $("st-in").value, spans: $("st-spans").value, backend: $("st-backend").value };
      } else if (op === "tts") {
        params = { text: $("st-text").value, voice: $("st-voice").value, tone: $("st-tone").value, mode: $("st-mode").value, speed: Number($("st-speed").value || 1.0) };
      } else {
        params = { input: $("st-in").value };
      }
      try {
        const { job } = await api("/api/studio/run", "POST", { op, params });
        watchJob(job.id, {
          keepOpen: false,
          onDone: (j) => {
            if (j.status === "done") {
              state.studioResult = j.result;
              renderStudio();
            }
          },
        });
      } catch (e) { toast(e.message, "error"); }
    };
  }

  // --- Tab 4: Runtime & Packs ---
  function renderRuntime() {
    const rt = state.runtime || {};
    setHeader(
      "Môi trường & Gói dùng chung",
      "Trạng thái gói Python Zero-CUDA, thành phần cục bộ shared/ và công cụ build nzm.exe.",
      `
        <button class="btn btn-primary btn-sm" id="tb-setup-nzm">⚙ Cài môi trường Zero-CUDA</button>
        <button class="btn btn-sm" id="tb-build-nzm">🛠 Build nzm.exe</button>
        <button class="btn btn-sm" id="tb-shims">⌨ Tạo CLI shims</button>
      `
    );
    $("tb-setup-nzm").onclick = async () => watchJob((await api("/api/runtime/setup", "POST", { mode: "nzm" })).job.id, { keepOpen: true });
    $("tb-build-nzm").onclick = async () => watchJob((await api("/api/runtime/build-nzm", "POST")).job.id, { keepOpen: true });
    $("tb-shims").onclick = async () => {
      const r = await api("/api/runtime/shims", "POST");
      toast(`Đã tạo ${r.created.length} lệnh CLI trong bin/.`);
      await refreshCurrentTab(false);
    };

    const packRows = (rt.packs || []).map((p) => {
      const chips = Object.entries(p.modules || {})
        .map(([m, ok]) => `<span class="chip ${ok ? "ok" : "missing"}">${ok ? "✓" : "·"} ${esc(m)}</span>`)
        .join("");
      return `
        <div class="row-item">
          <div class="row-main">
            <div class="row-title">
              <strong>${esc(p.name)}</strong>
              <span class="badge ${p.installed ? "badge-ok" : (p.legacy_optional ? "badge-muted" : "badge-warn")}">
                ${p.installed ? "Đã đủ" : (p.legacy_optional ? "Tùy chọn cũ" : "Chưa đủ")}
              </span>
              <span class="badge badge-muted">~${esc(p.size_hint_mb)} MB</span>
            </div>
            <div class="row-desc">${esc(p.description)}</div>
            ${chips ? `<div class="chips" style="margin-top:6px">${chips}</div>` : ""}
          </div>
        </div>
      `;
    }).join("");

    $("content").innerHTML = `
      <div class="stats-grid">
        <div class="stat-card"><div class="stat-label">Lõi nzm.exe</div><div class="stat-value">${rt.nzm_exe ? esc(rt.nzm_size_mb + " MB") : "Thiếu"}</div><div class="stat-sub">${esc(rt.nzm_exe)}</div></div>
        <div class="stat-card"><div class="stat-label">DirectML (ort_dml)</div><div class="stat-value">${rt.ort_dml ? "OK" : "Thiếu"}</div><div class="stat-sub">shared/ort_dml (~71 MB)</div></div>
        <div class="stat-card"><div class="stat-label">tts_deps (0% torch)</div><div class="stat-value">${rt.tts_deps ? "OK" : "Thiếu"}</div><div class="stat-sub">shared/tts_deps (~76,7 MB)</div></div>
        <div class="stat-card"><div class="stat-label">Lệnh CLI bin/</div><div class="stat-value">${(rt.shims || []).length}</div><div class="stat-sub">${esc((rt.shims || []).join(", "))}</div></div>
      </div>
      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Python dùng chung đang chọn</h2>
            <p class="panel-sub"><code>${esc(rt.python || "Chưa có")}</code> • .venv riêng: ${rt.venv_exists ? "Đã tạo" : "Chưa tạo (đang dùng shared/py312)"}</p>
          </div>
          <div class="row-actions">
            <button class="btn btn-warn btn-sm" id="btn-setup-legacy">Tùy chọn: legacy-cuda</button>
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2 class="panel-title">Danh mục gói (runtime_packs.json)</h2></div>
        <div class="list-stack">${packRows}</div>
      </div>
    `;
    $("btn-setup-legacy").onclick = async () => {
      if (!confirm("Chế độ legacy-cuda tải PyTorch CUDA (~4.8 GB). Bạn chắc chắn muốn cài?")) return;
      watchJob((await api("/api/runtime/setup", "POST", { mode: "legacy-cuda" })).job.id, { keepOpen: true });
    };
  }

  // --- Tab 5: Docs (safe minimal Markdown renderer) ---
  function renderMd(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    let html = "";
    let inCode = false;
    for (const raw of lines) {
      if (raw.startsWith("```")) {
        html += inCode ? "</pre>" : "<pre>";
        inCode = !inCode;
        continue;
      }
      if (inCode) { html += esc(raw) + "\n"; continue; }
      const inline = (s) => esc(s)
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      if (raw.startsWith("### ")) html += `<h3>${inline(raw.slice(4))}</h3>`;
      else if (raw.startsWith("## ")) html += `<h2>${inline(raw.slice(3))}</h2>`;
      else if (raw.startsWith("# ")) html += `<h1>${inline(raw.slice(2))}</h1>`;
      else if (raw.startsWith("> ")) html += `<blockquote>${inline(raw.slice(2))}</blockquote>`;
      else if (raw.startsWith("- ")) html += `<div style="padding-left:14px">• ${inline(raw.slice(2))}</div>`;
      else if (raw.startsWith("---")) html += `<hr style="border:0;border-top:1px solid var(--border);margin:14px 0" />`;
      else if (raw.trim() === "") html += `<div style="height:6px"></div>`;
      else html += `<p style="margin:3px 0">${inline(raw)}</p>`;
    }
    if (inCode) html += "</pre>";
    return html;
  }

  function renderDocs() {
    setHeader("Tài liệu nZ Media", "Xem trực tiếp các tài liệu kiến trúc, hướng dẫn và lộ trình ngay trong ứng dụng.");
    const tabs = [
      ["roadmap_prod", "Lộ trình Sản xuất (0.2–1.0)"],
      ["prod_design", "Thiết kế Sản xuất"],
      ["roadmap_ai", "Lộ trình AI (M0–M6)"],
      ["ai_design", "Thiết kế AI Engine"],
      ["readme", "README"],
      ["guide", "GUIDE"],
      ["animation_design", "Hoạt hình 2D"],
      ["contract", "CONTRACT"],
      ["ops_guide", "Vận hành & Khôi phục (1.0)"],
    ];
    const doc = state.docCache[state.docSlug];
    $("content").innerHTML = `
      <div class="toolbar">
        <div class="filter-pills">
          ${tabs.map(([k, lbl]) => `<button class="pill ${state.docSlug === k ? "active" : ""}" data-doc="${k}">${esc(lbl)}</button>`).join("")}
        </div>
        <div class="row-actions">
          <button class="btn btn-sm" data-of="examples">📂 examples/</button>
          <button class="btn btn-sm" data-of="tools">📂 tools/</button>
          <button class="btn btn-sm" data-of="root">📂 nZ_Media/</button>
        </div>
      </div>
      <div class="doc-viewer">${doc ? renderMd(doc.content) : "Đang tải tài liệu..."}</div>
    `;
    document.querySelectorAll("[data-doc]").forEach((b) => {
      b.onclick = async () => { await loadDoc(b.dataset.doc); renderDocs(); };
    });
    document.querySelectorAll("[data-of]").forEach((b) => {
      b.onclick = () => api("/api/system/open-folder", "POST", { key: b.dataset.of });
    });
  }

  // --- Tab 6: System ---
  function renderSystem() {
    const doc = state.doctor || { summary: { ok: 0, warn: 0, error: 0 }, checks: [] };
    const st = state.storage || { total_mb: 0, cache_mb: 0, segments: [] };
    const rs = state.resources || null;
    const rsMetrics = rs ? rs.metrics || {} : {};
    const rsHealth = rs ? rs.health || { level: "ok" } : { level: "ok" };
    const rsSlots = rs ? rs.slots || {} : {};
    const rsLevelCls = rsHealth.level === "ok" ? "badge-ok" : (rsHealth.level === "warn" ? "badge-warn" : "badge-danger");
    const vramLabel = rsMetrics.vram_used_mb != null && rsMetrics.vram_total_mb
      ? `${Math.round(rsMetrics.vram_used_mb)} / ${Math.round(rsMetrics.vram_total_mb)} MB (${rsMetrics.vram_used_pct}%)`
      : (rsMetrics.vram_total_mb ? `${Math.round(rsMetrics.vram_total_mb)} MB` : "CPU");
    const resPanelHtml = rs ? `
      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Tài nguyên hệ thống (Resource Manager) <span class="badge ${rsLevelCls}">${esc((rsHealth.level || "ok").toUpperCase())}</span></h2>
            <p class="panel-sub">Slot GPU nặng: ${esc(rsSlots.gpu_heavy?.active ?? 0)}/${esc(rsSlots.gpu_heavy?.limit ?? 1)} · GPU nhẹ: ${esc(rsSlots.gpu_light?.active ?? 0)}/${esc(rsSlots.gpu_light?.limit ?? 2)} · CPU worker: ${esc(rsSlots.cpu_worker?.active ?? 0)}/${esc(rsSlots.cpu_worker?.limit ?? 1)}</p>
          </div>
          <div class="row-actions">
            <button class="btn btn-sm" id="btn-evict-idle">🧹 Giải phóng model rảnh</button>
          </div>
        </div>
        <div class="chips">
          <span class="chip">RAM: ${esc(rsMetrics.ram_used_pct ?? 0)}% (${esc(rsMetrics.ram_used_mb ?? 0)} / ${esc(rsMetrics.ram_total_mb ?? 0)} MB)</span>
          <span class="chip">VRAM: ${esc(vramLabel)}</span>
          <span class="chip">CPU: ${esc(rsMetrics.cpu_pct != null ? rsMetrics.cpu_pct + "%" : "—")} (${esc(rsMetrics.cpu_cores ?? 1)} luồng)</span>
          <span class="chip">Đĩa trống: ${esc(rsMetrics.disk_free_gb ?? 0)} GB</span>
        </div>
      </div>
    ` : "";
    setHeader(
      "Hệ thống & Chẩn đoán",
      "Kiểm tra sức khỏe toàn bộ nZ Media, dung lượng đĩa và công cụ bảo trì.",
      `
        <button class="btn btn-sm" id="tb-doc-refresh">↻ Chạy Doctor lại</button>
        <button class="btn btn-danger btn-sm" id="tb-shutdown">⏻ Tắt server</button>
      `
    );
    $("tb-doc-refresh").onclick = async () => { await refreshCurrentTab(true); toast("Đã kiểm tra sức khỏe xong."); };
    $("tb-shutdown").onclick = async () => {
      if (!confirm("Tắt server nền nZ Media?")) return;
      await api("/api/system/shutdown", "POST");
      toast("Đã gửi lệnh tắt server.");
    };

    const barSegs = (st.segments || []).map((s) => {
      const pct = st.total_bytes > 0 ? (s.bytes / st.total_bytes) * 100 : 0;
      return `<div class="storage-seg" style="width:${pct.toFixed(2)}%;background:${s.color}" title="${esc(s.label)}: ${s.mb} MB"></div>`;
    }).join("");

    const checkRows = (doc.checks || []).map((c) => {
      const cls = c.status === "ok" ? "badge-ok" : (c.status === "warn" ? "badge-warn" : "badge-danger");
      const icon = c.status === "ok" ? "✓" : (c.status === "warn" ? "⚠" : "✗");
      return `
        <div class="row-item">
          <div class="row-main">
            <div class="row-title"><span class="badge ${cls}">${icon} ${esc(c.status.toUpperCase())}</span> <strong>${esc(c.label)}</strong></div>
            <div class="row-desc">${esc(c.detail)}</div>
          </div>
        </div>
      `;
    }).join("");

    $("content").innerHTML = `
      ${resPanelHtml}
      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">Dung lượng đĩa (${esc(st.total_mb)} MB)</h2>
            <p class="panel-sub">Bộ nhớ đệm tạm có thể dọn: <strong>${esc(st.cache_mb)} MB</strong> (không xóa models/ hay data người dùng).</p>
          </div>
          <div class="row-actions">
            <button class="btn btn-sm" id="btn-cleanup">🧹 Dọn bộ nhớ đệm</button>
            <button class="btn btn-sm" id="btn-shortcut">🖥 Lối tắt Desktop</button>
            <button class="btn btn-sm" id="btn-logs">📂 logs/</button>
          </div>
        </div>
        <div class="storage-bar">${barSegs}</div>
        <div class="chips">
          ${(st.segments || []).map((s) => `<span class="chip"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${s.color};margin-right:5px"></span>${esc(s.label)}: ${esc(s.mb)} MB</span>`).join("")}
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div>
            <h2 class="panel-title">nZ Media Doctor</h2>
            <p class="panel-sub">OK: ${doc.summary.ok} • Cảnh báo: ${doc.summary.warn} • Lỗi: ${doc.summary.error}</p>
          </div>
        </div>
        <div class="list-stack">${checkRows}</div>
      </div>
    `;

    if ($("btn-evict-idle")) {
      $("btn-evict-idle").onclick = async () => {
        try {
          const r = await api("/api/resources/evict", "POST", { force: false });
          toast(`Đã kiểm tra & giải phóng ${r.evicted || 0} model rảnh.`);
          await refreshCurrentTab(true);
        } catch (e) { toast(e.message, "error"); }
      };
    }
    $("btn-cleanup").onclick = async () => watchJob((await api("/api/system/cleanup", "POST")).job.id);
    $("btn-shortcut").onclick = async () => {
      try {
        await api("/api/system/shortcut", "POST");
        toast("Đã tạo lối tắt nZ Media ngoài Desktop.");
      } catch (e) { toast(e.message, "error"); }
    };
    $("btn-logs").onclick = () => api("/api/system/open-folder", "POST", { key: "logs" });
  }

  // --- Boot ---
  (async () => {
    try {
      await loadOverview(false);
      renderTab();
      refreshJobSelector();
    } catch (e) {
      $("content").innerHTML = `<div class="loading-box">Không tải được dữ liệu: ${esc(e.message)}</div>`;
    }
  })();
})();
