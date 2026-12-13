(() => {
  const STORAGE_TOKEN_KEY = "mcq_snap_access_token";
  const STORAGE_ZOOM_KEY = "mcq_snap_zoom";
  const STORAGE_DIM_KEY = "mcq_snap_dim";

  const ZOOM_STEPS = [1, 1.5, 2, 2.5, 3];
  const MAX_UPLOAD_DIMENSION = 1600;
  const JPEG_QUALITY = 0.85;
  const REQUEST_TIMEOUT_MS = 35000;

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

  const zoomBtn = document.getElementById("zoomBtn");
  const lensBtn = document.getElementById("lensBtn");
  const dimBtn = document.getElementById("dimBtn");
  const nativeCamBtn = document.getElementById("nativeCamBtn");
  const lockBtn = document.getElementById("lockBtn");

  const cameraFallback = document.getElementById("cameraFallback");
  const cameraFallbackMsg = document.getElementById("cameraFallbackMsg");
  const retryCamBtn = document.getElementById("retryCamBtn");
  const fallbackPhotoBtn = document.getElementById("fallbackPhotoBtn");
  const nativeFileInput = document.getElementById("nativeFileInput");

  const loadingOverlay = document.getElementById("loadingOverlay");
  const answerOverlay = document.getElementById("answerOverlay");
  const answerCard = document.getElementById("answerCard");
  const answerValue = document.getElementById("answerValue");
  const answerMeta = document.getElementById("answerMeta");
  const clearAnswerBtn = document.getElementById("clearAnswerBtn");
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
  let isCapturing = false;
  let wakeLock = null;

  // Reusable offscreen canvas for capture encoding
  const captureCanvas = document.createElement("canvas");
  const captureCtx = captureCanvas.getContext("2d", { alpha: false });

  function setStatus(state, text) {
    statusDot.className = "status-dot " + state;
    statusText.textContent = text;
  }

  function applyDimState() {
    cameraView.classList.toggle("dimmed", dimmed);
    dimBtn.classList.toggle("active", dimmed);
    localStorage.setItem(STORAGE_DIM_KEY, dimmed ? "1" : "0");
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
    if (!res.ok) {
      return null;
    }
    return res.json();
  }

  function lockApp(message = "") {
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
      updateZoomButton();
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
          if (Math.abs(clamped - zoomFactor) < 0.05 || zoomFactor <= caps.zoom.max) {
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

    // Fallback digital zoom: visually scale preview and mirror the exact crop on canvas
    video.style.transform = zoomFactor > 1 ? `scale(${zoomFactor})` : "";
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

    const baseVideoConstraints = deviceId
      ? {
          deviceId: { exact: deviceId },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        }
      : {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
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

      await applyZoom();
      setStatus("ready", "Ready");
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

    // Match CSS object-fit: cover so what the user frames on screen is exactly what is sent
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

    // Apply digital zoom crop if hardware zoom is not active
    if (!usingHardwareZoom && zoomFactor > 1) {
      const zoomedW = sw / zoomFactor;
      const zoomedH = sh / zoomFactor;
      sx += (sw - zoomedW) / 2;
      sy += (sh - zoomedH) / 2;
      sw = zoomedW;
      sh = zoomedH;
    }

    return { sx, sy, sw, sh };
  }

  async function captureFrameFromVideo() {
    if (!video.videoWidth || !video.videoHeight) {
      throw new Error("Camera feed is not ready yet.");
    }

    const { sx, sy, sw, sh } = computeVisibleVideoCrop();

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

    // Encode upload image capped at MAX_UPLOAD_DIMENSION for crisp text + fast upload
    const scale = Math.min(1, MAX_UPLOAD_DIMENSION / Math.max(sw, sh));
    const outW = Math.max(1, Math.round(sw * scale));
    const outH = Math.max(1, Math.round(sh * scale));

    captureCanvas.width = outW;
    captureCanvas.height = outH;
    captureCtx.drawImage(video, sx, sy, sw, sh, 0, 0, outW, outH);

    const blob = await new Promise((resolve, reject) => {
      captureCanvas.toBlob(
        (b) => (b ? resolve(b) : reject(new Error("Failed to encode capture."))),
        "image/jpeg",
        JPEG_QUALITY
      );
    });
    return blob;
  }

  async function compressNativeFile(file) {
    try {
      const bitmap = await createImageBitmap(file);
      try {
        const scale = Math.min(
          1,
          MAX_UPLOAD_DIMENSION / Math.max(bitmap.width, bitmap.height)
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
        captureCanvas.toBlob((b) => resolve(b), "image/jpeg", JPEG_QUALITY);
      });
      return blob || file;
    } catch {
      // Let server-side Pillow / pillow-heif handle formats iOS canvas couldn't decode
      return file;
    }
  }

  // ---------------- DISPLAY ANSWER ----------------

  function hideAnswer() {
    answerOverlay.classList.add("hidden");
    freezeCanvas.classList.add("hidden");
  }

  function showAnswer(text, meta, state = "ok") {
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
    answerOverlay.classList.remove("hidden");
    bottomHint.classList.add("hidden");
  }

  // ---------------- SOLVE REQUEST ----------------

  async function sendImageToServer(imageBlob, filename = "capture.jpg") {
    const formData = new FormData();
    formData.append("file", imageBlob, filename);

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

      const elapsedSec = ((performance.now() - started) / 1000).toFixed(1);
      const answer = String(data.answer || "?").trim() || "?";
      const slot = data.key_slot ? `key #${data.key_slot}` : "";
      const meta = [
        `${elapsedSec}s`,
        slot,
        "tap anywhere for next",
      ]
        .filter(Boolean)
        .join(" · ");

      if (answer === "?") {
        showAnswer("?", `Unclear shot · ${meta}`, "warn");
        setStatus("ready", `Unclear (${elapsedSec}s)`);
      } else {
        showAnswer(answer, meta, "ok");
        setStatus("ready", `${elapsedSec}s · ${slot || "OK"}`);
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
    if (isCapturing || !accessToken) return;
    if (!mediaStream || !video.videoWidth) {
      nativeFileInput.click();
      return;
    }

    isCapturing = true;
    flashShutter();
    answerOverlay.classList.add("hidden");
    loadingOverlay.classList.remove("hidden");
    setStatus("busy", "Solving…");

    try {
      const blob = await captureFrameFromVideo();
      await sendImageToServer(blob, "capture.jpg");
    } catch (err) {
      loadingOverlay.classList.add("hidden");
      freezeCanvas.classList.add("hidden");
      showAnswer(err.message || "Capture error", "Tap anywhere to retry", "error");
      setStatus("error", "Error");
    } finally {
      isCapturing = false;
    }
  }

  async function handleNativeFileSelected(file) {
    if (!file || isCapturing || !accessToken) return;

    isCapturing = true;
    answerOverlay.classList.add("hidden");
    loadingOverlay.classList.remove("hidden");
    setStatus("busy", "Solving…");

    try {
      const compressed = await compressNativeFile(file);
      const name = compressed === file ? file.name || "photo.jpg" : "photo.jpg";
      await sendImageToServer(compressed, name);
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

  // Tap anywhere on camera view to capture (ignoring HUD controls)
  cameraView.addEventListener("click", (e) => {
    if (e.target.closest("[data-no-capture='true']")) {
      return;
    }
    triggerLiveCapture();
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

  lockBtn.addEventListener("click", () => {
    lockApp();
  });

  // Optional Bluetooth shutter / keyboard trigger (Space or Enter)
  window.addEventListener("keydown", (e) => {
    if (cameraView.classList.contains("hidden")) return;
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
      // Strip ?token=... from address bar immediately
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
