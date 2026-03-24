const editor = document.getElementById("editor");
const compileBtn = document.getElementById("compileBtn");
const autoCompileToggle = document.getElementById("autoCompileToggle");
const previewFrame = document.getElementById("previewFrame");
const previewContainer = document.getElementById("previewContainer");
const previewHint = document.getElementById("previewHint");
const clickJumpToggle = document.getElementById("clickJumpToggle");
const clickToolbar = document.getElementById("clickToolbar");
const zoomOutBtn = document.getElementById("zoomOutBtn");
const zoomInBtn = document.getElementById("zoomInBtn");
const zoomResetBtn = document.getElementById("zoomResetBtn");
const zoomText = document.getElementById("zoomText");
const tabsBar = document.getElementById("tabsBar");
const statusText = document.getElementById("statusText");
const engineText = document.getElementById("engineText");
const durationText = document.getElementById("durationText");
const logOutput = document.getElementById("logOutput");
const treeRoot = document.getElementById("treeRoot");
const currentFileText = document.getElementById("currentFileText");
const entryFileInput = document.getElementById("entryFileInput");
const importProjectBtn = document.getElementById("importProjectBtn");
const folderInput = document.getElementById("folderInput");
const newFileBtn = document.getElementById("newFileBtn");
const newFolderBtn = document.getElementById("newFolderBtn");
const deleteBtn = document.getElementById("deleteBtn");

const STORAGE_KEY_CURRENT = "latex_project_current_file";
const STORAGE_KEY_ENTRY = "latex_project_entry_file";

const state = {
  tree: [],
  currentFile: "",
  selectedPath: "",
  expanded: new Set(["", "sections", "figures", "bibliography"]),
  saveTimer: null,
  compileTimer: null,
  activeJobId: "",
  latestSuccessJobId: "",
  openTabs: [],
  clickJumpMode: false,
  clickPdfDoc: null,
  clickScale: 1.25,
};

if (window.pdfjsLib) {
  window.pdfjsLib.GlobalWorkerOptions.workerSrc = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
}

function setStatus(text, type = "") {
  statusText.textContent = text;
  statusText.classList.remove("error", "success");
  if (type) {
    statusText.classList.add(type);
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function apiGet(url) {
  const res = await fetch(url);
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `请求失败: ${res.status}`);
  }
  return data;
}

async function apiPost(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `请求失败: ${res.status}`);
  }
  return data;
}

function findFirstTex(nodes) {
  for (const node of nodes) {
    if (node.type === "file" && node.path.toLowerCase().endsWith(".tex")) {
      return node.path;
    }
    if (node.type === "folder") {
      const hit = findFirstTex(node.children || []);
      if (hit) {
        return hit;
      }
    }
  }
  return "";
}

function isEditableTextFile(path) {
  const lower = path.toLowerCase();
  return [".tex", ".bib", ".sty", ".cls", ".txt", ".md"].some((ext) => lower.endsWith(ext));
}

function lineStartIndex(text, lineNo) {
  let line = 1;
  for (let i = 0; i < text.length; i += 1) {
    if (line === lineNo) {
      return i;
    }
    if (text[i] === "\n") {
      line += 1;
    }
  }
  return 0;
}

function jumpToLine(lineNo) {
  const idx = lineStartIndex(editor.value, lineNo);
  editor.focus();
  editor.setSelectionRange(idx, idx);
  const rowHeight = 20;
  editor.scrollTop = Math.max(0, (lineNo - 3) * rowHeight);
}

function addTab(path) {
  if (!state.openTabs.includes(path)) {
    state.openTabs.push(path);
  }
  renderTabs();
}

function closeTab(path) {
  state.openTabs = state.openTabs.filter((p) => p !== path);
  if (state.currentFile === path) {
    const next = state.openTabs[state.openTabs.length - 1] || "";
    if (next) {
      openFile(next);
    } else {
      state.currentFile = "";
      currentFileText.textContent = "-";
      editor.value = "";
      renderTabs();
    }
  } else {
    renderTabs();
  }
}

