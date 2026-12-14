(() => {
  const STORAGE_TOKEN_KEY = "mcq_snap_access_token";
  const STORAGE_ZOOM_KEY = "mcq_snap_zoom";
  const STORAGE_DIM_KEY = "mcq_snap_dim";
  const STORAGE_QUALITY_KEY = "mcq_snap_quality";
  const STORAGE_CORNERS_PREFIX = "mcq_snap_corners_";

  const ZOOM_STEPS = [1, 1.5, 2, 2.5, 3];
  const MAX_FULL_DIMENSION = 1920;
  const MAX_WARP_SOURCE_DIMENSION = 2400;
  const FULL_JPEG_QUALITY = 0.88;
  const WARP_JPEG_QUALITY = 0.92;
  const REQUEST_TIMEOUT_MS = 40000;

  // Default upward-angled laptop trapezoid (TL, TR, BR, BL in normalized 0..1 viewport coords)
  const DEFAULT_CORNERS = [
    [0.18, 0.14],
    [0.82, 0.14],
    [0.92, 0.84],
    [0.08, 0.84],
  ];

  // DOM Elements
  const lockView = document.getElementById("lockView");
  const cameraView = document.getElementById("cameraView");
  const authForm = document.getElementById("authForm");
  const tokenInput = document.getElementById("tokenInput");
  const unlockBtn = document.getElementById("unlockBtn");
  const authError = document.getElementById("authError");

  const video = document.getElementById("cameraVideo");
  const freezeCanvas = document.getElementById("freezeCanvas");
  const shutterFlash = document.getElementById("shutterFlash");
  const statusDot = document.getElementById("statusDot");
  const statusText = document.getElementById("statusText");
  const frameGuides = document.getElementById("frameGuides");
  const savedFrameSvg = document.getElementById("savedFrameSvg");
  const savedFramePoly = document.getElementById("savedFramePoly");

  const frameBtn = document.getElementById("frameBtn");
  const peekBtn = document.getElementById("peekBtn");
  const qualityBtn = document.getElementById("qualityBtn");
  const zoomBtn = document.getElementById("zoomBtn");
  const lensBtn = document.getElementById("lensBtn");
  const dimBtn = document.getElementById("dimBtn");
  const nativeCamBtn = document.getElementById("nativeCamBtn");
  const lockBtn = document.getElementById("lockBtn");

  // Calibration elements
  const warpOverlay = document.getElementById("warpOverlay");
  const warpPoly = document.getElementById("warpPoly");
  const warpHandles = [0, 1, 2, 3].map((i) =>
    document.getElementById("handle" + i)
  );
  const warpCancelBtn = document.getElementById("warpCancelBtn");
  const warpClearBtn = document.getElementById("warpClearBtn");
  const warpResetBtn = document.getElementById("warpResetBtn");
  const warpSaveBtn = document.getElementById("warpSaveBtn");

  // Peek modal elements
  const peekModal = document.getElementById("peekModal");
  const peekTitle = document.getElementById("peekTitle");
  const peekImg = document.getElementById("peekImg");
  const peekError = document.getElementById("peekError");
  const peekAdjustBtn = document.getElementById("peekAdjustBtn");
  const peekCloseBtn = document.getElementById("peekCloseBtn");

  const cameraFallback = document.getElementById("cameraFallback");
  const cameraFallbackMsg = document.getElementById("cameraFallbackMsg");
  const retryCamBtn = document.getElementById("retryCamBtn");
  const fallbackPhotoBtn = document.getElementById("fallbackPhotoBtn");
  const nativeFileInput = document.getElementById("nativeFileInput");

  const loadingOverlay = document.getElementById("loadingOverlay");
  const loadingLabel = document.getElementById("loadingLabel");
  const answerOverlay = document.getElementById("answerOverlay");
  const answerCard = document.getElementById("answerCard");
  const answerValue = document.getElementById("answerValue");
  const answerMetaBtn = document.getElementById("answerMetaBtn");
  const answerMeta = document.getElementById("answerMeta");
  const clearAnswerBtn = document.getElementById("clearAnswerBtn");
  const reasonDrawer = document.getElementById("reasonDrawer");
  const reasonVotes = document.getElementById("reasonVotes");
  const reasonSummary = document.getElementById("reasonSummary");
  const reasonBody = document.getElementById("reasonBody");
  const reasonPeekBtn = document.getElementById("reasonPeekBtn");
  const reasonFrameBtn = document.getElementById("reasonFrameBtn");
  const bottomHint = document.getElementById("bottomHint");

  // State
  let accessToken = "";
  let mediaStream = null;
  let videoTrack = null;
  let rearDevices = [];
  let rearDeviceIdx = 0;
  let zoomFactor = Number(localStorage.getItem(STORAGE_ZOOM_KEY) || "1");
  if (!ZOOM_STEPS.includes(zoomFactor)) zoomFactor = 1;
  let usingHardwareZoom = false;
  let dimmed = localStorage.getItem(STORAGE_DIM_KEY) === "1";
  let qualityMode =
    localStorage.getItem(STORAGE_QUALITY_KEY) === "strong" ? "strong" : "fast";
  let isCapturing = false;
  let isCalibrating = false;
  let hasCapturedOnce = false;
  let wakeLock = null;
  let peekObjectUrl = null;
  let draftCorners = cloneCorners(DEFAULT_CORNERS);

  // Reusable offscreen canvas for capture encoding
  const captureCanvas = document.createElement("canvas");
  const captureCtx = captureCanvas.getContext("2d", { alpha: false });

  function cloneCorners(pts) {
    return pts.map(([x, y]) => [x, y]);
  }

  function currentOrientationKey() {
    return window.innerWidth >= window.innerHeight ? "landscape" : "portrait";
  }

  function loadSavedCorners() {
    const raw = localStorage.getItem(
      STORAGE_CORNERS_PREFIX + currentOrientationKey()
    );
    if (!raw) return null;
    try {
      const parsed = JSON.parse(raw);
      if (
        Array.isArray(parsed) &&
        parsed.length === 4 &&
        parsed.every(
          (p) =>
            Array.isArray(p) &&
            p.length === 2 &&
            Number.isFinite(p[0]) &&
            Number.isFinite(p[1])
        )
      ) {
        return parsed;
      }
    } catch {
      // ignore corrupted entry
    }
    return null;
  }

  function saveCorners(pts) {
    const key = STORAGE_CORNERS_PREFIX + currentOrientationKey();
    if (!pts) {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, JSON.stringify(pts));
    }
    renderSavedFrameGuide();
  }

  function pointsToSvgString(pts) {
    return pts
      .map(([x, y]) => `${(x * 100).toFixed(2)},${(y * 100).toFixed(2)}`)
      .join(" ");
  }

  function renderSavedFrameGuide() {
    const saved = loadSavedCorners();
    if (saved && !isCalibrating) {
      savedFramePoly.setAttribute("points", pointsToSvgString(saved));
      savedFrameSvg.classList.remove("hidden");
      frameGuides.classList.add("hidden");
      frameBtn.classList.add("active");
      frameBtn.textContent = "Frame ✓";
    } else {
      savedFrameSvg.classList.add("hidden");
      frameGuides.classList.toggle("hidden", isCalibrating);
      frameBtn.classList.toggle("active", Boolean(saved));
      frameBtn.textContent = saved ? "Frame ✓" : "Frame";
    }
  }

  function setStatus(state, text) {
    statusDot.className = "status-dot " + state;
    statusText.textContent = text;
  }

  function applyDimState() {
    cameraView.classList.toggle("dimmed", dimmed);
    dimBtn.classList.toggle("active", dimmed);
    localStorage.setItem(STORAGE_DIM_KEY, dimmed ? "1" : "0");
  }

  function applyQualityState() {
    const isStrong = qualityMode === "strong";
    qualityBtn.textContent = isStrong ? "Flash" : "Lite";
    qualityBtn.classList.toggle("strong", isStrong);
    localStorage.setItem(STORAGE_QUALITY_KEY, qualityMode);
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator) || document.visibilityState !== "visible") {
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => {
        wakeLock = null;
      });
    } catch {
      // Ignored on browsers/devices that disallow wake lock
    }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
  }

  // ---------------- AUTH ----------------

  async function verifyToken(candidate) {
    const res = await fetch("/api/auth/verify", {
      method: "GET",
      headers: { "X-Access-Token": candidate },
      cache: "no-store",
    });
    if (!res.ok) return null;
    return res.json();
  }

  function lockApp(message = "") {
    closeCalibration();
    closePeekModal();
    stopCamera();
    releaseWakeLock();
    accessToken = "";
    localStorage.removeItem(STORAGE_TOKEN_KEY);
    hideAnswer();
    cameraView.classList.add("hidden");
    lockView.classList.remove("hidden");
    tokenInput.value = "";
    authError.textContent = message;
  }

  async function unlockApp(candidate, fromBoot = false) {
    unlockBtn.disabled = true;
    authError.textContent = "";
    try {
      const info = await verifyToken(candidate);
      if (!info) {
        if (fromBoot) {
          localStorage.removeItem(STORAGE_TOKEN_KEY);
        } else {
          authError.textContent = "Invalid passcode. Please try again.";
        }
        return false;
      }

      accessToken = candidate;
      localStorage.setItem(STORAGE_TOKEN_KEY, candidate);
      lockView.classList.add("hidden");
      cameraView.classList.remove("hidden");
      applyDimState();
      applyQualityState();
      updateZoomButton();
      renderSavedFrameGuide();
      await startCamera();
      requestWakeLock();
      return true;
    } catch {
      authError.textContent = "Cannot reach server. Check your connection.";
      return false;
    } finally {
      unlockBtn.disabled = false;
    }
  }

  // ---------------- CAMERA & ZOOM ----------------

  function stopCamera() {
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
      videoTrack = null;
    }
    video.srcObject = null;
  }

  function updateZoomButton() {
    zoomBtn.textContent = zoomFactor + "x";
    zoomBtn.classList.toggle("active", zoomFactor > 1);
  }

  async function applyZoom() {
    updateZoomButton();
    localStorage.setItem(STORAGE_ZOOM_KEY, String(zoomFactor));
    usingHardwareZoom = false;

    if (videoTrack && typeof videoTrack.getCapabilities === "function") {
      try {
        const caps = videoTrack.getCapabilities();
        if (caps && caps.zoom) {
          const clamped = Math.min(
            caps.zoom.max,
            Math.max(caps.zoom.min, zoomFactor)
          );
          if (
            Math.abs(clamped - zoomFactor) < 0.05 ||
            zoomFactor <= caps.zoom.max
          ) {
            await videoTrack.applyConstraints({
              advanced: [{ zoom: clamped }],
            });
            usingHardwareZoom = true;
            video.style.transform = "";
            return;
          }
        }
      } catch {
        // Fall through to clean digital crop zoom
      }
    }

    video.style.transform = zoomFactor > 1 ? `scale(${zoomFactor})` : "";
  }

  async function enableContinuousFocus() {
    if (!videoTrack || typeof videoTrack.getCapabilities !== "function") return;
    try {
      const caps = videoTrack.getCapabilities();
      if (caps && Array.isArray(caps.focusMode) && caps.focusMode.includes("continuous")) {
        await videoTrack.applyConstraints({
          advanced: [{ focusMode: "continuous" }],
        });
      }
    } catch {
      // Optional on iOS
    }
  }

  async function discoverRearLenses() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) {
      return;
    }
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const videos = devices.filter((d) => d.kind === "videoinput");
      const backs = videos.filter((d) =>
        /back|rear|environment|wide|telephoto/i.test(d.label || "")
      );
      rearDevices = backs.length > 0 ? backs : videos;
      if (rearDevices.length > 1) {
        lensBtn.classList.remove("hidden");
      } else {
        lensBtn.classList.add("hidden");
      }
    } catch {
      lensBtn.classList.add("hidden");
    }
  }

  async function startCamera(deviceId = null) {
    stopCamera();
    cameraFallback.classList.add("hidden");
    setStatus("busy", "Starting camera…");

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showCameraFallback(
        "Live camera requires HTTPS in Safari/Chrome. Tap 'Take Photo' to capture directly."
      );
      return;
    }

    // Request highest resolution sensor stream (up to 4K) so angled top text stays sharp
    const baseVideoConstraints = deviceId
      ? {
          deviceId: { exact: deviceId },
          width: { ideal: 3840 },
          height: { ideal: 2160 },
        }
      : {
          facingMode: { ideal: "environment" },
          width: { ideal: 3840 },
          height: { ideal: 2160 },
        };

    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({
        video: baseVideoConstraints,
        audio: false,
      });
      video.srcObject = mediaStream;
      videoTrack = mediaStream.getVideoTracks()[0] || null;

      await video.play();
      await discoverRearLenses();
      if (videoTrack && rearDevices.length > 1) {
        const currentId = videoTrack.getSettings().deviceId;
        const foundIdx = rearDevices.findIndex((d) => d.deviceId === currentId);
        if (foundIdx >= 0) rearDeviceIdx = foundIdx;
      }

      await enableContinuousFocus();
      await applyZoom();

      const resTag =
        video.videoWidth && video.videoHeight
          ? `Ready (${video.videoWidth}×${video.videoHeight})`
          : "Ready";
      setStatus("ready", resTag);
    } catch (err) {
      const msg =
        err && err.name === "NotAllowedError"
          ? "Camera permission was denied. Allow camera access in Safari settings or tap 'Take Photo'."
          : "Could not open live rear camera. Tap 'Take Photo' to use the native iPhone camera.";
      showCameraFallback(msg);
    }
  }

  function showCameraFallback(msg) {
    cameraFallbackMsg.textContent = msg;
    cameraFallback.classList.remove("hidden");
    setStatus("error", "Camera off");
  }

  // ---------------- 4-CORNER SCREEN CALIBRATION ----------------

  function renderDraftCorners() {
    warpPoly.setAttribute("points", pointsToSvgString(draftCorners));
    draftCorners.forEach(([x, y], i) => {
      const el = warpHandles[i];
      el.style.left = `${(x * 100).toFixed(3)}%`;
      el.style.top = `${(y * 100).toFixed(3)}%`;
    });
  }

  function openCalibration() {
    if (isCapturing) return;
    closePeekModal();
    hideAnswer();
    isCalibrating = true;
    cameraView.classList.add("calibrating");
    const existing = loadSavedCorners();
    draftCorners = existing
      ? cloneCorners(existing)
      : cloneCorners(DEFAULT_CORNERS);
    renderDraftCorners();
    renderSavedFrameGuide();
    warpOverlay.classList.remove("hidden");
  }

  function closeCalibration() {
    isCalibrating = false;
    cameraView.classList.remove("calibrating");
    warpOverlay.classList.add("hidden");
    renderSavedFrameGuide();
  }

  function bindWarpHandleDrag(handleEl, index) {
    let activePointerId = null;

    handleEl.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      activePointerId = e.pointerId;
      if (handleEl.setPointerCapture) {
        handleEl.setPointerCapture(e.pointerId);
      }
    });

    handleEl.addEventListener("pointermove", (e) => {
      if (activePointerId !== e.pointerId) return;
      e.preventDefault();
      const rect = warpOverlay.getBoundingClientRect();
      const nx = Math.min(0.99, Math.max(0.01, (e.clientX - rect.left) / rect.width));
      const ny = Math.min(0.99, Math.max(0.01, (e.clientY - rect.top) / rect.height));
      draftCorners[index] = [Number(nx.toFixed(4)), Number(ny.toFixed(4))];
      renderDraftCorners();
    });

    const endDrag = (e) => {
      if (activePointerId !== e.pointerId) return;
      activePointerId = null;
      if (handleEl.releasePointerCapture) {
        try {
          handleEl.releasePointerCapture(e.pointerId);
        } catch {
          // ignore
        }
      }
    };

    handleEl.addEventListener("pointerup", endDrag);
    handleEl.addEventListener("pointercancel", endDrag);
  }

  warpHandles.forEach((el, idx) => bindWarpHandleDrag(el, idx));

  // ---------------- PEEK MODAL ----------------

  function closePeekModal() {
    peekModal.classList.add("hidden");
    if (peekObjectUrl) {
      URL.revokeObjectURL(peekObjectUrl);
      peekObjectUrl = null;
      peekImg.removeAttribute("src");
    }
  }

  async function openPeekModal() {
    if (!accessToken) return;
    peekError.classList.add("hidden");
    peekImg.classList.remove("hidden");
    peekTitle.textContent = "Loading last sent image…";
    peekModal.classList.remove("hidden");

    try {
      const res = await fetch("/api/last-image", {
        method: "GET",
        headers: { "X-Access-Token": accessToken },
        cache: "no-store",
      });
      if (!res.ok) {
        throw new Error(
          res.status === 404
            ? "Take a capture first to inspect the image sent to Gemini."
            : `Could not load image (${res.status}).`
        );
      }
      const w = res.headers.get("X-Image-Width") || "?";
      const h = res.headers.get("X-Image-Height") || "?";
      const dewarped = res.headers.get("X-Image-Dewarped") === "1";
      const blob = await res.blob();
      const kb = Math.round(blob.size / 1024);

      if (peekObjectUrl) URL.revokeObjectURL(peekObjectUrl);
      peekObjectUrl = URL.createObjectURL(blob);
      peekImg.src = peekObjectUrl;
      peekTitle.textContent = `${dewarped ? "Dewarped" : "Full"} · ${w}×${h} · ${kb} KB`;
    } catch (err) {
      peekImg.classList.add("hidden");
      peekError.textContent = (err && err.message) || "Failed to load image.";
      peekError.classList.remove("hidden");
      peekTitle.textContent = "Last Sent Image";
    }
  }

  // ---------------- CAPTURE & IMAGE ENCODING ----------------

  function flashShutter() {
    shutterFlash.classList.add("active");
    window.setTimeout(() => shutterFlash.classList.remove("active"), 110);
  }

  function computeVisibleVideoCrop() {
    const vw = video.videoWidth;
    const vh = video.videoHeight;
    const rect = video.getBoundingClientRect();
    const cw = Math.max(1, rect.width);
    const ch = Math.max(1, rect.height);

    const videoAspect = vw / vh;
    const viewAspect = cw / ch;

    let sx = 0;
    let sy = 0;
    let sw = vw;
    let sh = vh;

    if (videoAspect > viewAspect) {
      sw = vh * viewAspect;
      sx = (vw - sw) / 2;
    } else if (videoAspect < viewAspect) {
      sh = vw / viewAspect;
      sy = (vh - sh) / 2;
    }

    if (!usingHardwareZoom && zoomFactor > 1) {
      const zoomedW = sw / zoomFactor;
      const zoomedH = sh / zoomFactor;
      sx += (sw - zoomedW) / 2;
      sy += (sh - zoomedH) / 2;
      sw = zoomedW;
      sh = zoomedH;
    }

    return { sx, sy, sw, sh, vw, vh };
  }

  async function captureFrameFromVideo() {
    if (!video.videoWidth || !video.videoHeight) {
      throw new Error("Camera feed is not ready yet.");
    }

    const { sx, sy, sw, sh, vw, vh } = computeVisibleVideoCrop();

    // Freeze exact framed view on screen while solving
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = video.getBoundingClientRect();
    freezeCanvas.width = Math.max(1, Math.round(rect.width * dpr));
    freezeCanvas.height = Math.max(1, Math.round(rect.height * dpr));
    const fCtx = freezeCanvas.getContext("2d", { alpha: false });
    fCtx.drawImage(
      video,
      sx,
      sy,
      sw,
      sh,
      0,
      0,
      freezeCanvas.width,
      freezeCanvas.height
    );
    freezeCanvas.classList.remove("hidden");

    const savedCorners = loadSavedCorners();
    let cropX = sx;
    let cropY = sy;
    let cropW = sw;
    let cropH = sh;
    let relativeCorners = null;
    let maxDim = MAX_FULL_DIMENSION;
    let jpegQuality = FULL_JPEG_QUALITY;

    if (savedCorners) {
      // Map viewport corners into native sensor pixels and crop the tight bounding box
      // so zero pixels are wasted on desk/keyboard before server perspective dewarp
      const nativePts = savedCorners.map(([vx, vy]) => [
        sx + vx * sw,
        sy + vy * sh,
      ]);
      const xs = nativePts.map((p) => p[0]);
      const ys = nativePts.map((p) => p[1]);
      const minX = Math.min(...xs);
      const maxX = Math.max(...xs);
      const minY = Math.min(...ys);
      const maxY = Math.max(...ys);

      const padX = Math.max(4, (maxX - minX) * 0.015);
      const padY = Math.max(4, (maxY - minY) * 0.015);

      cropX = Math.max(0, Math.floor(minX - padX));
      cropY = Math.max(0, Math.floor(minY - padY));
      const right = Math.min(vw, Math.ceil(maxX + padX));
      const bottom = Math.min(vh, Math.ceil(maxY + padY));
      cropW = Math.max(16, right - cropX);
      cropH = Math.max(16, bottom - cropY);

      relativeCorners = nativePts.map(([px, py]) => [
        Number(((px - cropX) / cropW).toFixed(5)),
        Number(((py - cropY) / cropH).toFixed(5)),
      ]);
      maxDim = MAX_WARP_SOURCE_DIMENSION;
      jpegQuality = WARP_JPEG_QUALITY;
    }

    const scale = Math.min(1, maxDim / Math.max(cropW, cropH));
    const outW = Math.max(1, Math.round(cropW * scale));
    const outH = Math.max(1, Math.round(cropH * scale));

    captureCanvas.width = outW;
    captureCanvas.height = outH;
    captureCtx.drawImage(video, cropX, cropY, cropW, cropH, 0, 0, outW, outH);

    const blob = await new Promise((resolve, reject) => {
      captureCanvas.toBlob(
        (b) => (b ? resolve(b) : reject(new Error("Failed to encode capture."))),
        "image/jpeg",
        jpegQuality
      );
    });
    return { blob, corners: relativeCorners };
  }

  async function compressNativeFile(file) {
    try {
      const bitmap = await createImageBitmap(file);
      try {
        const scale = Math.min(
          1,
          MAX_FULL_DIMENSION / Math.max(bitmap.width, bitmap.height)
        );
        const outW = Math.max(1, Math.round(bitmap.width * scale));
        const outH = Math.max(1, Math.round(bitmap.height * scale));
        captureCanvas.width = outW;
        captureCanvas.height = outH;
        captureCtx.drawImage(bitmap, 0, 0, outW, outH);
      } finally {
        bitmap.close();
      }

      const blob = await new Promise((resolve) => {
        captureCanvas.toBlob((b) => resolve(b), "image/jpeg", FULL_JPEG_QUALITY);
      });
      return blob || file;
    } catch {
      return file;
    }
  }

  // ---------------- DISPLAY ANSWER ----------------

  function hideAnswer() {
    answerOverlay.classList.add("hidden");
    reasonDrawer.classList.add("hidden");
    freezeCanvas.classList.add("hidden");
  }

  function showAnswer(text, meta, state = "ok", details = null) {
    answerCard.classList.remove("state-warn", "state-error");
    if (state === "warn") answerCard.classList.add("state-warn");
    if (state === "error") answerCard.classList.add("state-error");

    answerValue.classList.remove("len-short", "len-medium", "len-long");
    const len = text.length;
    if (state !== "error") {
      if (len >= 2 && len <= 3) {
        answerValue.classList.add("len-short");
      } else if (len >= 4 && len <= 6) {
        answerValue.classList.add("len-medium");
      } else if (len > 6) {
        answerValue.classList.add("len-long");
      }
    }

    answerValue.textContent = text;
    answerMeta.textContent = meta;

    reasonDrawer.classList.add("hidden");
    const hasDetails =
      details && (details.votesText || details.summary || details.reasoning);
    if (hasDetails) {
      reasonVotes.textContent = details.votesText || "";
      reasonSummary.textContent = details.summary ? `Read: ${details.summary}` : "";
      reasonBody.textContent = details.reasoning || "";
      reasonVotes.classList.toggle("hidden", !details.votesText);
      reasonSummary.classList.toggle("hidden", !details.summary);
      reasonBody.classList.toggle("hidden", !details.reasoning);
      answerMetaBtn.dataset.hasDetails = "1";
    } else {
      reasonVotes.textContent = "";
      reasonSummary.textContent = "";
      reasonBody.textContent = "";
      answerMetaBtn.dataset.hasDetails = "0";
    }

    answerOverlay.classList.remove("hidden");
    bottomHint.classList.add("hidden");
  }

  // ---------------- SOLVE REQUEST ----------------

  async function sendImageToServer(
    imageBlob,
    filename = "capture.jpg",
    corners = null
  ) {
    const formData = new FormData();
    formData.append("file", imageBlob, filename);
    formData.append("quality", qualityMode);
    if (corners) {
      formData.append("corners", JSON.stringify(corners));
    }

    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

    const started = performance.now();
    try {
      const res = await fetch("/api/capture", {
        method: "POST",
        headers: { "X-Access-Token": accessToken },
        body: formData,
        signal: controller.signal,
        cache: "no-store",
      });

      if (res.status === 401) {
        lockApp("Session expired or passcode changed.");
        return;
      }

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Server error (${res.status})`);
      }

      hasCapturedOnce = true;
      peekBtn.classList.remove("hidden");

      const elapsedSec = ((performance.now() - started) / 1000).toFixed(1);
      const answer = String(data.answer || "?").trim() || "?";
      const cons = data.consensus || {};
      const winVotes = Number(cons.winner_votes || 0);
      const totalVotes = Number(cons.total_votes || 0);
      const voteList = Array.isArray(cons.votes) ? cons.votes : [];
      const reasonCode = String(cons.reason_code || "");

      // Keep vote count tiny and scannable (e.g. "3/3", "2/3", "4/6", "tie", "0/6")
      let voteTag = "";
      if (totalVotes > 0) {
        if (reasonCode === "round2_tie") {
          voteTag = `tie/${totalVotes}`;
        } else if (winVotes > 0) {
          voteTag = `${winVotes}/${totalVotes}`;
        } else {
          voteTag = `0/${totalVotes}`;
        }
      }

      let votesText = "";
      if (voteList.length > 3) {
        votesText = `R1: ${voteList.slice(0, 3).join(", ")}  ·  R2: ${voteList.slice(3).join(", ")}`;
      } else if (voteList.length > 0) {
        votesText = `Votes: ${voteList.join(", ")}`;
      }

      const details = {
        votesText,
        summary: data.question_summary || "",
        reasoning: data.reasoning || "",
      };
      const checkHint =
        votesText || details.summary || details.reasoning ? "Check ▾" : "";

      const meta = [voteTag, `${elapsedSec}s`, checkHint]
        .filter(Boolean)
        .join(" · ");

      if (answer === "?" || data.converged === false) {
        showAnswer("?", meta, "warn", details);
        setStatus("ready", `${voteTag || "?"} · ${elapsedSec}s`);
      } else {
        showAnswer(answer, meta, "ok", details);
        setStatus("ready", `${voteTag || "OK"} · ${elapsedSec}s`);
      }
    } catch (err) {
      const msg =
        err && err.name === "AbortError"
          ? "Request timed out"
          : (err && err.message) || "Capture failed";
      showAnswer(msg, "Tap anywhere to retry", "error");
      setStatus("error", "Error");
    } finally {
      window.clearTimeout(timer);
      freezeCanvas.classList.add("hidden");
      loadingOverlay.classList.add("hidden");
    }
  }

  async function triggerLiveCapture() {
    if (isCapturing || isCalibrating || !accessToken) return;
    if (!mediaStream || !video.videoWidth) {
      nativeFileInput.click();
      return;
    }

    isCapturing = true;
    flashShutter();
    answerOverlay.classList.add("hidden");
    reasonDrawer.classList.add("hidden");
    loadingLabel.textContent = loadSavedCorners()
      ? "Dewarping & voting…"
      : "Checking consensus…";
    loadingOverlay.classList.remove("hidden");
    setStatus("busy", "Solving…");

    try {
      const { blob, corners } = await captureFrameFromVideo();
      await sendImageToServer(blob, "capture.jpg", corners);
    } catch (err) {
      loadingOverlay.classList.add("hidden");
      freezeCanvas.classList.add("hidden");
      showAnswer(
        (err && err.message) || "Capture error",
        "Tap anywhere to retry",
        "error"
      );
      setStatus("error", "Error");
    } finally {
      isCapturing = false;
    }
  }

  async function handleNativeFileSelected(file) {
    if (!file || isCapturing || !accessToken) return;

    isCapturing = true;
    answerOverlay.classList.add("hidden");
    reasonDrawer.classList.add("hidden");
    loadingLabel.textContent = "Solving…";
    loadingOverlay.classList.remove("hidden");
    setStatus("busy", "Solving…");

    try {
      const compressed = await compressNativeFile(file);
      const name = compressed === file ? file.name || "photo.jpg" : "photo.jpg";
      await sendImageToServer(compressed, name, null);
    } finally {
      isCapturing = false;
      nativeFileInput.value = "";
    }
  }

  // ---------------- EVENT BINDINGS ----------------

  authForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const candidate = tokenInput.value.trim();
    if (!candidate) return;
    await unlockApp(candidate, false);
  });

  // Tap anywhere on camera view to capture (ignoring HUD / overlays)
  cameraView.addEventListener("click", (e) => {
    if (isCalibrating) return;
    if (e.target.closest("[data-no-capture='true']")) {
      return;
    }
    triggerLiveCapture();
  });

  frameBtn.addEventListener("click", () => {
    if (isCalibrating) {
      closeCalibration();
    } else {
      openCalibration();
    }
  });

  warpCancelBtn.addEventListener("click", () => {
    closeCalibration();
  });

  warpClearBtn.addEventListener("click", () => {
    saveCorners(null);
    closeCalibration();
  });

  warpResetBtn.addEventListener("click", () => {
    draftCorners = cloneCorners(DEFAULT_CORNERS);
    renderDraftCorners();
  });

  warpSaveBtn.addEventListener("click", () => {
    saveCorners(draftCorners);
    closeCalibration();
  });

  peekBtn.addEventListener("click", () => {
    openPeekModal();
  });

  peekCloseBtn.addEventListener("click", () => {
    closePeekModal();
  });

  peekAdjustBtn.addEventListener("click", () => {
    closePeekModal();
    openCalibration();
  });

  qualityBtn.addEventListener("click", () => {
    qualityMode = qualityMode === "strong" ? "fast" : "strong";
    applyQualityState();
  });

  zoomBtn.addEventListener("click", async () => {
    const idx = ZOOM_STEPS.indexOf(zoomFactor);
    zoomFactor = ZOOM_STEPS[(idx + 1) % ZOOM_STEPS.length];
    await applyZoom();
  });

  lensBtn.addEventListener("click", async () => {
    if (rearDevices.length <= 1) return;
    rearDeviceIdx = (rearDeviceIdx + 1) % rearDevices.length;
    await startCamera(rearDevices[rearDeviceIdx].deviceId);
  });

  dimBtn.addEventListener("click", () => {
    dimmed = !dimmed;
    applyDimState();
  });

  nativeCamBtn.addEventListener("click", () => {
    nativeFileInput.click();
  });

  fallbackPhotoBtn.addEventListener("click", () => {
    nativeFileInput.click();
  });

  retryCamBtn.addEventListener("click", () => {
    startCamera();
  });

  nativeFileInput.addEventListener("change", () => {
    const file = nativeFileInput.files && nativeFileInput.files[0];
    if (file) handleNativeFileSelected(file);
  });

  clearAnswerBtn.addEventListener("click", () => {
    hideAnswer();
  });

  answerMetaBtn.addEventListener("click", () => {
    if (answerMetaBtn.dataset.hasDetails === "1") {
      reasonDrawer.classList.toggle("hidden");
    } else if (hasCapturedOnce) {
      openPeekModal();
    }
  });

  reasonPeekBtn.addEventListener("click", () => {
    openPeekModal();
  });

  reasonFrameBtn.addEventListener("click", () => {
    openCalibration();
  });

  lockBtn.addEventListener("click", () => {
    lockApp();
  });

  window.addEventListener("resize", () => {
    if (!cameraView.classList.contains("hidden")) {
      renderSavedFrameGuide();
    }
  });

  // Optional Bluetooth shutter / keyboard trigger (Space or Enter)
  window.addEventListener("keydown", (e) => {
    if (
      cameraView.classList.contains("hidden") ||
      isCalibrating ||
      !peekModal.classList.contains("hidden")
    ) {
      return;
    }
    if (e.code === "Space" || e.code === "Enter") {
      e.preventDefault();
      triggerLiveCapture();
    }
  });

  // Re-acquire wake lock & restart camera cleanly if iOS paused the track in background
  document.addEventListener("visibilitychange", async () => {
    if (!accessToken || cameraView.classList.contains("hidden")) return;
    if (document.visibilityState === "visible") {
      requestWakeLock();
      const ended =
        !mediaStream ||
        mediaStream.getVideoTracks().every((t) => t.readyState === "ended");
      if (ended) {
        await startCamera();
      }
    }
  });

  // ---------------- BOOT ----------------

  async function boot() {
    const params = new URLSearchParams(window.location.search);
    const urlToken = (params.get("token") || "").trim();

    if (urlToken) {
      const cleanUrl = window.location.pathname + window.location.hash;
      window.history.replaceState({}, document.title, cleanUrl);
      const ok = await unlockApp(urlToken, false);
      if (ok) return;
    }

    const savedToken = (localStorage.getItem(STORAGE_TOKEN_KEY) || "").trim();
    if (savedToken) {
      await unlockApp(savedToken, true);
    }
  }

  boot();
})();
