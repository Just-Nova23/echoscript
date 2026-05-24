const state = {
  models: {},
  selectedFile: null,
  text: "",
  corrections: [],
  rendering: false,
  loadingTimers: [],
};

const form = document.querySelector("#transcribeForm");
const fileInput = document.querySelector("#audioFile");
const dropzone = document.querySelector("#dropzone");
const fileName = document.querySelector("#fileName");
const fileMeta = document.querySelector("#fileMeta");
const modelSelect = document.querySelector("#modelSelect");
const modelDescription = document.querySelector("#modelDescription");
const splitPanel = document.querySelector("#splitPanel");
const splitText = document.querySelector("#splitText");
const allowSplit = document.querySelector("#allowSplit");
const transcribeButton = document.querySelector("#transcribeButton");
const statusNode = document.querySelector("#status");
const editor = document.querySelector("#editor");
const copyButton = document.querySelector("#copyButton");
const downloadButton = document.querySelector("#downloadButton");
const exportFormat = document.querySelector("#exportFormat");
const reasoningSelect = document.querySelector("#reasoningSelect");
const reviewButton = document.querySelector("#reviewButton");
const correctionList = document.querySelector("#correctionList");
const loadingOverlay = document.querySelector("#loadingOverlay");
const loadingTitle = document.querySelector("#loadingTitle");
const loadingDetail = document.querySelector("#loadingDetail");
const loaderSteps = document.querySelector("#loaderSteps");

init();

async function init() {
  await loadModels();
  bindEvents();
  syncFileUI();
}

async function loadModels() {
  const response = await fetch("/api/models");
  const data = await response.json();
  state.models = data.models;

  Object.entries(state.models).forEach(([id, model]) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = `${model.label} ${model.badge ? `- ${model.badge}` : ""}`;
    option.selected = Boolean(model.default);
    modelSelect.append(option);
  });

  syncModelDescription();
}

function bindEvents() {
  ["dragenter", "dragover"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.classList.add("is-dragging");
    });
  });

  ["dragleave", "drop"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.classList.remove("is-dragging");
    });
  });

  dropzone.addEventListener("drop", (event) => {
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    fileInput.files = event.dataTransfer.files;
    state.selectedFile = file;
    syncFileUI();
  });

  fileInput.addEventListener("change", () => {
    state.selectedFile = fileInput.files?.[0] || null;
    syncFileUI();
  });

  modelSelect.addEventListener("change", () => {
    syncModelDescription();
    syncFileUI();
  });

  allowSplit.addEventListener("change", syncFileUI);
  form.addEventListener("submit", handleTranscribe);
  reviewButton.addEventListener("click", handleReview);
  copyButton.addEventListener("click", copyTranscript);
  downloadButton.addEventListener("click", downloadTranscript);

  editor.addEventListener("input", () => {
    if (state.rendering) return;
    state.text = editor.innerText;
    if (state.corrections.length) {
      state.corrections = [];
      renderCorrectionList();
    }
    syncResultActions();
  });
}

function syncModelDescription() {
  const model = state.models[modelSelect.value];
  modelDescription.textContent = model?.description || "";
}

function syncFileUI() {
  const file = state.selectedFile;
  const model = state.models[modelSelect.value];

  if (!file) {
    fileName.textContent = "Choose audio";
    fileMeta.textContent = "mp3, mp4, mpeg, mpga, m4a, wav, webm";
    splitPanel.hidden = true;
    transcribeButton.disabled = false;
    return;
  }

  fileName.textContent = file.name;
  fileMeta.textContent = `${formatBytes(file.size)} - ${file.type || "audio"}`;

  const needsSplit = model && file.size > model.max_bytes;
  splitPanel.hidden = !needsSplit;

  if (needsSplit) {
    const chunks = Math.max(2, Math.ceil(file.size / (model.max_bytes * 0.82)));
    splitText.textContent = `Initial estimate: ${chunks} chunks. Cuts are placed near silence when possible.`;
    transcribeButton.disabled = !allowSplit.checked;
    transcribeButton.querySelector("span").textContent = allowSplit.checked ? "Split and transcribe" : "Approve chunking";
  } else {
    allowSplit.checked = false;
    transcribeButton.disabled = false;
    transcribeButton.querySelector("span").textContent = "Transcribe";
  }
}