function renderTabs() {
  tabsBar.innerHTML = "";
  for (const path of state.openTabs) {
    const btn = document.createElement("button");
    btn.className = `tab-btn${state.currentFile === path ? " active" : ""}`;
    btn.textContent = path.split("/").pop() || path;
    btn.title = path;
    btn.addEventListener("click", async () => {
      try {
        await saveCurrentFile();
        await openFile(path);
      } catch (error) {
        setStatus(String(error.message || error), "error");
      }
    });

    const close = document.createElement("span");
    close.textContent = " ×";
    close.addEventListener("click", (event) => {
      event.stopPropagation();
      closeTab(path);
    });
    btn.appendChild(close);

    tabsBar.appendChild(btn);
  }
}

function renderTree() {
  treeRoot.innerHTML = "";

  function renderNodes(nodes, depth) {
    const frag = document.createDocumentFragment();

    for (const node of nodes) {
      const row = document.createElement("div");
      row.className = "tree-node";
      if (state.selectedPath === node.path) {
        row.classList.add("selected");
      }

      for (let i = 0; i < depth; i += 1) {
        const indent = document.createElement("span");
        indent.className = "tree-indent";
        row.appendChild(indent);
      }

      const marker = document.createElement("span");
      marker.textContent = node.type === "folder" ? (state.expanded.has(node.path) ? "▾" : "▸") : "•";
      row.appendChild(marker);

      const icon = document.createElement("span");
      icon.textContent = node.type === "folder" ? "[D]" : "[F]";
      row.appendChild(icon);

      const title = document.createElement("span");
      const currentEntry = (entryFileInput.value || "").trim();
      title.textContent = node.path === currentEntry ? `${node.name} (入口)` : node.name;
      row.appendChild(title);

      row.addEventListener("click", async () => {
        state.selectedPath = node.path;
        if (node.type === "folder") {
          if (state.expanded.has(node.path)) {
            state.expanded.delete(node.path);
          } else {
            state.expanded.add(node.path);
          }
          renderTree();
          return;
        }

        try {
          if (node.path.toLowerCase().endsWith(".tex")) {
            entryFileInput.value = node.path;
            localStorage.setItem(STORAGE_KEY_ENTRY, node.path);
          }
          await saveCurrentFile();
          if (!isEditableTextFile(node.path)) {
            setStatus("该文件是二进制或非文本文件，不能在编辑器中直接修改", "error");
            renderTree();
            return;
          }
          await openFile(node.path);
        } catch (error) {
          setStatus(String(error.message || error), "error");
        }
      });

      frag.appendChild(row);

      if (node.type === "folder" && state.expanded.has(node.path)) {
        const childrenWrap = document.createElement("div");
        childrenWrap.className = "tree-children";
        childrenWrap.appendChild(renderNodes(node.children || [], depth + 1));
        frag.appendChild(childrenWrap);
      }
    }

    return frag;
  }

  treeRoot.appendChild(renderNodes(state.tree, 0));
}

async function loadTree() {
  const data = await apiGet("/api/project/tree");
  state.tree = data.tree || [];

  if (!entryFileInput.value) {
    entryFileInput.value = data.entry || "main.tex";
  }

  renderTree();
}

async function openFile(path) {
  const data = await apiGet(`/api/project/file?path=${encodeURIComponent(path)}`);
  state.currentFile = path;
  state.selectedPath = path;
  editor.value = data.content || "";
  currentFileText.textContent = path;
  localStorage.setItem(STORAGE_KEY_CURRENT, path);
  addTab(path);
  renderTree();
}

async function saveCurrentFile() {
  if (!state.currentFile) {
    return;
  }
  await apiPost("/api/project/file", {
    path: state.currentFile,
    content: editor.value,
  });
}

