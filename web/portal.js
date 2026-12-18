const api = window.SlopeKGApi;
const page = document.body.dataset.page;

function badge(status, label = api.statusLabel(status)) {
  return `<span class="badge ${api.escapeHtml(status)}">${api.escapeHtml(label)}</span>`;
}

function percent(value) {
  return `${Math.round(Number(value || 0) * 100)}%`;
}

function metric(value, label) {
  return `<div class="card metric-card"><strong>${api.escapeHtml(value)}</strong><span>${api.escapeHtml(label)}</span></div>`;
}

async function dashboard() {
  const [status, monitoring] = await Promise.all([
    api.getJson("/api/status", {}),
    api.getJson("/api/monitoring/catalog", { series: [] }),
  ]);
  const graph = status.graph || {};
  const slopes = graph.node_type_counts?.Slope ?? 0;
  document.querySelector("#dashboardMetrics").innerHTML = [
    metric(slopes, "候选边坡"),
    metric(graph.nodes ?? "-", "图谱节点"),
  ].join("");
  document.querySelector("#dashboardBoundary").innerHTML = [
    ["实例数据", `${status.parsed?.documents ?? 0}份PDF、${status.parsed?.pages ?? 0}页已进入逐页自适应解析`],
    ["实体状态", `${slopes}个候选边坡，边界和编号可继续现场复核`],
    ["动态数据", monitoring.series?.length ? `会昌${monitoring.files}表历史监测已接入；字段与测点归属待核。近期气象、巡检和养护仍待接入。` : "监测、近期气象、巡检和养护接口已预留但未接入"],
    ["规则库", "可查阅判据，部分规则支持手工试算"],
  ].map(([name, value]) => `<div class="detail-row"><small>${name}</small>${value}</div>`).join("");
  setupStandaloneExport();
}