async function handleTranscribe(event) {
  event.preventDefault();

  const file = state.selectedFile;
  if (!file) {
    setStatus("Upload an audio file.", true);
    return;
  }

  const needsSplit = state.models[modelSelect.value] && file.size > state.models[modelSelect.value].max_bytes;
  setBusy(true, "Preparing audio...");
  startTranscriptionLoader(needsSplit);
  clearReview();

  const body = new FormData();
  body.append("audio", file);
  body.append("model", modelSelect.value);
  body.append("prompt", document.querySelector("#promptInput").value.trim());
  body.append("allow_split", allowSplit.checked ? "true" : "false");

  try {
    const response = await fetch("/api/transcribe", {
      method: "POST",
      body,
    });

    const data = await response.json();

    if (response.status === 409 && data.code === "SPLIT_REQUIRED") {
      splitPanel.hidden = false;
      splitText.textContent = `Initial estimate: ${data.estimated_chunks} chunks. Approve chunking before continuing.`;
      setStatus("Chunking approval is required for this file.", true);
      return;
    }

    if (!response.ok) {
      throw new Error(data.detail ? `${data.error}: ${data.detail}` : data.error || "Transcription failed.");
    }

    state.text = data.text || "";
    renderEditor();
    const chunkText = data.chunks?.length > 1 ? `${data.chunks.length} chunks` : "1 request";
    setStatus("Transcription complete.", false);
    setLoadingStage("merge", "Transcription complete", `Text merged from ${chunkText}.`);
    syncResultActions();
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    stopLoadingFlow();
    setBusy(false);
  }
}

async function handleReview() {
  const text = getEditorText().trim();
  if (!text) return;

  setBusy(true, "Reviewing...");
  startReviewLoader();

  try {
    const response = await fetch("/api/review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, reasoning_effort: reasoningSelect.value }),
    });
    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.error || "Review failed.");
    }

    state.text = text;
    state.corrections = data.corrections || [];
    renderEditor();
    renderCorrectionList();
    setStatus(state.corrections.length ? "Review complete." : "No corrections suggested.", false);
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    stopLoadingFlow();
    setBusy(false);
  }
}

function renderEditor() {
  state.rendering = true;

  if (!state.corrections.length) {
    editor.textContent = state.text;
    state.rendering = false;
    return;
  }

  const parts = [];
  let cursor = 0;
  const corrections = [...state.corrections].sort((a, b) => a.start - b.start);

  corrections.forEach((correction) => {
    if (correction.start < cursor || correction.end > state.text.length) return;
    parts.push(escapeHtml(state.text.slice(cursor, correction.start)));
    parts.push(
      `<mark class="correction ${correction.severity}" data-id="${correction.id}">${escapeHtml(
        state.text.slice(correction.start, correction.end),
      )}</mark>`,
    );
    cursor = correction.end;
  });

  parts.push(escapeHtml(state.text.slice(cursor)));
  editor.innerHTML = parts.join("").replace(/\n/g, "<br>");
  state.rendering = false;
}

function renderCorrectionList() {
  correctionList.innerHTML = "";
  correctionList.hidden = !state.corrections.length;

  state.corrections.forEach((correction) => {
    const item = document.createElement("article");
    item.className = "suggestion";
    item.innerHTML = `
      <span class="suggestion-bar ${correction.severity}"></span>
      <span class="suggestion-text">
        <strong>${escapeHtml(correction.original)}</strong>
        <span> -> </span>
        <strong>${escapeHtml(correction.correction)}</strong>
        <small class="suggestion-kind">${escapeHtml(correction.kind || correction.severity)}</small>
      </span>
      <span class="suggestion-actions">
        <button type="button" data-action="accept" data-id="${correction.id}" title="Accept">OK</button>
        <button type="button" data-action="reject" data-id="${correction.id}" title="Reject">No</button>
      </span>
    `;
    correctionList.append(item);
  });

  correctionList.querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      const id = button.dataset.id;
      if (button.dataset.action === "accept") {
        acceptCorrection(id);
      } else {
        rejectCorrection(id);
      }
    });
  });
}

function acceptCorrection(id) {
  const correction = state.corrections.find((item) => item.id === id);
  if (!correction) return;

  const before = state.text.slice(0, correction.start);
  const after = state.text.slice(correction.end);
  const delta = correction.correction.length - (correction.end - correction.start);
  state.text = before + correction.correction + after;

  state.corrections = state.corrections
    .filter((item) => item.id !== id)
    .map((item) => {
      if (item.start >= correction.end) {
        return { ...item, start: item.start + delta, end: item.end + delta };
      }
      return item;
    });

  renderEditor();
  renderCorrectionList();
  syncResultActions();
}