function scheduleSaveAndCompile() {
  if (state.saveTimer) {
    clearTimeout(state.saveTimer);
  }
  state.saveTimer = setTimeout(async () => {
    try {
      await saveCurrentFile();
    } catch (error) {
      setStatus(String(error.message || error), "error");
    }
  }, 500);

  if (autoCompileToggle.checked) {
    if (state.compileTimer) {
      clearTimeout(state.compileTimer);
    }
    state.compileTimer = setTimeout(() => {
      compileProject();
    }, 1200);
  }
}

async function reverseSearch(jobId, page, x, y) {
  const mapped = await apiPost("/api/project/reverse-search", {
    job_id: jobId,
    page,
    x,
    y,
  });
  await saveCurrentFile();
  await openFile(mapped.path);
  jumpToLine(mapped.line || 1);
  setStatus(`已跳转到 ${mapped.path}:${mapped.line || 1}`, "success");
}

async function renderPdfWithNativeViewer(jobId) {
  const url = `/api/project/compiled-pdf?job_id=${encodeURIComponent(jobId)}&_ts=${Date.now()}`;
  previewFrame.src = url;
}

function setPreviewMode(clickJump) {
  state.clickJumpMode = Boolean(clickJump);
  if (state.clickJumpMode) {
    previewFrame.classList.add("preview-hidden");
    clickToolbar.classList.remove("preview-hidden");
    previewContainer.classList.remove("preview-hidden");
    previewHint.textContent = "点击定位模式：连续滚动浏览，点击页面定位源码。";
  } else {
    clickToolbar.classList.add("preview-hidden");
    previewContainer.classList.add("preview-hidden");
    previewFrame.classList.remove("preview-hidden");
    previewHint.textContent = "默认模式：原生高清预览（含工具栏）。开启“点击定位模式”后可点 PDF 跳转源码。";
  }
}

function updateClickToolbar() {
  zoomText.textContent = `${Math.round(state.clickScale * 100)}%`;
}

