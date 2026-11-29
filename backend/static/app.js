/* GeoBank 前端：无构建，原生 JS。数据全部来自 /api。 */

const state = {
  mode: "curriculum",
  versions: [],
  volume: null,
  sectionCode: null,
  codes: new Set(),
  lastPractice: null,
  leaves: [],           // [{code, path, name}]
  codePath: {},         // code -> [路径段]
  catalog: null,        // {questionTypes:[], difficultyMin, difficultyMax}
  editor: { id: null, images: [] },
};

const $ = (id) => document.getElementById(id);
const TOKEN_KEY = "geobank-access-token";
const accessToken = () => sessionStorage.getItem(TOKEN_KEY) || "";

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const token = accessToken();
  if (token) headers.set("X-GeoBank-Token", token);
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const payload = await response.json();
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail ?? payload);
    } catch (_) { /* 保留 statusText */ }
    const error = new Error(`${response.status} ${detail}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

/* ---------------- 轻提示与主题 ---------------- */
let toastTimer = null;
function toast(message, type = "success") {
  const box = $("toast");
  if (!box) return;
  box.textContent = message;
  box.dataset.type = type;
  box.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("show"), 3500);
}

function initTheme() {
  const button = $("themeToggle");
  if (!button) return;
  button.onclick = () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("geobank-theme", next); } catch (_) { /* 忽略 */ }
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", next === "dark" ? "#000000" : "#f5f5f7");
  };
}

/* ---------------- 访问口令门 ---------------- */
async function unlock(token) {
  const response = await fetch("/api/info", { headers: { "X-GeoBank-Token": token }, cache: "no-store" });
  if (!response.ok) throw new Error(response.status === 401 ? "口令不正确" : `服务返回 ${response.status}`);
  try { sessionStorage.setItem(TOKEN_KEY, token); } catch (_) { /* 忽略 */ }
  $("gate").classList.add("hidden");
}

function initGate() {
  if (!window.GEOBANK_AUTH_REQUIRED) return false;
  $("gate").classList.remove("hidden");
  $("appRoot").classList.add("behind-gate");
  const submit = async () => {
    const token = $("gateToken").value.trim();
    if (!token) { $("gateError").textContent = "请输入访问口令"; return; }
    $("gateSubmit").disabled = true;
    $("gateError").textContent = "";
    try {
      await unlock(token);
      startApp();
    } catch (error) {
      $("gateError").textContent = error.message;
      $("gateToken").focus();
    } finally {
      $("gateSubmit").disabled = false;
    }
  };
  $("gateSubmit").onclick = submit;
  $("gateToken").onkeydown = (event) => { if (event.key === "Enter") submit(); };
  $("gateToken").focus();
  return true;
}

/* ---------------- 侧栏工作区 ---------------- */
const WORKSPACE_LABELS = {
  dashboard: "工作台",
  practice: "同步练习",
  library: "题库维护",
  import: "自动导入",
  analytics: "学情分析",
  courseware: "课件导学案",
};

function activateWorkspace(name) {
  if (!WORKSPACE_LABELS[name]) name = "dashboard";
  document.querySelectorAll("[data-workspace-panel]").forEach((panel) => {
    panel.classList.toggle("hidden", panel.dataset.workspacePanel !== name);
  });
  document.querySelectorAll(".nav-item").forEach((button) => {
    const active = button.dataset.workspace === name;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  });
  if ($("crumb")) $("crumb").textContent = WORKSPACE_LABELS[name];
  const cwGroup = $("sideCwGroup");
  if (cwGroup) cwGroup.classList.toggle("hidden", name !== "courseware");
  document.documentElement.dataset.activeWorkspace = name;
  try { localStorage.setItem("geobank-workspace", name); } catch (_) { /* 忽略 */ }
}

function initWorkspaceNav() {
  document.querySelectorAll(".nav-item").forEach((button) => {
    button.onclick = () => {
      // 已在课件工作区时，再点入口可收起/展开侧栏里的教材目录
      if (button.dataset.workspace === "courseware" && button.classList.contains("active")) {
        const group = $("sideCwGroup");
        if (group) { group.classList.toggle("hidden"); return; }
      }
      activateWorkspace(button.dataset.workspace);
    };
  });
  document.querySelectorAll("[data-go]").forEach((button) => {
    button.onclick = () => activateWorkspace(button.dataset.go);
  });
  activateWorkspace(document.documentElement.dataset.activeWorkspace || "dashboard");
}

/* ---------------- 顶部状态 ---------------- */
function renderDashboard(info) {
  const db = info.database;
  $("statQuestions").textContent = db.questions ?? 0;
  $("statPublished").textContent = db.by_status?.published ?? 0;
  $("statDraft").textContent = db.by_status?.draft ?? 0;
  $("statAssets").textContent = db.assets ?? 0;
  $("statAssetsSub").textContent = `练习 ${db.practices ?? 0} / 课件 ${db.coursewares ?? 0}`;
  if ($("sideVersion")) {
    $("sideVersion").textContent = `${info.catalog.volumes} 册 / ${info.catalog.sections} 节`;
  }
}

async function loadInfo() {
  try {
    const info = await api("/api/info");
    renderDashboard(info);
    const { questions, by_status, assets } = info.database;
    const published = by_status.published || 0;
    const draft = by_status.draft || 0;
    $("status").textContent =
      `题库 ${questions} 题（已发布 ${published} / 草稿 ${draft}）` +
      ` · 图片 ${assets ?? 0} 张` +
      ` · 课件 ${info.database.coursewares ?? 0} 份 · 练习 ${info.database.practices ?? 0} 份` +
      ` · 教材 ${info.catalog.volumes} 册 / ${info.catalog.sections} 节` +
      (info.catalog.errors.length ? ` · ⚠ ${info.catalog.errors[0]}` : "");
  } catch (error) {
    $("status").textContent = `加载失败：${error.message}`;
  }
}

/* ---------------- 按教材节 ---------------- */
async function loadVersions() {
  const data = await api("/api/catalog/versions");
  state.versions = data.versions;
  const select = $("versionSelect");
  select.innerHTML = "";
  data.versions.forEach((version) => {
    const option = document.createElement("option");
    option.value = version.code;
    option.textContent = version.name;
    select.appendChild(option);
  });
  select.onchange = () => fillVolumes(select.value);
  if (data.versions.length) fillVolumes(data.versions[0].code);
}

function fillVolumes(versionCode) {
  const version = state.versions.find((item) => item.code === versionCode);
  const select = $("volumeSelect");
  select.innerHTML = "";
  if (!version) return;
  version.volumes.forEach((volume) => {
    const option = document.createElement("option");
    option.value = volume.code;
    option.textContent = `${volume.name}（${volume.units} 单元 / ${volume.sections} 节）`;
    select.appendChild(option);
  });
  select.disabled = false;
  select.onchange = () => loadVolume(select.value);
  if (version.volumes.length) loadVolume(version.volumes[0].code);
}

async function loadVolume(code) {
  const volume = await api(`/api/catalog/volumes/${code}`);
  state.volume = volume;
  $("volumeHint").textContent = `${volume.label}：点选一节`;
  const list = $("sectionList");
  list.innerHTML = "";
  volume.units.forEach((unit) => {
    const title = document.createElement("div");
    title.className = "unit-title";
    title.textContent = unit.name;
    list.appendChild(title);
    unit.sections.forEach((section) => {
      const item = document.createElement("div");
      item.className = "section-item";
      item.dataset.code = section.code;
      const kind = section.kind === "section" ? `p.${section.page ?? "-"}` : (section.kind === "project" ? "研究" : "活动");
      item.innerHTML = `<span>${escapeHtml(section.name)}</span><span class="kind">${kind}</span>`;
      item.onclick = () => selectSection(section.code, item);
      list.appendChild(item);
    });
  });
}

function selectSection(code, element) {
  state.sectionCode = code;
  state.mode = "curriculum";
  document.querySelectorAll(".section-item").forEach((node) => node.classList.remove("active"));
  element?.classList.add("active");
  refreshAvailability();
  syncCoursewareToSection(code).catch(() => {});
}

/* ---------------- 知识点树 ---------------- */
async function loadKnowledgeTree() {
  const data = await api("/api/knowledge/tree");
  const root = $("knowledgeTree");
  root.innerHTML = "";
  root.appendChild(renderNodes(data.nodes, []));
  state.leaves = [];
  state.codePath = {};
  indexNodes(data.nodes, []);
  renderKnowledgePicker([]);
  populateFilters();
}

function indexNodes(nodes, trail) {
  nodes.forEach((node) => {
    const path = [...trail, node.name];
    state.codePath[node.code] = path;
    if (node.leaf) state.leaves.push({ code: node.code, path: path.join(" / "), name: node.name });
    if (node.children) indexNodes(node.children, path);
  });
}

function renderNodes(nodes, trail) {
  const fragment = document.createDocumentFragment();
  nodes.forEach((node) => {
    const path = [...trail, node.name];
    if (node.children && node.children.length) {
      const details = document.createElement("details");
      details.open = node.level <= 2;
      const summary = document.createElement("summary");
      summary.textContent = `${node.name}（${node.code}）`;
      details.appendChild(summary);
      details.appendChild(renderNodes(node.children, path));
      fragment.appendChild(details);
    } else {
      const label = document.createElement("label");
      label.className = "leaf";
      label.dataset.text = `${node.name} ${node.code} ${path.join(" ")}`.toLowerCase();
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = node.code;
      box.onchange = () => {
        if (box.checked) state.codes.add(node.code);
        else state.codes.delete(node.code);
        state.mode = "knowledge";
        renderPicked();
        refreshAvailability();
      };
      label.appendChild(box);
      label.appendChild(document.createTextNode(`${node.name} · ${node.code}`));
      fragment.appendChild(label);
    }
  });
  return fragment;
}

function renderPicked() {
  const box = $("pickedCodes");
  box.innerHTML = "";
  if (!state.codes.size) {
    box.innerHTML = '<span class="hint">未勾选知识点</span>';
    return;
  }
  state.codes.forEach((code) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = code;
    const remove = document.createElement("button");
    remove.textContent = "×";
    remove.onclick = () => {
      state.codes.delete(code);
      const input = document.querySelector(`#knowledgeTree input[value="${code}"]`);
      if (input) input.checked = false;
      renderPicked();
      refreshAvailability();
    };
    chip.appendChild(remove);
    box.appendChild(chip);
  });
}

