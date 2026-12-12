(function () {
  const { getJson, escapeHtml } = window.SlopeKGApi;
  const elements = {
    input: document.getElementById("pdfInput"),
    drop: document.getElementById("dropZone"),
    selected: document.getElementById("selectedFiles"),
    uploadOnly: document.getElementById("uploadOnlyBtn"),
    rerun: document.getElementById("rerunBtn"),
    reextract: document.getElementById("reextractBtn"),
    refresh: document.getElementById("refreshBtn"),
    rows: document.getElementById("documentRows"),
    summary: document.getElementById("documentSummary"),
    error: document.getElementById("jobError"),
    ocrPages: document.getElementById("ocrPages"),
    ocrDevice: document.getElementById("ocrDevice"),
    ocrWorkers: document.getElementById("ocrWorkers"),
    ocrBatchSize: document.getElementById("ocrBatchSize"),
    forceOcr: document.getElementById("forceOcr"),
  };

  let selectedFiles = [];
  let jobIsBusy = false;
  let requestIsBusy = false;

  const {render: renderJob, setProgress} = window.SlopeKGJob;

  function formatBytes(bytes) {
    const value = Number(bytes || 0);
    if (value < 1024) return `${value} B`;
    if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / 1024 ** 2).toFixed(2)} MB`;
  }

  function setFiles(files) {
    const seen = new Set();
    selectedFiles = Array.from(files).filter((file) => {
      const key = `${file.name}:${file.size}:${file.lastModified}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    renderSelectedFiles();
  }

  function renderSelectedFiles() {
    updateActionButtons();
    if (!selectedFiles.length) {
      elements.selected.innerHTML = '<div class="detail-empty">尚未选择文件。</div>';
      return;
    }
    elements.selected.innerHTML = selectedFiles.map((file) => {
      const ok = file.name.toLowerCase().endsWith(".pdf") && file.size > 0 && file.size <= 256 * 1024 ** 2;
      return `<div class="selected-file"><div><strong>${escapeHtml(file.name)}</strong><small>${formatBytes(file.size)}</small></div><span class="badge ${ok ? "available" : "missing"}">${ok ? "可上传" : "类型或大小不合规"}</span></div>`;
    }).join("");
  }

  function uploadFiles(files) {
    return new Promise((resolve, reject) => {
      const data = new FormData();
      files.forEach((file) => data.append("files", file, file.name));
      data.append("options", JSON.stringify(jobOptions("basic")));
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/documents/upload");
      xhr.upload.onprogress = (event) => {
        const percent = event.lengthComputable ? Math.round(event.loaded / event.total * 100) : 0;
        setProgress(percent, "upload", `正在上传 ${files.length} 个PDF（${formatBytes(event.loaded)} / ${formatBytes(event.total)}）`, "running");
      };
      xhr.onload = () => {
        let payload = {};
        try { payload = JSON.parse(xhr.responseText || "{}"); } catch (_) { /* handled below */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(payload);
        else reject(new Error(payload.error || `上传失败：HTTP ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("上传网络连接失败"));
      xhr.send(data);
    });
  }

  function jobOptions(parseMode, reuseParsed = false, ocrPagesOverride = null) {
    return {
      ocr_pages: ocrPagesOverride == null ? Math.max(0, Math.min(1000, Number(elements.ocrPages.value || 0))) : ocrPagesOverride,
      ocr_device: elements.ocrDevice.value || "auto",
      ocr_workers: Math.max(1, Math.min(16, Number(elements.ocrWorkers.value || 4))),
      ocr_batch_size: Math.max(0, Math.min(32, Number(elements.ocrBatchSize.value || 0))),
      force_ocr: elements.forceOcr.checked,
      parse_mode: parseMode,
      reuse_parsed: reuseParsed,
    };
  }

  async function startJob(parseMode = "basic", reuseParsed = false, ocrPagesOverride = null) {
    const response = await fetch("/api/pipeline/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(jobOptions(parseMode, reuseParsed, ocrPagesOverride)),
    });
    const job = await response.json();
    if (!response.ok) throw new Error(job.error || (response.status === 409 ? '已有识别任务正在运行，请等待结束后再启动。' : `启动失败：HTTP ${response.status}`));
    renderJob(job);
  }

  async function handleUpload() {
    if (!selectedFiles.length) return;
    setBusy(true);
    elements.error.hidden = true;
    try {
      const result = await uploadFiles(selectedFiles);
      setProgress(100, "upload", result.message || `${result.count} 个PDF已上传并自动触发解析`, "completed");
      selectedFiles = [];
      elements.input.value = "";
      renderSelectedFiles();
      await loadOverview();
      if (result.job) renderJob(result.job);
    } catch (error) {
      setProgress(0, "failed", "上传失败", "failed");
      elements.error.hidden = false;
      elements.error.textContent = error.message;
    } finally {
      setBusy(false);
    }
  }

  function setBusy(busy) {
    requestIsBusy = busy;
    updateActionButtons();
  }

  function updateActionButtons() {
    const valid = selectedFiles.length > 0 && selectedFiles.every((file) => file.name.toLowerCase().endsWith(".pdf") && file.size > 0 && file.size <= 256 * 1024 ** 2);
    const busy = requestIsBusy || jobIsBusy;
    elements.uploadOnly.disabled = busy || !valid;
    elements.rerun.disabled = busy;
    elements.reextract.disabled = busy;
  }

  function pageTypeSummary(types) {
    const labels = { native_text: "原生文本", table: "表格", drawing: "图纸", scanned: "扫描", mixed: "图文混合", blank: "空白", not_parsed: "未处理" };
    const entries = Object.entries(types || {}).filter(([, count]) => count);
    return entries.length ? entries.map(([type, count]) => `${labels[type] || type} ${count}`).join("；") : "暂无逐页结果";
  }

  function ocrSummary(counts) {
    const entries = Object.entries(counts || {});
    if (!entries.length) return '<span class="badge available">无需OCR</span>';
    const warning = entries.some(([status]) => ["pending", "failed", "engine_missing"].includes(status));
    const labels = { pending: "待执行", done: "已完成", failed: "失败", engine_missing: "引擎缺失", skipped_limit: "本次未执行" };
    return `<span class="badge ${warning ? "pending" : "available"}">${entries.map(([status, count]) => `${labels[status] || status} ${count}`).join("；")}</span>`;
  }

  function renderDocuments(inventory) {
    inventory = {count:0,parsed_count:0,unparsed_count:0,rows:[],...inventory};
    elements.summary.textContent = inventory.unparsed_count
      ? `${inventory.parsed_count}/${inventory.count} 当前；${inventory.unparsed_count} 个待自动更新`
      : `${inventory.parsed_count}/${inventory.count} 已是最新`;
    elements.summary.className = `badge ${inventory.unparsed_count ? "pending" : "available"}`;
    if (!inventory.rows.length) {
      elements.rows.innerHTML = '<tr><td colspan="6" class="detail-empty">原始资料目录中暂无PDF，请先上传。</td></tr>';
      return;
    }
    elements.rows.innerHTML = inventory.rows.map((row) => `<tr>
      <td><strong>${escapeHtml(row.file_name)}</strong><small class="table-subtext">${escapeHtml(row.modified_at)}</small></td>
      <td>${formatBytes(row.size_bytes)}</td>
      <td>${row.parsed ? `${escapeHtml(row.kind || "资料")}<small class="table-subtext">${escapeHtml(row.pages)} 页</small>` : `<span class="missing-text">${row.stale ? "文件已变化" : "新增文件"}</span>`}</td>
      <td>${escapeHtml(pageTypeSummary(row.page_types))}</td>
      <td>${row.parsed ? `文本块 ${row.text_blocks}<br/>表格 ${row.tables}<br/>${ocrSummary(row.ocr_status_counts)}` : '<span class="missing-text">等待解析任务</span>'}</td>
      <td><span class="badge ${row.parsed ? "available" : "pending"}">${row.parsed ? "已是最新" : "等待自动更新"}</span></td>
    </tr>`).join("");
  }

  let overviewFlight=false;
  async function loadOverview() {
    if(new URL(location.href).searchParams.has('job')){
      elements.summary.textContent='指定任务';
      elements.rows.innerHTML='<tr><td colspan="6">当前定位指定任务；该任务的处理结果见上方处理详情，历史资料请从识别任务列表打开。</td></tr>';
      const marker=document.getElementById('artifactVersion');if(marker)marker.textContent='此处不展示其他任务生成的全局解析成果。';
      return;
    }
    if(overviewFlight)return;overviewFlight=true;
    try {
      const [, status] = await Promise.all([getJson("/api/documents").then(renderDocuments), getJson("/api/status", {})]);
      const versionLabels = { current: "成果由当前实现生成", unversioned: "旧成果未记录实现版本，请核验后更新", different_implementation: "成果与当前实现不同，请核验后更新" };
      const marker = document.getElementById("artifactVersion");
      if (marker) {
        const layers = status.layer_versions || {};
        const layerLabels = { current: "当前实现", unversioned: "旧成果无版本记录", different_implementation: "其他实现生成", absent: "未生成" };
        const detail = Object.keys(layers).map(name => `${name}：${layerLabels[layers[name]] || "未知"}`).join("；");
        marker.textContent = `${versionLabels[status.version_status] || "成果版本未知"}；生成时间：${status.updated_at || "未生成"}${detail ? `；${detail}` : ""}`;
      }
    } catch (error) {
      elements.rows.innerHTML = `<tr><td colspan="6">状态加载失败：${escapeHtml(error.message)}</td></tr>`;
    } finally {overviewFlight=false;}
  }

  elements.drop.addEventListener("click", () => elements.input.click());
  elements.drop.addEventListener("keydown", (event) => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); elements.input.click(); } });
  elements.input.addEventListener("change", () => setFiles(elements.input.files));
  ["dragenter", "dragover"].forEach((name) => elements.drop.addEventListener(name, (event) => { event.preventDefault(); elements.drop.classList.add("dragging"); }));
  ["dragleave", "drop"].forEach((name) => elements.drop.addEventListener(name, (event) => { event.preventDefault(); elements.drop.classList.remove("dragging"); }));
  elements.drop.addEventListener("drop", (event) => setFiles(event.dataTransfer.files));
  elements.uploadOnly.addEventListener("click", handleUpload);
  elements.rerun.addEventListener("click", async () => { try { await startJob("basic", false); } catch (error) { elements.error.hidden = false; elements.error.textContent = error.message; } });
  elements.reextract.addEventListener("click", async () => { try { await startJob("basic", true, 0); } catch (error) { elements.error.hidden = false; elements.error.textContent = error.message; } });
  elements.refresh.addEventListener("click", loadOverview);
  window.addEventListener('pipeline:busy', event => {jobIsBusy = event.detail; renderSelectedFiles();});
  window.addEventListener('pipeline:finished', loadOverview);
  loadOverview();
  setInterval(() => {if(!document.hidden)loadOverview();}, 5000);
})();