function rejectCorrection(id) {
  state.corrections = state.corrections.filter((item) => item.id !== id);
  renderEditor();
  renderCorrectionList();
}

function clearReview() {
  state.corrections = [];
  renderCorrectionList();
}

function getEditorText() {
  return editor.innerText.replace(/\n{3,}/g, "\n\n");
}

async function copyTranscript() {
  await navigator.clipboard.writeText(getEditorText());
  setStatus("Copied.", false);
}

async function downloadTranscript() {
  const text = getEditorText().trim();
  if (!text) return;

  setBusy(true, "Generating file...");

  try {
    const response = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, format: exportFormat.value }),
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || "Download failed.");
    }

    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = disposition.match(/filename="?([^"]+)"?/i);
    const filename = match?.[1] || `transcription.${exportFormat.value}`;

    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
    setStatus(`${exportFormat.value.toUpperCase()} file ready.`, false);
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    setBusy(false);
  }
}

function syncResultActions() {
  const hasText = getEditorText().trim().length > 0;
  copyButton.disabled = !hasText;
  downloadButton.disabled = !hasText;
  exportFormat.disabled = !hasText;
  reviewButton.disabled = !hasText;
  reasoningSelect.disabled = !hasText;
}

function startTranscriptionLoader(needsSplit) {
  clearLoadingTimers();
  setLoadingStage("prepare", "Preparing audio", "Checking format, size, and selected model.");
  loadingOverlay.hidden = false;

  state.loadingTimers.push(
    window.setTimeout(() => {
      if (needsSplit) {
        setLoadingStage("split", "Smart chunking", "Looking for pauses and silence to avoid cutting mid-sentence.");
      } else {
        setLoadingStage("transcribe", "Transcription", `Sending audio to ${modelSelect.value}.`);
      }
    }, 900),
  );

  state.loadingTimers.push(
    window.setTimeout(() => {
      setLoadingStage("transcribe", "Transcription", `${modelSelect.value} is converting audio to text.`);
    }, needsSplit ? 2600 : 1800),
  );

  state.loadingTimers.push(
    window.setTimeout(() => {
      setLoadingStage("merge", "Finalizing text", "Merging chunks and preparing the editable transcript.");
    }, needsSplit ? 6200 : 5200),
  );
}

function startReviewLoader() {
  clearLoadingTimers();
  loadingOverlay.hidden = false;
  setLoadingStage("prepare", "Review with GPT-5.5", `Reasoning: ${reasoningSelect.value}. Checking likely transcription errors.`);

  state.loadingTimers.push(
    window.setTimeout(() => {
      setLoadingStage("transcribe", "Targeted corrections", "Checking suspicious words, names, numbers, and punctuation.");
    }, 1400),
  );

  state.loadingTimers.push(
    window.setTimeout(() => {
      setLoadingStage("merge", "Preparing suggestions", "Creating only accept-or-reject correction suggestions.");
    }, 4200),
  );
}

function setLoadingStage(step, title, detail) {
  loadingTitle.textContent = title;
  loadingDetail.textContent = detail;
  loaderSteps.querySelectorAll("li").forEach((item) => {
    item.classList.toggle("is-active", item.dataset.step === step);
  });
}

function stopLoadingFlow() {
  clearLoadingTimers();
  window.setTimeout(() => {
    loadingOverlay.hidden = true;
  }, 220);
}

function clearLoadingTimers() {
  state.loadingTimers.forEach((timer) => window.clearTimeout(timer));
  state.loadingTimers = [];
}

function setBusy(isBusy, message = "") {
  transcribeButton.disabled = isBusy || (splitPanel.hidden === false && !allowSplit.checked);
  downloadButton.disabled = isBusy || !getEditorText().trim();
  exportFormat.disabled = isBusy || !getEditorText().trim();
  reviewButton.disabled = isBusy || !getEditorText().trim();
  reasoningSelect.disabled = isBusy || !getEditorText().trim();
  if (message) setStatus(message, false);
}

function setStatus(message, isError) {
  statusNode.textContent = message;
  statusNode.classList.toggle("is-error", Boolean(isError));
}

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