function filterKnowledge(keyword) {
  const word = keyword.trim().toLowerCase();
  document.querySelectorAll("#knowledgeTree label.leaf").forEach((label) => {
    label.style.display = !word || label.dataset.text.includes(word) ? "" : "none";
  });
  document.querySelectorAll("#knowledgeTree details").forEach((details) => {
    const visible = [...details.querySelectorAll("label.leaf")].some(
      (label) => label.style.display !== "none",
    );
    details.style.display = visible ? "" : "none";
    if (word && visible) details.open = true;
  });
}

/* ---------------- 可用题量 / 生成 ---------------- */
async function refreshAvailability() {
  const params = new URLSearchParams();
  if (state.mode === "curriculum" && state.sectionCode) {
    params.set("section_code", state.sectionCode);
  } else if (state.mode === "knowledge" && state.codes.size) {
    params.set("knowledge_codes", [...state.codes].join(","));
  } else {
    $("availability").textContent = "";
    $("generateBtn").disabled = true;
    return;
  }
  try {
    const data = await api(`/api/practice/availability?${params}`);
    const buckets = data.by_difficulty;
    $("availability").textContent =
      `可抽 ${data.matched} 题（1-5 难度：${[1, 2, 3, 4, 5].map((n) => buckets[n] ?? 0).join(" / ")}）`;
    $("generateBtn").disabled = data.matched === 0;
  } catch (error) {
    $("availability").textContent = `统计失败：${error.message}`;
    $("generateBtn").disabled = true;
  }
}

function buildQuota() {
  const quota = {};
  [1, 2, 3, 4, 5].forEach((level) => {
    const value = $(`q${level}`).value.trim();
    if (value !== "") quota[String(level)] = Number(value);
  });
  return Object.keys(quota).length ? quota : null;
}

async function generate() {
  if (state.mode === "curriculum" && !state.sectionCode) return;
  if (state.mode === "knowledge" && !state.codes.size) return;
  const body = {
    count: Number($("countInput").value) || 6,
    max_per_code: Number($("maxPerCodeInput").value) || 2,
    seed: $("seedInput").value.trim(),
    include_answers: $("answersInput").checked,
    difficulty_quota: buildQuota(),
  };
  if (state.mode === "curriculum") body.section_code = state.sectionCode;
  else body.knowledge_codes = [...state.codes];
  state.lastParams = body;

  $("generateBtn").disabled = true;
  try {
    const practice = await api("/api/practice/generate", {
      method: "POST",
      body: JSON.stringify(body),
    });
    state.lastPractice = practice;
    renderPractice(practice);
  } catch (error) {
    $("result").innerHTML = `<div class="notice">生成失败：${error.message}</div>`;
  } finally {
    $("generateBtn").disabled = false;
  }
}

function questionCard(question) {
  const options = (question.options || [])
    .map((option) => `<li>${option.label}. ${escapeHtml(option.content)}</li>`)
    .join("");
  const images = (question.images || [])
    .filter((image) => image.url)
    .map(
      (image) => `<figure><img src="${image.url}" alt="${escapeHtml(image.caption || image.role)}" />
        ${image.caption ? `<figcaption>${escapeHtml(image.caption)}</figcaption>` : ""}</figure>`,
    )
    .join("");
  const answer = question.answer
    ? `<div class="q-answer"><span class="label">答案</span>${escapeHtml(question.answer)}
       ${question.analysis ? `<div class="analysis"><span class="label">解析</span>${escapeHtml(question.analysis)}</div>` : ""}</div>`
    : "";
  return `
    <article class="question">
      <div class="q-head">
        <span class="q-no">${question.number}.</span>
        <span class="badge">${escapeHtml(question.question_type)}</span>
        <span class="badge diff-${question.difficulty}">难度 ${question.difficulty}</span>
        ${question.source_ref ? `<span class="hint">${escapeHtml(question.source_ref)}</span>` : ""}
      </div>
      <div class="q-content">${escapeHtml(question.content)}</div>
      ${options ? `<ul class="q-options">${options}</ul>` : ""}
      ${images ? `<div class="q-images">${images}</div>` : ""}
      ${answer}
    </article>`;
}

function renderPractice(practice) {
  const parts = [];
  parts.push(
    `<div class="practice-head"><h2>${escapeHtml(practice.title)}</h2>
     <span class="hint">共 ${practice.questions.length} 题 · 候选 ${practice.stats.candidates} · 尚未保存</span></div>`,
  );
  const diff = practice.stats.by_difficulty;
  parts.push(
    `<div class="practice-meta">难度分布：${[1, 2, 3, 4, 5]
      .map((level) => `${level} 级 ${diff[String(level)] || 0}`)
      .join(" · ")}　|　知识点覆盖：${Object.keys(practice.stats.knowledge_coverage).length} 个</div>`,
  );
  (practice.warnings || []).forEach((warning) => {
    parts.push(`<div class="notice">${escapeHtml(warning)}</div>`);
  });
  practice.questions.forEach((question) => parts.push(questionCard(question)));
  $("result").innerHTML = parts.join("");
  $("printBtn").disabled = false;
  $("savePracticeBtn").disabled = practice.questions.length === 0;
}