async function drawAllClickPages() {
  if (!state.clickPdfDoc) {
    return;
  }
  previewContainer.innerHTML = "";
  const dpr = Math.max(1, window.devicePixelRatio || 1);

  for (let pageNo = 1; pageNo <= state.clickPdfDoc.numPages; pageNo += 1) {
    const page = await state.clickPdfDoc.getPage(pageNo);
    const viewport = page.getViewport({ scale: state.clickScale });

    const wrap = document.createElement("div");
    wrap.className = "pdf-page-wrap";

    const canvas = document.createElement("canvas");
    canvas.className = "pdf-page-canvas";
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${Math.floor(viewport.width)}px`;
    canvas.style.height = `${Math.floor(viewport.height)}px`;
    wrap.appendChild(canvas);
    previewContainer.appendChild(wrap);

    const ctx = canvas.getContext("2d");
    if (!ctx) {
      continue;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    await page.render({ canvasContext: ctx, viewport }).promise;

    canvas.addEventListener("click", async (event) => {
      if (!state.latestSuccessJobId) {
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const xCss = event.clientX - rect.left;
      const yCss = event.clientY - rect.top;
      const pdfX = xCss / state.clickScale;
      const pdfY = (viewport.height - yCss) / state.clickScale;

      try {
        setStatus("正在从 PDF 反向定位源码...");
        await reverseSearch(state.latestSuccessJobId, pageNo, pdfX, pdfY);
      } catch (error) {
        setStatus(`跳转失败: ${String(error.message || error)}`, "error");
      }
    });
  }

  updateClickToolbar();
}

async function renderPdfWithClickJump(jobId) {
  previewContainer.innerHTML = "";

  if (!window.pdfjsLib) {
    previewHint.textContent = "PDF.js 未加载，无法启用点击跳转。";
    return;
  }

  const url = `/api/project/compiled-pdf?job_id=${encodeURIComponent(jobId)}&_ts=${Date.now()}`;
  const loadingTask = window.pdfjsLib.getDocument(url);
  state.clickPdfDoc = await loadingTask.promise;
  state.clickScale = 1.25;
  await drawAllClickPages();
}

async function renderPreviewFromJob(jobId) {
  if (state.clickJumpMode) {
    await renderPdfWithClickJump(jobId);
    return;
  }
  await renderPdfWithNativeViewer(jobId);
}

async function compileProject() {
  if (state.activeJobId) {
    setStatus("已有编译任务在进行中...");
    return;
  }
  try {
    await saveCurrentFile();
    setStatus("正在编译项目...");
    logOutput.textContent = "";

    const entry = (entryFileInput.value || "main.tex").trim();
    localStorage.setItem(STORAGE_KEY_ENTRY, entry);

    const started = await apiPost("/api/project/compile-start", { entry });
    state.activeJobId = started.job_id;

    while (true) {
      const status = await apiGet(`/api/project/compile-status?job_id=${encodeURIComponent(state.activeJobId)}`);
      logOutput.textContent = status.log || "(等待日志输出...)";

      if (status.status === "running") {
        setStatus("编译中...");
        await sleep(700);
        continue;
      }

      const result = status.result || {};
      engineText.textContent = `编译器：${result.engine || "-"}`;
      durationText.textContent = `耗时：${result.compile_ms ?? "-"} ms`;
      logOutput.textContent = result.log || status.log || result.error || "(无日志)";

      if (result.ok) {
        state.latestSuccessJobId = status.job_id;
        await renderPreviewFromJob(status.job_id);
        setStatus("编译成功", "success");
      } else {
        setStatus(result.error || status.error || "编译失败", "error");
      }
      break;
    }
  } catch (error) {
    setStatus(String(error.message || error), "error");
    logOutput.textContent = String(error);
  } finally {
    state.activeJobId = "";
  }
}

function inferBaseFolder() {
  if (!state.selectedPath) {
    return "";
  }
  const selected = state.selectedPath;
  const isFolder = !selected.includes(".") || selected.endsWith("/");
  if (isFolder) {
    return selected;
  }
  const idx = selected.lastIndexOf("/");
  return idx >= 0 ? selected.slice(0, idx) : "";
}

function toBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const marker = "base64,";
      const pos = result.indexOf(marker);
      if (pos < 0) {
        reject(new Error(`无法读取文件: ${file.name}`));
        return;
      }
      resolve(result.slice(pos + marker.length));
    };
    reader.onerror = () => reject(new Error(`文件读取失败: ${file.name}`));
    reader.readAsDataURL(file);
  });
}

async function importProjectFromFolder(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) {
    return;
  }

  setStatus("正在导入项目文件...");
  const payloadFiles = [];
  for (const file of files) {
    const rel = (file.webkitRelativePath || file.name || "").replaceAll("\\", "/");
    if (!rel) {
      continue;
    }
    const content_base64 = await toBase64(file);
    payloadFiles.push({ path: rel, content_base64 });
  }

  if (!payloadFiles.length) {
    setStatus("未检测到可导入文件", "error");
    return;
  }

  await apiPost("/api/project/import", { files: payloadFiles });
  await loadTree();

  const firstTex = findFirstTex(state.tree);
  state.openTabs = [];
  renderTabs();
  if (firstTex) {
    await openFile(firstTex);
    entryFileInput.value = firstTex === "main.tex" ? "main.tex" : firstTex;
    localStorage.setItem(STORAGE_KEY_ENTRY, entryFileInput.value);
  } else {
    state.currentFile = "";
    state.selectedPath = "";
    currentFileText.textContent = "-";
    editor.value = "";
  }

  await compileProject();
  setStatus("项目导入完成", "success");
}

async function createFile() {
  const base = inferBaseFolder();
  const hint = base ? `${base}/new_file.tex` : "new_file.tex";
  const rel = window.prompt("输入新文件路径（相对项目根目录）", hint);
  if (!rel) {
    return;
  }
  try {
    await apiPost("/api/project/create-file", { path: rel.trim() });
    await loadTree();
    await openFile(rel.trim());
  } catch (error) {
    setStatus(String(error.message || error), "error");
  }
}

async function createFolder() {
  const base = inferBaseFolder();
  const hint = base ? `${base}/new_folder` : "new_folder";
  const rel = window.prompt("输入新文件夹路径（相对项目根目录）", hint);
  if (!rel) {
    return;
  }
  try {
    await apiPost("/api/project/create-folder", { path: rel.trim() });
    state.expanded.add(rel.trim());
    await loadTree();
  } catch (error) {
    setStatus(String(error.message || error), "error");
  }
}

async function deleteNode() {
  if (!state.selectedPath) {
    setStatus("请先在左侧选择要删除的文件或文件夹", "error");
    return;
  }
  const ok = window.confirm(`确定删除 ${state.selectedPath} ?`);
  if (!ok) {
    return;
  }
  try {
    await apiPost("/api/project/delete", { path: state.selectedPath });

    if (state.currentFile === state.selectedPath) {
      closeTab(state.selectedPath);
    }

    state.selectedPath = "";
    await loadTree();

    if (!state.currentFile) {
      const first = findFirstTex(state.tree);
      if (first) {
        await openFile(first);
      }
    }
  } catch (error) {
    setStatus(String(error.message || error), "error");
  }
}

async function bootstrap() {
  const rememberedEntry = localStorage.getItem(STORAGE_KEY_ENTRY);
  entryFileInput.value = rememberedEntry || "main.tex";

  await loadTree();

  const rememberedFile = localStorage.getItem(STORAGE_KEY_CURRENT);
  const fallback = rememberedFile || "main.tex";

  try {
    await openFile(fallback);
  } catch {
    const first = findFirstTex(state.tree);
    if (first) {
      await openFile(first);
    }
  }

  await compileProject();
}

compileBtn.addEventListener("click", compileProject);
editor.addEventListener("input", scheduleSaveAndCompile);
entryFileInput.addEventListener("change", () => {
  localStorage.setItem(STORAGE_KEY_ENTRY, entryFileInput.value.trim() || "main.tex");
  renderTree();
});
autoCompileToggle.addEventListener("change", () => {
  if (autoCompileToggle.checked) {
    scheduleSaveAndCompile();
  }
});
clickJumpToggle.addEventListener("change", async () => {
  setPreviewMode(clickJumpToggle.checked);
  if (state.latestSuccessJobId) {
    try {
      await renderPreviewFromJob(state.latestSuccessJobId);
    } catch (error) {
      setStatus(String(error.message || error), "error");
    }
  }
});
zoomOutBtn.addEventListener("click", async () => {
  if (!state.clickPdfDoc) {
    return;
  }
  state.clickScale = Math.max(0.6, state.clickScale - 0.1);
  await drawAllClickPages();
});
zoomInBtn.addEventListener("click", async () => {
  if (!state.clickPdfDoc) {
    return;
  }
  state.clickScale = Math.min(3.0, state.clickScale + 0.1);
  await drawAllClickPages();
});
zoomResetBtn.addEventListener("click", async () => {
  if (!state.clickPdfDoc) {
    return;
  }
  state.clickScale = 1.25;
  await drawAllClickPages();
});
newFileBtn.addEventListener("click", createFile);
newFolderBtn.addEventListener("click", createFolder);
deleteBtn.addEventListener("click", deleteNode);
importProjectBtn.addEventListener("click", () => folderInput.click());
folderInput.addEventListener("change", async (event) => {
  try {
    const files = event.target.files;
    if (!files || !files.length) {
      return;
    }
    const ok = window.confirm("导入会覆盖当前项目文件，确定继续吗？");
    if (!ok) {
      return;
    }
    await saveCurrentFile();
    await importProjectFromFolder(files);
  } catch (error) {
    setStatus(String(error.message || error), "error");
    logOutput.textContent = String(error);
  } finally {
    folderInput.value = "";
  }
});

bootstrap().catch((error) => {
  setStatus(String(error.message || error), "error");
  logOutput.textContent = String(error);
});

setPreviewMode(false);