function setupStandaloneExport() {
  const button = document.querySelector("#exportStandaloneBtn");
  if (!button || button.dataset.ready === "true") return;
  button.dataset.ready = "true";
  const fileName = document.querySelector("#exportFileName");
  const graphMode = document.querySelector("#exportGraphMode");
  const status = document.querySelector("#exportStatus");
  const link = document.querySelector("#exportDownloadLink");
  button.addEventListener("click", async () => {
    button.disabled = true;
    link.hidden = true;
    status.textContent = "正在生成离线HTML…";
    try {
      const response = await fetch("/api/export/standalone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_name: fileName.value.trim(), graph_mode: graphMode.value }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || `导出失败：HTTP ${response.status}`);
      link.href = payload.download_url;
      link.download = payload.file_name;
      link.textContent = `再次下载 ${payload.file_name}`;
      link.hidden = false;
      status.textContent = `已生成 ${payload.file_name}，大小 ${(Number(payload.bytes || 0) / 1024).toFixed(1)} KB。`;
      link.click();
    } catch (error) {
      status.textContent = `导出失败：${error.message}`;
    } finally {
      button.disabled = false;
    }
  });
}

async function dataStatusPage() {
  const [completeness, interfaces, evaluation, status] = await Promise.all([
    api.getJson("/api/completeness", { summary: {}, reports: [] }),
    api.getJson("/api/interfaces", { interfaces: [] }),
    api.getJson("/api/evaluation", { automatic_coverage: {}, parser: {}, discovery: {} }),
    api.getJson("/api/status", { parsed: {} }),
  ]);
  const summary = completeness.summary || {};
  const rows = interfaces.interfaces || [];
  document.querySelector("#statusMetrics").innerHTML = [
    metric(summary.slopes || 0, "候选边坡"),
    metric(percent(summary.average_risk_data_completeness), "历史图谱平均完整度"),
    metric(rows.filter((row) => row.status.startsWith("implemented")).length, "已实现/样例接口"),
    metric(rows.filter((row) => !row.status.startsWith("implemented")).length, "待接入/待确认接口"),
  ].join("");
  document.querySelector("#interfaceRows").innerHTML = rows.map((row) => `<tr><td class="code-path">${api.escapeHtml(row.path)}</td><td>${api.escapeHtml(row.method)}</td><td>${api.escapeHtml(row.domain)}</td><td>${badge(row.status)}</td><td>${api.escapeHtml(row.description)}</td></tr>`).join("");
  const coverageRows = Object.entries(evaluation.active_graph_coverage || evaluation.automatic_coverage || {});
  const discovery = evaluation.discovery || {};
  document.querySelector("#evaluationRows").innerHTML = [
    `<tr><td>自动发现边坡</td><td>${discovery.slopes ?? "-"} 个；唯一路线+桩号 ${discovery.unique_slope_keys ?? discovery.unique_stations ?? "-"}</td><td>${discovery.slopes && discovery.slopes === (discovery.unique_slope_keys ?? discovery.unique_stations) ? "通过" : "检查"}</td></tr>`,
    ...coverageRows.map(([name, value]) => `<tr><td>${api.escapeHtml(evaluationLabel(name))}</td><td>${api.escapeHtml(`${value.available ?? "-"}/${value.total ?? "-"}`)}</td><td>${value.coverage == null ? "未覆盖" : percent(value.coverage)}</td></tr>`),
    `<tr><td>质量门通过率</td><td>${Object.keys(evaluation.quality_gates || {}).length} 项</td><td>${percent(evaluation.quality_gate_pass_rate)}</td></tr>`,
  ].join("");
  const pageTypes = evaluation.parser?.page_type_counts || {};
  const engineering = evaluation.engineering_tables || {};
  const issueLabels = {station_unresolved: "报告通用参数，未绑定具体边坡", caption_station_mismatch: "表题桩号与章节桩号不一致", possible_text_table_status_conflict: "正文与表格结论可能不一致", text_table_status_conflict: "正文与表格结论不一致"};
  document.querySelector("#engineeringReviewRows").innerHTML = `<p>已提取 ${api.escapeHtml(engineering.tables || 0)} 张计算相关表、${api.escapeHtml(engineering.parameter_values || 0)} 个材料参数值、${api.escapeHtml(engineering.stability_results || 0)} 条工况结果。数量不等于准确率，请结合原件核对适用范围。</p>${(engineering.review_candidates || []).map(r => `<div class="detail-row"><small>${api.escapeHtml(r.source_file)} · 第${api.escapeHtml(r.page)}页</small><strong>${api.escapeHtml(r.station || "未绑定具体边坡")}</strong><p>${api.escapeHtml((r.quality_issues || []).map(i => issueLabels[i] || i).join("；"))}</p></div>`).join("")}`;
  const ocrCounts = status.parsed?.ocr_status_counts || {};
  const strategyDescription = { native_text: "原生文字+章节解析", table: "原生版面+表格抽取", drawing: "矢量图纸+标题栏局部OCR", scanned: "扫描页整页OCR", mixed: "原生文字与OCR合并" };
  const strategyRows = Object.entries(pageTypes).map(([type, count]) => `<div class="detail-row"><small>${api.escapeHtml(strategyDescription[type] || type)}</small><strong>${api.escapeHtml(count)} 页</strong> ${badge(type === "native_text" || type === "table" ? "implemented" : "pending")}</div>`);
  const unfinishedOcr = Object.entries(ocrCounts).filter(([name]) => !["done", "failed"].includes(name)).reduce((sum, [, count]) => sum + Number(count || 0), 0);
  const ocrState = (ocrCounts.failed || 0) > 0 ? ["failed", "有失败任务"] : unfinishedOcr > 0 ? ["pending", "待处理"] : (ocrCounts.done || 0) > 0 ? ["completed", "已完成"] : ["not_applicable", "无OCR任务"];
  strategyRows.push(`<div class="detail-row"><small>OCR执行状态</small>完成 ${api.escapeHtml(ocrCounts.done || 0)} / 失败 ${api.escapeHtml(ocrCounts.failed || 0)} / 待执行 ${api.escapeHtml(unfinishedOcr)} ${badge(...ocrState)}</div>`);
  document.querySelector("#parserStrategyRows").innerHTML = strategyRows.join("");
  document.querySelector("#missingRows").innerHTML = (completeness.reports || []).map((report) => {
    const missing = (report.fields || []).filter((item) => item.status !== "available").slice(0, 8);
    return `<tr><td>${api.escapeHtml(report.label)}</td><td>${percent(report.risk_data_completeness)}</td><td>${report.blocking_count}</td><td>${missing.map((item) => `${api.escapeHtml(item.label_zh)} ${badge(item.status)}`).join(" ")}</td></tr>`;
  }).join("");
}

function evaluationLabel(code) {
  return ({
    registry: "边坡登记",
    coordinates: "边坡端点坐标",
    survey_control_points: "测量控制点（非端点）",
    treatment: "治理方案与安全系数",
    geometry: "坡高坡度",
    slope_type: "路堤/路堑",
    material_nature: "土质/岩质",
    slope_aspect: "坡向",
    slope_structure: "斜坡结构",
    lithology: "岩性词项",
    stratum: "地层词项",
    structural_plane: "结构面",
    vegetation: "植被情况",
    historical_deformation: "历史变形迹象",
    hydrology_baseline: "历史水文基线",
    protection_design: "防护设计",
    current_deformation: "近期变形巡检",
    stability: "稳定性工况",
    multi_source: "多来源交叉确认",
  })[code] || code;
}

(async () => {
  try {
    if (page === "dashboard") await dashboard();
    if (page === "slopes") {
      const archive = new URL("./slope-library.html", location.href);
      const query = new URLSearchParams(location.search);
      const id = query.get("slope_id");
      if (id) archive.searchParams.set("slope_id", id);
      if (window.SlopeKGNav?.returnTo) archive.searchParams.set("return_to", window.SlopeKGNav.returnTo);
      if (["#attributes", "#identity"].includes(location.hash)) archive.hash = location.hash;
      location.replace(archive.href);
      return;
    }
    if (page === "data-status") await dataStatusPage();
    const initialStatus = await api.getJson("/api/status", {});
    let version = `${initialStatus.updated_at || ""}|${initialStatus.publication_stage || ""}|${initialStatus.graph?.nodes || ""}`;
    setInterval(async () => {
      if (document.hidden) return;
      const latest = await api.getJson("/api/status", {});
      const next = `${latest.updated_at || ""}|${latest.publication_stage || ""}|${latest.graph?.nodes || ""}`;
      if (version && next !== version) window.location.reload();
      version = next;
    }, 5000);
  } catch (error) {
    console.error(error);
    document.querySelectorAll(".loading").forEach((node) => { node.textContent = `加载失败：${error.message}`; });
  }
})();