function renderSavedPractice(record) {
  const cards = record.items
    .map((item, index) => questionCard({ ...item.snapshot, number: index + 1 }))
    .join("");
  const created = (record.created_at || "").slice(0, 16).replace("T", " ");
  $("result").innerHTML = `
    <div class="practice-head"><h2>${escapeHtml(record.title)}</h2>
      <span class="hint">已保存 · ${created} · ${record.item_count} 题</span></div>
    <div class="practice-meta">
      <a href="/api/practices/${record.id}/print?version=student" target="_blank">打印学生版</a> ·
      <a href="/api/practices/${record.id}/print?version=teacher" target="_blank">打印教师版</a> ·
      <a href="/api/practices/${record.id}/pdf?version=teacher" target="_blank">下载 PDF（教师版）</a> ·
      <a href="/api/practices/${record.id}/pdf?version=student" target="_blank">PDF（学生版）</a> ·
      <a href="/api/practices/${record.id}/export?version=teacher">导出 HTML</a>
    </div>
    ${cards}`;
  $("printBtn").disabled = false;
  $("savePracticeBtn").disabled = true;
}

async function savePractice() {
  if (!state.lastParams) return;
  $("savePracticeBtn").disabled = true;
  try {
    const record = await api("/api/practices", {
      method: "POST",
      body: JSON.stringify({ ...state.lastParams, include_answers: true }),
    });
    loadPractices();
    renderSavedPractice(record);
    loadAssessmentPracticeOptions().catch(() => {});
    loadInfo();
  } catch (error) {
    $("result").innerHTML = `<div class="notice">保存失败：${escapeHtml(error.message)}</div>`;
  } finally {
    $("savePracticeBtn").disabled = true;
  }
}

async function loadPractices() {
  try {
    const data = await api("/api/practices?limit=50");
    const box = $("practiceList");
    if (!data.items.length) {
      box.innerHTML = '<div class="hint">还没有保存过练习。生成后点「保存为练习」。</div>';
      return;
    }
    box.innerHTML = "";
    data.items.forEach((practice) => {
      const row = document.createElement("div");
      row.className = "item";
      const info = document.createElement("div");
      info.className = "grow";
      info.innerHTML = `<div class="meta">${(practice.created_at || "").slice(0, 16).replace("T", " ")} · ${practice.item_count} 题 · ${practice.target_kind === "section" ? "按节" : "按知识点"}</div>
        <div>${escapeHtml(practice.title)}</div>`;
      const ops = document.createElement("div");
      ops.className = "ops";
      ops.append(
        makeButton("打开", () => openPractice(practice.id)),
        makeButton("打印学生版", () => window.open(`/api/practices/${practice.id}/print?version=student`, "_blank")),
        makeButton("打印教师版", () => window.open(`/api/practices/${practice.id}/print?version=teacher`, "_blank")),
        makeButton("PDF", () => window.open(`/api/practices/${practice.id}/pdf?version=teacher`, "_blank")),
        makeButton("删除", () => removePractice(practice.id)),
      );
      row.append(info, ops);
      box.appendChild(row);
    });
  } catch (error) {
    $("practiceList").innerHTML = `<div class="hint">练习记录加载失败：${escapeHtml(error.message)}</div>`;
  }
}

async function openPractice(id) {
  try {
    renderSavedPractice(await api(`/api/practices/${id}`));
  } catch (error) {
    $("result").innerHTML = `<div class="notice">打开练习失败：${escapeHtml(error.message)}</div>`;
  }
}

