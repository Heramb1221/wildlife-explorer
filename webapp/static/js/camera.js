const video = document.getElementById("cameraFeed");
const canvas = document.getElementById("captureCanvas");
const startCameraBtn = document.getElementById("startCameraBtn");
const captureBtn = document.getElementById("captureBtn");
const uploadInput = document.getElementById("uploadInput");
const cameraHint = document.getElementById("cameraHint");
const captureStatus = document.getElementById("captureStatus");
const leaderboardList = document.getElementById("leaderboardList");
const statImages = document.getElementById("statImages");
const statAnimals = document.getElementById("statAnimals");
const sightingsTrack = document.getElementById("sightingsTrack");
const sightingsEmpty = document.getElementById("sightingsEmpty");

const MAX_UPLOAD_BYTES = 8 * 1024 * 1024; // 8MB, generous for a phone/camera photo
const seenImageKeys = new Set();

async function startCamera() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" },
      audio: false,
    });
    video.srcObject = stream;
    cameraHint.classList.add("hidden");
    captureBtn.disabled = false;
    startCameraBtn.textContent = "Camera Live";
    startCameraBtn.disabled = true;
  } catch (err) {
    cameraHint.textContent =
      "Could not access the camera. Check browser permissions (camera access requires https).";
    console.error(err);
  }
}

function captureFrame() {
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.85);
}

function captureSpecimen() {
  const imageData = captureFrame();
  uploadAndAnalyze(imageData, captureBtn);
}

function handleFileUpload(event) {
  const file = event.target.files[0];
  event.target.value = ""; // allow re-selecting the same file later
  if (!file) return;

  if (!file.type.startsWith("image/")) {
    captureStatus.textContent = "That file isn't an image.";
    return;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    captureStatus.textContent = "Image is too large (max 8MB).";
    return;
  }

  const reader = new FileReader();
  reader.onload = () => uploadAndAnalyze(reader.result, null);
  reader.onerror = () => {
    captureStatus.textContent = "Could not read that file.";
  };
  reader.readAsDataURL(file);
}

async function uploadAndAnalyze(imageDataUrl, buttonToReEnable) {
  if (buttonToReEnable) buttonToReEnable.disabled = true;
  captureStatus.textContent = "Uploading capture...";

  try {
    const res = await fetch("/api/capture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image: imageDataUrl }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "upload failed");

    captureStatus.textContent = "Analyzing with Rekognition...";
    pollForResult(data.image_key, buttonToReEnable);
  } catch (err) {
    captureStatus.textContent = "Upload failed. Try again.";
    console.error(err);
    if (buttonToReEnable) buttonToReEnable.disabled = false;
  }
}

function pollForResult(imageKey, buttonToReEnable) {
  let attempts = 0;
  const interval = setInterval(async () => {
    attempts += 1;
    const res = await fetch("/api/latest");
    const data = await res.json();
    const result = data.result;

    if (result && result.image_key === imageKey) {
      clearInterval(interval);
      renderResult(result);
      refreshLeaderboard();
      refreshStats();
      if (buttonToReEnable) buttonToReEnable.disabled = false;
    } else if (attempts > 20) { // ~20s timeout
      clearInterval(interval);
      captureStatus.textContent = "Still processing... check the field log shortly.";
      if (buttonToReEnable) buttonToReEnable.disabled = false;
    }
  }, 1000);
}

function renderResult(result) {
  if (seenImageKeys.has(result.image_key)) return;
  seenImageKeys.add(result.image_key);

  if (sightingsEmpty) sightingsEmpty.remove();

  if (!result.has_animals) {
    captureStatus.textContent = "No animals detected in that frame.";
    return;
  }

  captureStatus.textContent =
    `Confirmed ${result.total_animals_in_image} animal(s) in frame.`;

  const speciesList = result.detections
    .map((d) => `${d.species} (${d.confidence.toFixed(1)}%)`)
    .join(", ");

  const card = document.createElement("div");
  card.className = "specimen-card specimen-card--new";
  card.innerHTML = `
    <span class="specimen-card__stamp">Confirmed</span>
    <p class="specimen-card__species">${result.detections[0].species}${result.detections.length > 1 ? " +" + (result.detections.length - 1) : ""}</p>
    <p class="specimen-card__meta">
      Animals in frame: ${result.total_animals_in_image}<br>
      ${speciesList}<br>
      ${new Date(result.timestamp * 1000).toLocaleTimeString()}
    </p>
  `;
  sightingsTrack.prepend(card);
}

async function refreshLeaderboard() {
  const res = await fetch("/api/leaderboard");
  const data = await res.json();
  const items = data.leaderboard || [];

  if (items.length === 0) {
    leaderboardList.innerHTML = `<li class="leaderboard__empty">No sightings logged yet.</li>`;
    return;
  }

  leaderboardList.innerHTML = items
    .map(
      (item, i) => `
      <li class="leaderboard__item">
        <span class="leaderboard__rank">${String(i + 1).padStart(2, "0")}</span>
        <span class="leaderboard__species">${item.species}</span>
        <span class="leaderboard__count">&times;${item.total_count}</span>
      </li>`
    )
    .join("");
}

async function refreshStats() {
  const res = await fetch("/api/stats");
  const data = await res.json();
  statImages.textContent = data.total_images ?? 0;
  statAnimals.textContent = data.total_animals ?? 0;
}

async function loadRecent() {
  const res = await fetch("/api/recent");
  const data = await res.json();
  // recent items are individual per-species detections; group lightly isn't
  // necessary here since renderResult already builds cards from live captures.
}

startCameraBtn.addEventListener("click", startCamera);
captureBtn.addEventListener("click", captureSpecimen);
uploadInput.addEventListener("change", handleFileUpload);

// initial + periodic background refresh so the leaderboard stays live even
// if someone else's capture comes in.
refreshLeaderboard();
refreshStats();
setInterval(refreshLeaderboard, 8000);
setInterval(refreshStats, 8000);