async function removePractice(id) {
  if (!window.confirm("删除这份练习及其题目快照？")) return;
  try {
    await api(`/api/practices/${id}`, { method: "DELETE" });
    loadPractices();
    loadInfo();
  } catch (error) {
    $("practiceList").innerHTML = `<div class="hint">删除失败：${escapeHtml(error.message)}</div>`;
  }
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

/* ---------------- 题库：导入 / 列表 ---------------- */
async function doImport() {
  const text = $("importText").value.trim();
  if (!text) {
    $("importResult").textContent = "请先粘贴或选择 JSONL 内容";
    return;
  }
  try {
    const response = await fetch("/api/import", { method: "POST", body: text });
    const data = await response.json();
    $("importResult").textContent = JSON.stringify(data, null, 2);
    loadInfo();
    loadQuestions();
  } catch (error) {
    $("importResult").textContent = `导入失败：${error.message}`;
  }
}

async function doBulk(action) {
  const label = action === "approve" ? "审核通过" : "发布";
  try {
    const data = await api("/api/questions/bulk-review", {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    $("listSummary").textContent = `批量${label}：${data.changed} 题（跳过 ${data.skipped}）`;
    loadInfo();
    loadQuestions();
    refreshAvailability();
  } catch (error) {
    $("listSummary").textContent = `批量${label}失败：${error.message}`;
  }
}

async function doPublishAll() {
  try {
    const data = await api("/api/questions/publish-drafts", { method: "POST" });
    $("importResult").textContent = `已发布 ${data.published} 题` + (data.failed && data.failed.length ? `，失败 ${data.failed.length}` : "");
    loadInfo();
    loadQuestions();
    refreshAvailability();
  } catch (error) {
    $("importResult").textContent = `发布失败：${error.message}`;
  }
}

function currentFilters() {
  return {
    q: $("fQuery").value.trim(),
    question_type: $("filterType").value,
    knowledge_codes: $("filterKnowledge").value ? [$("filterKnowledge").value] : [],
    difficulty_min: $("filterDifficultyMin").value,
    difficulty_max: $("filterDifficultyMax").value,
    status: $("filterStatus").value,
    source: $("filterSource").value,
  };
}

function populateFilters() {
  const typeSelect = $("filterType");
  const types = (state.catalog && state.catalog.questionTypes) || [];
  typeSelect.innerHTML = '<option value="">全部题型</option>';
  types.forEach((type) => {
    const option = document.createElement("option");
    option.value = type;
    option.textContent = type;
    typeSelect.appendChild(option);
  });
  const knowledgeSelect = $("filterKnowledge");
  knowledgeSelect.innerHTML = '<option value="">全部知识点</option>';
  state.leaves.forEach((leaf) => {
    const option = document.createElement("option");
    option.value = leaf.code;
    option.textContent = leaf.path;
    knowledgeSelect.appendChild(option);
  });
  ["filterDifficultyMin", "filterDifficultyMax"].forEach((id) => {
    const select = $(id);
    const placeholder = id.endsWith("Min") ? "难度下限" : "难度上限";
    select.innerHTML = `<option value="">${placeholder}</option>`;
    for (let level = 1; level <= 5; level += 1) {
      const option = document.createElement("option");
      option.value = String(level);
      option.textContent = `${level} 级`;
      select.appendChild(option);
    }
  });
}

function statusPill(status) {
  return `<span class="status-pill ${status}">${status}</span>`;
}

function makeButton(label, handler, className) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className || "ghost";
  button.textContent = label;
  button.onclick = handler;
  return button;
}

function appendActions(container, item, includeDetail = true) {
  container.innerHTML = "";
  if (includeDetail) container.appendChild(makeButton("详情", () => openDetail(item)));
  if (item.status !== "archived") {
    container.appendChild(makeButton("编辑", () => openEditor(item)));
  }
  if (item.status === "draft") {
    container.appendChild(makeButton("审核通过", () => reviewQuestion(item, "approve"), "primary"));
    container.appendChild(makeButton("归档", () => reviewQuestion(item, "archive")));
  } else if (item.status === "reviewed") {
    container.appendChild(makeButton("发布", () => reviewQuestion(item, "publish"), "primary"));
    container.appendChild(makeButton("退回", () => reviewQuestion(item, "reject")));
    container.appendChild(makeButton("归档", () => reviewQuestion(item, "archive")));
  } else if (item.status === "published") {
    container.appendChild(makeButton("退回", () => reviewQuestion(item, "reject")));
    container.appendChild(makeButton("归档", () => reviewQuestion(item, "archive")));
  } else if (item.status === "archived") {
    container.appendChild(makeButton("恢复", () => reviewQuestion(item, "restore")));
  }
}

async function reviewQuestion(item, action) {
  let note = "";
  if (action === "reject") {
    note = (window.prompt("退回原因（会记入审核日志）", "") || "").trim();
    if (!note) return;
  }
  try {
    await api(`/api/questions/${item.id}/review`, {
      method: "POST",
      body: JSON.stringify({ action, note }),
    });
    $("listSummary").textContent = `已${action === "approve" ? "审核通过" : action === "publish" ? "发布" : action === "reject" ? "退回" : action === "restore" ? "恢复" : "归档"} ${item.id.slice(0, 8)}`;
    loadInfo();
    loadQuestions();
    refreshAvailability();
    if ($("detail").open) $("detail").close();
  } catch (error) {
    $("listSummary").textContent = `操作失败：${error.message}`;
  }
}

async function openDetail(item) {
  const record = await api(`/api/questions/${item.id}`);
  const log = await api(`/api/questions/${item.id}/review-log`);
  $("detailTitle").textContent = `题目详情 · ${record.id.slice(0, 8)}`;
  const options = record.options
    .map((option) => `<li>${option.label}. ${escapeHtml(option.content)}</li>`)
    .join("");
  const images = (record.images || [])
    .filter((image) => image.url)
    .map(
      (image) => `<figure><img src="${image.url}" alt="${escapeHtml(image.caption || image.role)}" />
        ${image.caption ? `<figcaption>${escapeHtml(image.caption)}</figcaption>` : ""}</figure>`,
    )
    .join("");
  $("detailBody").innerHTML = `
    <div class="detail-meta">
      ${statusPill(record.status)}
      <span>难度 ${record.difficulty}</span>
      <span>${escapeHtml(record.question_type)}</span>
      <span>来源 ${escapeHtml(record.source)}</span>
      ${record.source_ref ? `<span>出处 ${escapeHtml(record.source_ref)}</span>` : ""}
      <span>更新 ${record.updated_at}</span>
    </div>
    <div class="detail-content">${escapeHtml(record.content)}</div>
    ${options ? `<ul class="q-options">${options}</ul>` : ""}
    ${images ? `<div class="q-images">${images}</div>` : ""}
    <div class="q-answer"><span class="label">答案</span>${escapeHtml(record.answer)}
      ${record.analysis ? `<div class="analysis"><span class="label">解析</span>${escapeHtml(record.analysis)}</div>` : ""}</div>
    <div class="detail-meta" style="margin-top:10px">
      <span>知识点 ${escapeHtml(record.knowledge_points.map((path) => path.join(" / ")).join("；") || "未标注")}</span>
    </div>`;
  appendActions($("detailActions"), record, false);
  $("detailLog").innerHTML = log.items.length
    ? log.items
        .map(
          (entry) =>
            `<li>${escapeHtml(entry.created_at)} · ${escapeHtml(entry.action)}${entry.note ? ` · ${escapeHtml(entry.note)}` : ""}</li>`,
        )
        .join("")
    : '<li>暂无记录</li>';
  $("detail").showModal();
}

async function loadQuestions() {
  const filters = currentFilters();
  const params = new URLSearchParams();
  if (filters.q) params.set("q", filters.q);
  if (filters.question_type) params.set("question_type", filters.question_type);
  filters.knowledge_codes.forEach((code) => params.append("knowledge_codes", code));
  if (filters.difficulty_min) params.set("difficulty_min", filters.difficulty_min);
  if (filters.difficulty_max) params.set("difficulty_max", filters.difficulty_max);
  if (filters.status) params.set("status", filters.status);
  if (filters.source) params.set("source", filters.source);
  params.set("limit", "100");

  const data = await api(`/api/questions?${params.toString()}`);
  const counts = data.status_counts || {};
  $("listSummary").textContent =
    `命中 ${data.total} 题 · 草稿 ${counts.draft || 0} / 待发布 ${counts.reviewed || 0}` +
    ` / 已发布 ${counts.published || 0} / 归档 ${counts.archived || 0}`;

  const list = $("questionList");
  if (!data.items.length) {
    list.innerHTML = '<div class="hint">没有符合条件的题目，调整筛选或先导入题目。</div>';
    return;
  }
  list.innerHTML = "";
  data.items.forEach((item) => {
    const row = document.createElement("div");
    row.className = "item";
    const info = document.createElement("div");
    info.className = "grow";
    info.innerHTML = `<div class="meta">${statusPill(item.status)} · 难度 ${item.difficulty} · ${escapeHtml(item.question_type)} · ${(item.knowledge_codes || []).join(", ") || "未打标签"}</div>
      <div>${escapeHtml(item.content.slice(0, 80))}${item.content.length > 80 ? "…" : ""}</div>`;
    const ops = document.createElement("div");
    ops.className = "ops";
    appendActions(ops, item);
    row.append(info, ops);
    list.appendChild(row);
  });
}

async function deleteQuestion(item) {
  const ok = window.confirm(
    item.status === "draft"
      ? "草稿将被彻底删除，确定吗？"
      : "该题将转为归档（保留历史、不再进练习），确定吗？",
  );
  if (!ok) return;
  try {
    const result = await api(`/api/questions/${item.id}`, { method: "DELETE" });
    $("importResult").textContent = result.deleted
      ? `已删除草稿 ${item.id.slice(0, 8)}`
      : `已归档 ${item.id.slice(0, 8)}`;
    loadInfo();
    loadQuestions();
    refreshAvailability();
  } catch (error) {
    $("importResult").textContent = `删除失败：${error.message}`;
  }
}

/* ---------------- 题目编辑器 ---------------- */
async function loadContractEnums() {
  try {
    const schema = await api("/api/schema");
    const defs = schema.$defs || {};
    const types = (defs.QuestionType && defs.QuestionType.enum) || [];
    const difficulty = defs.Difficulty || {};
    state.catalog = {
      questionTypes: types.length ? types : ["单项选择", "综合题"],
      min: difficulty.minimum || 1,
      max: difficulty.maximum || 5,
    };
  } catch (_) {
    state.catalog = { questionTypes: ["单项选择", "综合题"], min: 1, max: 5 };
  }
  const typeSelect = $("fType");
  typeSelect.innerHTML = "";
  state.catalog.questionTypes.forEach((type) => {
    const option = document.createElement("option");
    option.value = type;
    option.textContent = type;
    typeSelect.appendChild(option);
  });
  const diffSelect = $("fDifficulty");
  diffSelect.innerHTML = "";
  for (let level = state.catalog.min; level <= state.catalog.max; level += 1) {
    const option = document.createElement("option");
    option.value = String(level);
    option.textContent = `${level} 级`;
    diffSelect.appendChild(option);
  }
  const sourceSelect = $("fSource");
  sourceSelect.innerHTML = "";
  ["手动录入", "skill导入", "批量导入"].forEach((source) => {
    const option = document.createElement("option");
    option.value = source;
    option.textContent = source;
    sourceSelect.appendChild(option);
  });
  populateFilters();
}

function renderKnowledgePicker(selected) {
  const box = $("fKnowledgeList");
  box.innerHTML = "";
  const chosen = new Set(selected || []);
  state.leaves.forEach((leaf) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = leaf.code;
    input.checked = chosen.has(leaf.code);
    label.append(input, document.createTextNode(leaf.path));
    box.appendChild(label);
  });
}

function renderOptionRows(options) {
  const box = $("optionRows");
  box.innerHTML = "";
  const list = options && options.length ? options : [
    { label: "A", content: "" },
    { label: "B", content: "" },
    { label: "C", content: "" },
    { label: "D", content: "" },
  ];
  list.forEach((option) => addOptionRow(option.label, option.content));
}

function addOptionRow(label, content) {
  const row = document.createElement("div");
  row.className = "option-row";
  const labelInput = document.createElement("input");
  labelInput.className = "label";
  labelInput.value = label || "";
  labelInput.maxLength = 1;
  labelInput.placeholder = "A";
  const contentInput = document.createElement("input");
  contentInput.value = content || "";
  contentInput.placeholder = "选项内容";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "ghost";
  remove.textContent = "×";
  remove.onclick = () => row.remove();
  row.append(labelInput, contentInput, remove);
  $("optionRows").appendChild(row);
}

function readOptions() {
  return [...document.querySelectorAll("#optionRows .option-row")]
    .map((row) => {
      const inputs = row.querySelectorAll("input");
      return {
        label: inputs[0].value.trim().toUpperCase(),
        content: inputs[1].value.trim(),
      };
    })
    .filter((option) => option.label && option.content);
}

function openEditor(record) {
  state.editor = { id: record ? record.id : null, images: [] };
  $("editorTitle").textContent = record ? "编辑题目" : "新建题目";
  $("editorError").textContent = "";
  $("fContent").value = record ? record.content : "";
  $("fAnswer").value = record ? record.answer : "";
  $("fAnalysis").value = record ? record.analysis || "" : "";
  $("fSourceRef").value = record ? record.source_ref || "" : "";
  $("fType").value = record ? record.question_type : "单项选择";
  $("fDifficulty").value = String(record ? record.difficulty : 3);
  $("fSource").value = record ? record.source : "手动录入";
  renderOptionRows(record ? record.options : null);
  renderKnowledgePicker(record ? record.knowledge_codes || [] : []);
  renderEditorImages(record ? record.images || [] : []);
  $("editor").showModal();
}

function renderEditorImages(images) {
  state.editor.images = images.map((image) => ({
    asset_id: image.asset_id || null,
    url: image.url || null,
    file: image.file || null,
    role: image.role || "示意图",
    caption: image.caption || "",
  }));
  paintEditorImages();
}

function paintEditorImages() {
  const box = $("imageList");
  box.innerHTML = "";
  if (!state.editor.images.length) {
    box.innerHTML = '<span class="hint">还没有配图</span>';
    return;
  }
  state.editor.images.forEach((image, index) => {
    const item = document.createElement("div");
    item.className = "image-item";
    const preview = document.createElement("img");
    if (image.url) preview.src = image.url;
    preview.alt = image.caption || image.role;
    const roleRow = document.createElement("div");
    roleRow.className = "row";
    const role = document.createElement("select");
    ["地图", "示意图", "图表", "实景"].forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      role.appendChild(option);
    });
    role.value = image.role;
    role.onchange = () => { state.editor.images[index].role = role.value; };
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost";
    remove.textContent = "移除";
    remove.onclick = () => {
      state.editor.images.splice(index, 1);
      paintEditorImages();
    };
    roleRow.append(role, remove);
    const caption = document.createElement("input");
    caption.type = "text";
    caption.placeholder = "图注（可选）";
    caption.value = image.caption || "";
    caption.oninput = () => { state.editor.images[index].caption = caption.value; };
    item.append(preview, roleRow, caption);
    if (!image.asset_id) {
      const note = document.createElement("div");
      note.className = "hint";
      note.textContent = image.file ? `导入包文件：${image.file}` : "未上传文件";
      item.appendChild(note);
    }
    box.appendChild(item);
  });
}

async function uploadImages(files) {
  for (const file of files) {
    const form = new FormData();
    form.append("file", file);
    const response = await fetch("/api/assets", { method: "POST", body: form });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      $("editorError").textContent = `图片上传失败：${payload.detail || response.status}`;
      continue;
    }
    const asset = await response.json();
    state.editor.images.push({
      asset_id: asset.id,
      url: asset.url,
      role: "示意图",
      caption: "",
    });
  }
  paintEditorImages();
}

function collectRecord() {
  const images = state.editor.images.map((image) => {
    const item = { role: image.role };
    if (image.asset_id) item.asset_id = image.asset_id;
    else if (image.file) item.file = image.file;
    if (image.caption) item.caption = image.caption;
    return item;
  });
  const selectedCodes = [...document.querySelectorAll("#fKnowledgeList input:checked")].map(
    (input) => input.value,
  );
  const record = {
    schema_version: "1.0.0",
    content: $("fContent").value,
    answer: $("fAnswer").value,
    difficulty: Number($("fDifficulty").value),
    question_type: $("fType").value,
    knowledge_points: selectedCodes.map((code) => state.codePath[code]).filter(Boolean),
    source: $("fSource").value,
  };
  if ($("fAnalysis").value.trim()) record.analysis = $("fAnalysis").value;
  if ($("fSourceRef").value.trim()) record.source_ref = $("fSourceRef").value.trim();
  const options = readOptions();
  if (options.length) record.options = options;
  if (images.length) record.images = images;
  return record;
}

async function saveEditor() {
  const record = collectRecord();
  $("editorError").textContent = "";
  const editingId = state.editor.id;
  try {
    if (editingId) {
      await api(`/api/questions/${editingId}`, { method: "PUT", body: JSON.stringify(record) });
    } else {
      await api("/api/questions", { method: "POST", body: JSON.stringify(record) });
    }
    $("editor").close();
    loadInfo();
    loadQuestions();
    refreshAvailability();
  } catch (error) {
    $("editorError").textContent = `保存失败：${error.message}`;
  }
}

/* ---------------- 学情分析 ---------------- */
const assessmentState = { current: null };

async function loadAssessmentPracticeOptions() {
  const select = $("asPractice");
  const data = await api("/api/practices?limit=50");
  select.innerHTML = "";
  if (!data.items.length) {
    select.innerHTML = '<option value="">（先保存一份练习）</option>';
    $("asUploadBtn").disabled = true;
    return;
  }
  data.items.forEach((practice) => {
    const option = document.createElement("option");
    option.value = practice.id;
    option.textContent = `${practice.title}（${practice.item_count} 题）`;
    select.appendChild(option);
  });
  $("asUploadBtn").disabled = false;
}

async function uploadAssessment() {
  const practiceId = $("asPractice").value;
  const files = [...($("asFile").files || [])];
  if (!practiceId) { $("asHint").textContent = "先选一份练习"; return; }
  if (!files.length) { $("asHint").textContent = "请选择批阅结果文件"; return; }
  const form = new FormData();
  form.append("practice_id", practiceId);
  form.append("title", $("asTitle").value);
  form.append("class_name", $("asClass").value);
  form.append("file", files[0]);
  $("asUploadBtn").disabled = true;
  $("asHint").textContent = "导入中…";
  $("asResult").textContent = "";
  try {
    const response = await fetch("/api/assessments", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    $("asResult").textContent = `已导入：${data.student_count} 名学生 / ${data.item_count} 条记录`;
    $("asHint").textContent = "";
    $("asFile").value = "";
    await loadAssessments();
    await openAssessment(data.id);
  } catch (error) {
    $("asResult").textContent = `导入失败：${error.message}`;
    $("asHint").textContent = "";
  } finally {
    $("asUploadBtn").disabled = false;
  }
}

function renderAnalytics(data) {
  assessmentState.current = data;
  const summary = data.summary;
  $("asSummary").innerHTML =
    `<strong>${escapeHtml(data.assessment.title)}</strong>${data.assessment.class_name ? " · " + escapeHtml(data.assessment.class_name) : ""}<br>` +
    `学生 ${summary.students} 人 · 记录 ${summary.records} 条 · 整体正确率 <strong>${Math.round(summary.overall_rate * 100)}%</strong>` +
    (data.weak_codes.length ? ` · 薄弱知识点 ${data.weak_codes.length} 个` : " · 没有明显薄弱点");

  const box = $("asKnowledge");
  box.innerHTML = "";
  if (!data.knowledge.length) {
    box.innerHTML = '<div class="hint">这份练习没有知识点标注，无法按知识点诊断。</div>';
  }
  data.knowledge.forEach((item) => {
    const row = document.createElement("div");
    row.className = "item";
    const percent = Math.round(item.correct_rate * 100);
    row.innerHTML = `<div class="grow">
        <div class="meta">${item.weak ? '<span class="status-pill draft">薄弱</span>' : '<span class="status-pill published">掌握</span>'} · ${item.attempts} 次作答</div>
        <div>${escapeHtml(item.path)}</div>
        <div class="rate"><div class="rate-track"><span style="width:${percent}%"></span></div><em>${percent}%</em></div>
      </div>`;
    box.appendChild(row);
  });

  $("asGenerateBtn").disabled = !data.weak_codes.length;
  $("asAiBtn").disabled = false;
  $("asAi").textContent = "";
}

async function openAssessment(id) {
  try {
    const data = await api(`/api/assessments/${id}/analysis`);
    renderAnalytics(data);
    activateWorkspace("analytics");
    document.querySelector("#analyticsPanel").open = true;
  } catch (error) {
    $("asSummary").textContent = `读取失败：${error.message}`;
  }
}

async function generateFromAssessment() {
  const current = assessmentState.current;
  if (!current) return;
  $("asGenerateBtn").disabled = true;
  try {
    const record = await api(`/api/assessments/${current.assessment.id}/practice`, {
      method: "POST",
      body: JSON.stringify({ count: Number($("asCount").value) || 6, only_weak: true, exclude_mastered: true }),
    });
    renderSavedPractice(record);
    loadPractices();
    $("asResult").textContent = `已生成强化练习：${record.title}（${record.item_count} 题）`;
    $("result").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    $("asResult").textContent = `出题失败：${error.message}`;
  } finally {
    $("asGenerateBtn").disabled = false;
  }
}

async function runAiDiagnosis() {
  const current = assessmentState.current;
  if (!current) return;
  $("asAiBtn").disabled = true;
  $("asAi").textContent = "生成中…";
  try {
    const data = await api(`/api/assessments/${current.assessment.id}/analysis/ai`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    $("asAi").textContent = `${data.text}\n\n（解析器：${data.provider}）`;
  } catch (error) {
    $("asAi").textContent = error.message;
  } finally {
    $("asAiBtn").disabled = false;
  }
}

async function loadAssessments() {
  try {
    const data = await api("/api/assessments?limit=20");
    const box = $("asList");
    if (!data.items.length) {
      box.innerHTML = '<div class="hint">还没有学情记录。</div>';
      return;
    }
    box.innerHTML = "";
    data.items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "item";
      const info = document.createElement("div");
      info.className = "grow";
      info.innerHTML = `<div class="meta">${(item.created_at || "").slice(0, 16).replace("T", " ")} · ${item.student_count} 人 · ${item.item_count} 条</div>
        <div>${escapeHtml(item.title)}${item.class_name ? " · " + escapeHtml(item.class_name) : ""}</div>`;
      const ops = document.createElement("div");
      ops.className = "ops";
      ops.append(
        makeButton("打开", () => openAssessment(item.id)),
        makeButton("删除", async () => {
          if (!window.confirm("删除这条学情记录？")) return;
          await api(`/api/assessments/${item.id}`, { method: "DELETE" });
          loadAssessments();
        }),
      );
      row.append(info, ops);
      box.appendChild(row);
    });
  } catch (error) {
    $("asList").innerHTML = `<div class="hint">学情记录加载失败：${escapeHtml(error.message)}</div>`;
  }
}

/* ---------------- 自动导入（多模态 AI / zip） ---------------- */
async function loadAiStatus() {
  try {
    const data = await api("/api/multimodal/status");
    $("aiImportBtn").disabled = !data.configured;
    $("aiHint").textContent = data.configured
      ? `已配置：${data.model || "多模态模型"}`
      : (data.hint || "尚未配置多模态接口");
  } catch (error) {
    $("aiHint").textContent = `接口状态读取失败：${error.message}`;
    $("aiImportBtn").disabled = true;
  }
}

async function aiImport() {
  const files = [...($("aiFile").files || [])];
  if (!files.length) { $("aiHint").textContent = "请选择材料文件"; return; }
  const form = new FormData();
  form.append("file", files[0]);
  form.append("auto_import", "true");
  $("aiImportBtn").disabled = true;
  $("aiHint").textContent = "交给 AI 解析中，可能需要几十秒…";
  $("aiResult").textContent = "";
  try {
    const response = await fetch("/api/multimodal/extract", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    const lines = [
      `接口：${data.provider}`,
      `拆出 ${data.counts.extracted} 题，入库 ${data.counts.imported}，重复 ${data.counts.duplicates}，不合法 ${data.counts.invalid}`,
    ];
    (data.warnings || []).forEach((warning) => lines.push(`注意：${warning}`));
    (data.invalid || []).forEach((item) => lines.push(`第 ${item.index} 题被拒：${(item.errors || []).slice(0, 2).join("；")}`));
    $("aiResult").textContent = lines.join("\n");
    $("aiFile").value = "";
    loadInfo(); loadQuestions(); loadImports();
  } catch (error) {
    $("aiResult").textContent = `解析失败：${error.message}`;
  } finally {
    $("aiImportBtn").disabled = false;
  }
}

async function zipImport() {
  const files = [...($("zipFile").files || [])];
  if (!files.length) { $("zipHint").textContent = "请选择 zip 文件"; return; }
  const form = new FormData();
  form.append("file", files[0]);
  $("zipBtn").disabled = true;
  $("zipHint").textContent = "导入中…";
  $("zipResult").textContent = "";
  try {
    const response = await fetch("/api/import/zip", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail));
    const lines = [
      `清单：${data.manifest}`,
      `共 ${data.counts.total} 题，入库 ${data.counts.imported}，重复 ${data.counts.duplicates}，不合法 ${data.counts.invalid}，图片 ${data.counts.images_saved} 张`,
    ];
    (data.missing_images || []).forEach((name) => lines.push(`缺图：${name}`));
    (data.invalid || []).forEach((item) => lines.push(`第 ${item.index} 题被拒：${(item.errors || []).slice(0, 2).join("；")}`));
    $("zipResult").textContent = lines.join("\n");
    $("zipHint").textContent = "";
    $("zipFile").value = "";
    loadInfo(); loadQuestions(); loadImports();
  } catch (error) {
    $("zipResult").textContent = `导入失败：${error.message}`;
    $("zipHint").textContent = "";
  } finally {
    $("zipBtn").disabled = false;
  }
}

async function loadImports() {
  try {
    const data = await api("/api/imports?limit=10");
    const box = $("importList");
    if (!data.items.length) {
      box.innerHTML = '<div class="hint">还没有导入记录。</div>';
      return;
    }
    box.innerHTML = "";
    data.items.forEach((batch) => {
      const row = document.createElement("div");
      row.className = "item";
      const counts = batch.counts || {};
      const kind = batch.kind === "zip" ? "zip 打包" : batch.provider || "解析";
      row.innerHTML = `<div class="grow"><div class="meta">${kind} · ${(batch.created_at || "").slice(0, 16).replace("T", " ")}</div>
        <div>${escapeHtml(batch.filename || "（未记录文件名）")}</div>
        <div class="meta">入库 ${counts.imported ?? 0} · 重复 ${counts.duplicates ?? 0} · 不合法 ${counts.invalid ?? 0}${batch.note ? " · " + escapeHtml(batch.note) : ""}</div></div>`;
      box.appendChild(row);
    });
  } catch (error) {
    $("importList").innerHTML = `<div class="hint">导入记录加载失败：${escapeHtml(error.message)}</div>`;
  }
}

/* ---------------- 课件 / 导学案 ---------------- */
const CW_KINDS = ["课件", "导学案", "教案", "素材"];

let cwSectionIndex = {};   // section_code -> { name, unit, volume_label, version_name }

async function loadCoursewareOptions() {
  const kindSelect = $("cwKind");
  const filterKind = $("cwFilterKind");
  kindSelect.innerHTML = "";
  filterKind.innerHTML = '<option value="">全部类型</option>';
  CW_KINDS.forEach((kind) => {
    const option = document.createElement("option");
    option.value = kind;
    option.textContent = kind;
    kindSelect.appendChild(option);
    filterKind.appendChild(option.cloneNode(true));
  });

  if (!state.versions.length) {
    state.versions = (await api("/api/catalog/versions")).versions;
  }
  const versionSelect = $("cwVersion");
  versionSelect.innerHTML = "";
  state.versions.forEach((version) => {
    const option = document.createElement("option");
    option.value = version.code;
    option.textContent = version.name;
    versionSelect.appendChild(option);
  });
  versionSelect.onchange = () => cwSelectVersion(versionSelect.value);
  $("cwVolume").onchange = () => cwLoadTree($("cwVolume").value);

  if (state.versions.length) {
    versionSelect.value = state.versions[0].code;
    const first = state.versions[0].volumes[0];
    if (first) {
      await cwFillVolumeOptions(state.versions[0].code);
      await cwLoadTree(first.code);
      const firstSection = document.querySelector(".cw-section");
      if (firstSection) cwSelectSection(firstSection.dataset.code);
    }
  }
  await cwRefreshCounts();
}

async function cwFillVolumeOptions(versionCode) {
  const version = state.versions.find((item) => item.code === versionCode);
  const select = $("cwVolume");
  select.innerHTML = "";
  if (!version) return;
  version.volumes.forEach((volume) => {
    const option = document.createElement("option");
    option.value = volume.code;
    option.textContent = volume.name;
    select.appendChild(option);
  });
}

async function cwSelectVersion(versionCode) {
  await cwFillVolumeOptions(versionCode);
  const volumeCode = $("cwVolume").value;
  if (volumeCode) await cwLoadTree(volumeCode);
}

async function cwLoadTree(volumeCode) {
  const tree = $("cwTree");
  cwSectionIndex = {};
  tree.innerHTML = '<div class="hint">加载中…</div>';
  if (!volumeCode) return;
  try {
    const volume = await api(`/api/catalog/volumes/${volumeCode}`);
    tree.innerHTML = "";
    volume.units.forEach((unit) => {
      const heading = document.createElement("div");
      heading.className = "cw-unit";
      heading.textContent = unit.name;
      tree.appendChild(heading);
      unit.sections.forEach((section) => {
        cwSectionIndex[section.code] = {
          name: section.name,
          unit: unit.name,
          volume_name: volume.name,
          version_name: volume.version?.name || "",
        };
        const row = document.createElement("div");
        row.className = "cw-section-row";
        const select = document.createElement("button");
        select.type = "button";
        select.className = "cw-section";
        select.dataset.code = section.code;
        select.innerHTML = `<span class="cw-section-name">${escapeHtml(section.name)}</span>` +
          `<span class="cw-count" data-code="${section.code}">0</span>`;
        select.onclick = () => cwSelectSection(section.code);
        const add = document.createElement("button");
        add.type = "button";
        add.className = "cw-section-add";
        add.dataset.code = section.code;
        add.title = `在此节上传课件：${section.name}`;
        add.textContent = "+";
        add.onclick = () => cwSelectSection(section.code, { focusUpload: true });
        row.append(select, add);
        tree.appendChild(row);
      });
    });
    if (!tree.children.length) tree.innerHTML = '<div class="hint">该册次没有可挂载的节。</div>';
    const current = $("cwSection").value;
    if (current && cwSectionIndex[current]) cwSelectSection(current);
  } catch (error) {
    tree.innerHTML = `<div class="hint">目录加载失败：${escapeHtml(error.message)}</div>`;
  }
}

function cwSelectSection(sectionCode, options = {}) {
  const info = cwSectionIndex[sectionCode];
  if (!info) return;
  $("cwSection").value = sectionCode;
  $("cwOnlySection").checked = true;
  document.querySelectorAll(".cw-section").forEach((button) => {
    button.classList.toggle("active", button.dataset.code === sectionCode);
  });
  const trail = [info.version_name, info.volume_name, info.unit, info.name].filter(Boolean);
  $("cwBreadcrumb").textContent = trail.join(" / ");
  $("cwTarget").textContent = `当前挂载：${trail.join(" / ")}`;
  loadCoursewares();
  if (options.focusUpload) {
    $("cwUploadCard").scrollIntoView({ behavior: "smooth", block: "center" });
    $("cwTitle").focus();
  }
}

async function cwRefreshCounts() {
  try {
    const data = await api("/api/coursewares?status=active&limit=200");
    const counts = {};
    data.items.forEach((item) => {
      if (item.section_code) counts[item.section_code] = (counts[item.section_code] || 0) + 1;
    });
    document.querySelectorAll(".cw-count").forEach((node) => {
      node.textContent = String(counts[node.dataset.code] || 0);
    });
  } catch (_) { /* 计数失败不影响浏览 */ }
}

async function syncCoursewareToSection(sectionCode) {
  if (!state.versions.length) return;
  try {
    const section = await api(`/api/catalog/sections/${sectionCode}`);
    const version = state.versions.find((item) =>
      item.volumes.some((volume) => volume.code === section.volume_code),
    );
    if (!version) return;
    $("cwVersion").value = version.code;
    await cwFillVolumeOptions(version.code);
    $("cwVolume").value = section.volume_code;
    await cwLoadTree(section.volume_code);
    cwSelectSection(sectionCode);
  } catch (_) { /* 同步失败不影响主流程 */ }
}

async function uploadCourseware() {
  const title = $("cwTitle").value.trim();
  const files = [...($("cwFiles").files || [])];
  $("cwResult").textContent = "";
  if (!title) { $("cwHint").textContent = "请填写标题"; return; }
  if (!files.length) { $("cwHint").textContent = "请选择文件"; return; }
  const form = new FormData();
  form.append("title", title);
  form.append("kind", $("cwKind").value);
  form.append("section_code", $("cwSection").value);
  form.append("tags", $("cwTags").value);
  form.append("note", $("cwNote").value);
  files.forEach((file) => form.append("files", file));

  $("cwUploadBtn").disabled = true;
  $("cwHint").textContent = "上传中…";
  try {
    const response = await fetch("/api/coursewares", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || response.statusText);
    $("cwResult").textContent = `已上传：${data.title}（${data.file_count} 个文件）`;
    $("cwHint").textContent = "";
    $("cwTitle").value = "";
    $("cwTags").value = "";
    $("cwNote").value = "";
    $("cwFiles").value = "";
    loadCoursewares();
    cwRefreshCounts();
    loadInfo();
  } catch (error) {
    $("cwResult").textContent = `上传失败：${error.message}`;
    $("cwHint").textContent = "";
  } finally {
    $("cwUploadBtn").disabled = false;
  }
}

async function loadCoursewares() {
  const params = new URLSearchParams();
  const kind = $("cwFilterKind").value;
  const query = $("cwQuery").value.trim();
  if (kind) params.set("kind", kind);
  if (query) params.set("q", query);
  if ($("cwOnlySection").checked) {
    const sectionCode = $("cwSection").value || state.sectionCode || "";
    if (sectionCode) params.set("section_code", sectionCode);
  }
  params.set("limit", "100");
  try {
    const data = await api(`/api/coursewares?${params.toString()}`);
    const box = $("cwList");
    if (!data.items.length) {
      box.innerHTML = '<div class="hint">还没有课件。选择教材节并上传，或取消「只看当前节」查看全部。</div>';
      return;
    }
    box.innerHTML = "";
    data.items.forEach((item) => box.appendChild(coursewareRow(item)));
  } catch (error) {
    $("cwList").innerHTML = `<div class="hint">加载失败：${escapeHtml(error.message)}</div>`;
  }
}

function coursewareRow(item) {
  const row = document.createElement("div");
  row.className = "item";
  const info = document.createElement("div");
  info.className = "grow";
  const where = item.section_name
    ? `${escapeHtml(item.volume_label)} · ${escapeHtml(item.section_name)}`
    : "未挂载到具体节";
  const fileLinks = item.files
    .map(
      (file, index) =>
        `<a href="/api/coursewares/${item.id}/files/${index}" target="_blank">预览 ${escapeHtml(file.name)}</a>
         <a href="/api/coursewares/${item.id}/files/${index}?download=true">下载</a>`,
    )
    .join("　");
  info.innerHTML = `<div class="meta"><span class="badge">${escapeHtml(item.kind)}</span> · ${where} · ${item.file_count} 个文件 · ${(item.created_at || "").slice(0, 10)}</div>
    <div>${escapeHtml(item.title)}</div>
    <div class="meta">${fileLinks}</div>`;
  const ops = document.createElement("div");
  ops.className = "ops";
  if (item.section_code) {
    ops.appendChild(makeButton("该节练习", () => focusSection(item.section_code)));
  }
  ops.appendChild(makeButton("删除", () => removeCourseware(item)));
  row.append(info, ops);
  return row;
}

async function removeCourseware(item) {
  if (!window.confirm(`删除课件「${item.title}」？（磁盘文件会保留）`)) return;
  try {
    await api(`/api/coursewares/${item.id}`, { method: "DELETE" });
    loadCoursewares();
    cwRefreshCounts();
    loadInfo();
  } catch (error) {
    $("cwList").innerHTML = `<div class="hint">删除失败：${escapeHtml(error.message)}</div>`;
  }
}

async function focusSection(sectionCode) {
  try {
    const section = await api(`/api/catalog/sections/${sectionCode}`);
    const version = state.versions.find((item) =>
      item.volumes.some((volume) => volume.code === section.volume_code),
    );
    if (version) {
      $("versionSelect").value = version.code;
      fillVolumes(version.code);
      await new Promise((resolve) => setTimeout(resolve, 80));
      $("volumeSelect").value = section.volume_code;
      await loadVolume(section.volume_code);
      const node = document.querySelector(`.section-item[data-code="${sectionCode}"]`);
      if (node) selectSection(sectionCode, node);
    }
    state.sectionCode = sectionCode;
    state.mode = "curriculum";
    refreshAvailability();
    $("result").scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    $("result").innerHTML = `<div class="notice">定位失败：${escapeHtml(error.message)}</div>`;
  }
}

/* ---------------- 初始化 ---------------- */
document.querySelectorAll(".tab").forEach((tab) => {
  tab.onclick = () => {
    document.querySelectorAll(".tab").forEach((node) => node.classList.remove("active"));
    tab.classList.add("active");
    state.mode = tab.dataset.mode;
    $("pane-curriculum").classList.toggle("hidden", state.mode !== "curriculum");
    $("pane-knowledge").classList.toggle("hidden", state.mode !== "knowledge");
    refreshAvailability();
  };
});

$("knowledgeSearch").oninput = (event) => filterKnowledge(event.target.value);
$("generateBtn").onclick = generate;
$("savePracticeBtn").onclick = savePractice;
$("cwUploadBtn").onclick = uploadCourseware;
$("aiImportBtn").onclick = aiImport;
$("asUploadBtn").onclick = uploadAssessment;
$("asGenerateBtn").onclick = generateFromAssessment;
$("asAiBtn").onclick = runAiDiagnosis;
$("zipBtn").onclick = zipImport;
$("cwRefreshBtn").onclick = loadCoursewares;
$("cwFilterKind").onchange = loadCoursewares;
$("cwOnlySection").onchange = loadCoursewares;
$("cwQuery").onkeydown = (event) => { if (event.key === "Enter") loadCoursewares(); };
$("printBtn").onclick = () => window.print();
$("importBtn").onclick = doImport;
$("publishBtn").onclick = doPublishAll;
$("searchBtn").onclick = loadQuestions;
$("resetBtn").onclick = () => {
  ["fQuery", "filterType", "filterKnowledge", "filterDifficultyMin", "filterDifficultyMax", "filterStatus", "filterSource"].forEach(
    (id) => { $(id).value = ""; },
  );
  loadQuestions();
};
$("fQuery").onkeydown = (event) => {
  if (event.key === "Enter") loadQuestions();
};
$("bulkApproveBtn").onclick = () => doBulk("approve");
$("bulkPublishBtn").onclick = () => doBulk("publish");
$("detailClose").onclick = () => $("detail").close();
$("importFile").onchange = async (event) => {
  const file = event.target.files?.[0];
  if (file) $("importText").value = await file.text();
};
$("newQuestionBtn").onclick = () => openEditor(null);
$("editorClose").onclick = () => $("editor").close();
$("saveQuestion").onclick = saveEditor;
$("addOption").onclick = () => addOptionRow("", "");
$("fImages").onchange = async (event) => {
  const files = [...(event.target.files || [])];
  if (files.length) await uploadImages(files);
  event.target.value = "";
};
$("fType").onchange = () => {
  const type = $("fType").value;
  const noOptions = type !== "单项选择";
  $("optionsBox").style.display = noOptions ? "none" : "";
};

let started = false;
function startApp() {
  if (started) return;
  started = true;
  loadInfo();
  loadContractEnums().catch(() => {});
  loadVersions().catch((error) => { $("status").textContent = `目录加载失败：${error.message}`; });
  loadKnowledgeTree().catch(() => {});
  loadQuestions().catch(() => {});
  loadPractices().catch(() => {});
  loadCoursewareOptions().then(() => loadCoursewares()).catch(() => {});
  loadAiStatus().catch(() => {});
  loadAssessmentPracticeOptions().catch(() => {});
  loadAssessments().catch(() => {});
  loadImports().catch(() => {});
}

initTheme();
initWorkspaceNav();
if (!initGate()) startApp();
