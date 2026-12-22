"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  search: null, filters: {}, current: null, sequence: 0,
  jobs: [], jobSignature: "", root: "", drafts: new Map(), expanded: new Set(),
};
const labels = {
  transferring: "转存中", transfer_pending: "核对网盘文件", transfer_unconfirmed: "转存待核实", transfer_failed: "转存失败",
  saved: "已转存 · 待下载", download_queued: "下载排队", downloading: "下载中",
  download_stopping: "正在停止", download_stopped: "已停止",
  verifying: "校验文件", done: "已完成", download_failed: "下载未完成",
};

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function button(text, className, action) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function message(id, value, error = false) {
  const node = $(id);
  node.textContent = value;
  node.classList.toggle("error", error);
}

function bytes(size) {
  if (size == null) return "大小未知";
  let index = 0;
  for (; size >= 1024 && index < 3; index += 1) size /= 1024;
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: index ? 1 : 0 }).format(size) + " " + ["B", "KB", "MB", "GB"][index];
}

async function api(path, body, { signal, onUpdate } = {}) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", signal, body: JSON.stringify(body),
    headers: {
      "Content-Type": "application/json", "X-NAS-Media": "1",
      Accept: onUpdate ? "application/x-ndjson" : "application/json",
    },
  });
  if (response.ok && onUpdate) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = "";
    let last;
    for (;;) {
      const { done, value } = await reader.read();
      if (done || signal.aborted) break;
      const lines = (pending + decoder.decode(value, { stream: true })).split("\n");
      pending = lines.pop();
      for (const line of lines) {
        last = JSON.parse(line);
        if (last.error) throw new Error(last.error);
        onUpdate(last);
      }
    }
    if (!last || last.checked !== last.total) throw new Error("分享检查中断，请重新搜索。");
    return last;
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || (response.status === 401 ? "页面登录已失效。" : "服务暂时不可用，请稍后重试。"));
    error.status = response.status;
    error.baiduCode = data.baidu_code;
    throw error;
  }
  return data;
}

function filterValues() {
  return {
    title: $("title").value.trim(),
    season: $("season").value ? Number($("season").value) : null,
    episode: $("episode").value ? Number($("episode").value) : null,
  };
}

function showResultCount() {
  const count = $("results").childElementCount;
  $("result-count").textContent = count ? count + " 条可用分享" : "";
}

function showCandidate(candidate) {
  const id = "share-" + candidate.id;
  if ($(id)) return;
  const row = element("article", "result-row");
  row.id = id;
  const details = element("div");
  details.append(
    element("strong", "", candidate.title),
    element("p", "quiet", candidate.source === "manual" ? "手动添加 · 百度网盘" : "爱盼 · 百度网盘"),
  );
  row.append(details, button("查看文件", "secondary", () => openCandidate(candidate)));
  if (candidate.source === "manual") $("results").prepend(row);
  else $("results").append(row);
  showResultCount();
}

function selectTab(tab) {
  const selected = tab === "tasks" ? "tasks" : "search";
  for (const name of ["search", "tasks"]) {
    $(name).hidden = name !== selected;
    $("tab-" + name).setAttribute("aria-selected", String(name === selected));
    $("tab-" + name).tabIndex = name === selected ? 0 : -1;
  }
}

function setTab(tab) {
  if (window.location.hash !== "#" + tab) window.history.replaceState(null, "", "#" + tab);
  selectTab(tab);
}

function resetBrowser() {
  state.current = null;
  state.sequence += 1;
}

function closeBrowser() {
  resetBrowser();
  if ($("browser").open) $("browser").close();
}

async function openCandidate(candidate) {
  state.current = { candidate, folders: [], selected: new Map(), decisions: new Map(), confirmed: new Map() };
  $("browser-title").textContent = candidate.title;
  $("browse-password").value = "";
  $("code-form").hidden = true;
  $("files").replaceChildren();
  $("pagination").hidden = true;
  showSelection();
  if (!$("browser").open) $("browser").showModal();
  await loadFiles();
}

function showBreadcrumbs(current) {
  const crumbs = $("breadcrumbs");
  $("parent-folder").hidden = current.folders.length === 0;
  crumbs.replaceChildren(button("分享目录", "link-button", () => navigate([])));
  current.folders.forEach((folder, index) => {
    crumbs.append(element("span", "", "/"));
    if (index === current.folders.length - 1) crumbs.append(element("span", "", folder.name));
    else crumbs.append(button(folder.name, "link-button", () => navigate(current.folders.slice(0, index + 1))));
  });
}

function navigate(folders) {
  if (!state.current) return;
  state.current.folders = folders;
  loadFiles();
}

async function loadFiles({ page = 1, scan = false, password } = {}) {
  const current = state.current;
  if (!current) return;
  const token = ++state.sequence;
  const folder = current.folders.at(-1);
  $("files").replaceChildren();
  $("pagination").hidden = true;
  $("scan").disabled = true;
  $("code-form").hidden = true;
  showBreadcrumbs(current);
  message("files-message", scan ? "正在查看子目录，可能需要片刻…" : "正在读取分享目录…");
  try {
    const result = await api("/api/candidates/" + current.candidate.id + "/files", {
      ...state.filters, folder_id: folder?.id ?? null, page, scan, ...(password ? { password } : {}),
    });
    if (token !== state.sequence) return;
    if (!folder && page === 1) {
      if (current.hidden) message("search-message", "");
      current.hidden = false;
      showCandidate(current.candidate);
    }
    for (const file of result.files) {
      if (file.edition) current.confirmed.set(file.id, file);
    }
    const editionCounts = new Map();
    for (const item of current.confirmed.values()) {
      editionCounts.set(item.edition, (editionCounts.get(item.edition) || 0) + 1);
    }
    for (const [id, value] of current.selected) {
      if (!current.decisions.has(id) && editionCounts.get(value.edition) > 1) current.selected.delete(id);
    }
    for (const file of result.files) {
      if (file.suggested && editionCounts.get(file.edition) === 1 && !current.decisions.has(file.id)) {
        current.selected.set(file.id, file);
      } else if (file.edition && editionCounts.get(file.edition) > 1 && file.kind === "match") {
        file.kind = "review";
      }
    }
    renderFiles(current, result.files);
    message("files-message", result.partial ? "部分目录尚未扫描，可逐层打开查看。"
      : !result.files.length ? "这个目录里没有可显示的文件。" : "");
    const pagination = $("pagination");
    pagination.replaceChildren();
    if (!scan && (page > 1 || result.more)) {
      if (page > 1) pagination.append(button("上一页", "secondary", () => loadFiles({ page: page - 1 })));
      pagination.append(element("span", "quiet", "第 " + page + " 页"));
      if (result.more) pagination.append(button("下一页", "secondary", () => loadFiles({ page: page + 1 })));
      pagination.hidden = false;
    }
    $("code-form").reset();
  } catch (error) {
    if (token !== state.sequence) return;
    if ((!folder && page === 1) || [13003, 13004].includes(error.baiduCode)) {
      current.hidden = true;
      $("share-" + current.candidate.id)?.remove();
      showResultCount();
      current.selected.clear();
      current.confirmed.clear();
      current.decisions.clear();
      if (!$("results").childElementCount) message("search-message", "暂无可打开的分享，请重新搜索或粘贴分享链接。");
    }
    message("files-message", error.message, true);
    if (error.baiduCode === 13003) $("code-form").hidden = false;
  } finally {
    if (token === state.sequence) {
      $("scan").disabled = false;
      showSelection();
    }
  }
}

function showSelection() {
  const files = Array.from(state.current?.selected.values() ?? []);
  const count = files.length;
  const total = files.reduce((sum, file) => sum + file.size, 0);
  $("selected-summary").textContent = count ? "已选 " + count + " 个文件 · " + bytes(total) : "请选择文件";
  $("transfer").textContent = count ? "转存所选 " + count + " 个" : "转存所选";
  $("transfer").disabled = count === 0 || count > 80 || Boolean(state.current?.sending);
  if (count > 80) $("selected-summary").textContent += " · 每次最多 80 个";
}

function renderFiles(current, files) {
  const container = $("files");
  container.replaceChildren();
  for (const [kind, label] of [["folder", "子目录"], ["match", "明确匹配"], ["review", "待确认"], ["other", "其他文件"]]) {
    const items = files.filter((item) => item.kind === kind);
    if (items.length === 0) continue;
    const group = element("details", "file-group");
    group.open = kind !== "other";
    group.append(element("summary", "", label + " · " + items.length));
    for (const file of items) {
      const entry = element(file.directory ? "div" : "label", "file-entry" + (file.directory ? " folder" : ""));
      const name = element("span");
      name.append(element("strong", "", file.name), element("span", "quiet", file.edition ? file.edition + " · " + file.path : file.path));
      if (file.directory) {
        entry.append(name, button("打开", "secondary", () => navigate([...current.folders, file])));
      } else {
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = current.selected.has(file.id);
        checkbox.disabled = file.size == null;
        checkbox.addEventListener("change", () => {
          current.decisions.set(file.id, checkbox.checked);
          if (checkbox.checked) current.selected.set(file.id, file);
          else current.selected.delete(file.id);
          showSelection();
        });
        entry.append(checkbox, name, element("span", "size", bytes(file.size)));
      }
      group.append(entry);
    }
    container.append(group);
  }
}

function updateJobs(jobs, root) {
  state.jobs = jobs;
  state.root = root || state.root;
  $("job-count").textContent = jobs.length ? jobs.length + " 个任务" : "";
  $("tab-task-count").hidden = jobs.length === 0;
  $("tab-task-count").textContent = String(jobs.length);
  message("jobs-message", jobs.length ? "" : "暂无任务。勾选文件并转存后，任务会出现在这里。");
  const signature = JSON.stringify(jobs);
  if (signature === state.jobSignature || $("jobs").contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
  state.jobSignature = signature;
  $("jobs").replaceChildren(...jobs.map(renderJob));
}

function renderJob(job) {
  const card = element("article", "job" + (job.state === "done" ? " finished" : ""));
  const head = element("div", "job-head");
  const failed = job.state.endsWith("_failed") || job.state === "transfer_unconfirmed";
  head.append(element("h3", "", job.title), element("span", "badge" + (failed ? " failed" : job.state === "done" ? " done" : ""), labels[job.state] || job.state));
  card.append(head, element("p", "note", job.message));
  if (job.can_recheck) {
    card.append(element("p", "quiet", "网盘目录 · " + job.cloud.replace(/^\/apps\//, "我的应用数据/")));
  }
  if (job.provider === "fnos") card.append(element("p", "quiet", "下载工具 · 飞牛百度网盘"));
  if (job.destination !== null) {
    const total = job.files.reduce((sum, file) => sum + file.size, 0);
    const received = job.files.reduce((sum, file) => sum + (file.received || 0), 0);
    const done = job.files.filter((file) => file.state === "done").length;
    const value = job.state === "done" ? 100 : total ? Math.min(99, Math.floor(received / total * 100)) : 0;
    const bar = document.createElement("progress");
    bar.max = 100;
    bar.value = value;
    bar.setAttribute("aria-label", job.title + " 下载进度");
    const caption = element("div", "progress-caption");
    caption.append(element("span", "", value + "% · " + bytes(received) + " / " + bytes(total)), element("span", "", done + " / " + job.files.length + " 个完成"));
    card.append(bar, caption, element("p", "note", job.save_path));
  }
  const fileList = element("details");
  fileList.open = failed || state.expanded.has(job.id);
  fileList.append(element("summary", "", "所选 " + job.files.length + " 个文件"));
  const items = element("ul");
  for (const file of job.files) {
    const item = element("li", "", file.name);
    if (typeof file.confirmed === "boolean") {
      item.append(element("span", "quiet", file.confirmed ? " · 已核对" : " · 待核对"));
    }
    if (file.error) item.append(element("p", "failure", file.error));
    items.append(item);
  }
  fileList.append(items);
  fileList.addEventListener("toggle", () => {
    if (fileList.open) state.expanded.add(job.id);
    else state.expanded.delete(job.id);
  });
  card.append(fileList);
  if (["saved", "download_failed", "download_stopped"].includes(job.state)) {
    const form = document.createElement("form");
    const label = element("label", "", "NAS 目标子目录");
    const input = document.createElement("input");
    input.value = state.drafts.get(job.id) ?? job.destination ?? job.suggested_destination ?? "";
    input.placeholder = "留空则保存到影视根目录";
    input.maxLength = 480;
    input.readOnly = job.state !== "saved";
    input.addEventListener("input", () => state.drafts.set(job.id, input.value));
    label.append(input);
    const submit = element("button", "primary", job.state === "download_failed" ? "重试未完成文件" : job.state === "download_stopped" ? "继续" : "下载到 NAS");
    submit.type = "submit";
    const error = element("p", "note failure");
    form.append(label, element("p", "quiet", state.root), submit, error);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      submit.disabled = true;
      error.textContent = "";
      try {
        await api("/api/jobs/" + job.id + "/download", { destination: input.value.trim() });
        await refreshJobs(true);
      } catch (problem) {
        error.textContent = problem.message;
      } finally {
        submit.disabled = false;
      }
    });
    card.append(form);
  }
  const actions = element("div", "job-actions");
  if (job.can_recheck) {
    actions.append(jobAction(job, "重新检查转存", "recheck"));
  }
  if (["download_queued", "downloading"].includes(job.state)) {
    actions.append(jobAction(job, "停止", "stop"));
  }
  if (["saved", "transfer_failed", "transfer_unconfirmed", "download_stopped", "download_failed", "done"].includes(job.state)) {
    actions.append(jobAction(job, "删除", "delete", "danger"));
  }
  if (actions.childElementCount) card.append(actions);
  return card;
}

function jobAction(job, label, action, className = "secondary") {
  const control = button(label, className, async () => {
    if (action === "delete" && !window.confirm("删除这条任务记录？已保存的文件会保留。")) return;
    control.disabled = true;
    try {
      await api("/api/jobs/" + job.id + "/" + action, {});
      await refreshJobs(true);
    } catch (error) {
      message("jobs-message", error.message, true);
    } finally {
      control.disabled = false;
    }
  });
  return control;
}

async function refreshJobs(fresh = false) {
  try {
    const data = await api("/api/jobs");
    if (fresh) state.jobSignature = "";
    updateJobs(data.jobs, data.root);
  } catch (error) {
    message("jobs-message", error.message, true);
  }
}

async function monitorJobs() {
  await refreshJobs();
  const active = state.jobs.some((job) => ["transferring", "transfer_pending", "download_queued", "downloading", "download_stopping", "verifying"].includes(job.state) && !job.can_recheck);
  window.setTimeout(monitorJobs, document.hidden ? 8000 : active ? 1400 : 4200);
}

function setAccount(connected) {
  $("account").classList.toggle("connected", Boolean(connected));
  $("account-text").textContent = connected ? "百度网盘已连接" : "连接百度网盘";
}

async function refreshAccount() {
  try {
    const account = await api("/api/account");
    setAccount(account.connected);
    $("authorize").hidden = account.connected;
    message("account-message", account.connected ? "当前授权可用于转存和下载。" : "尚未连接。");
  } catch (error) {
    message("account-message", error.message, true);
  }
}

async function authorize(confirmed) {
  const submit = confirmed ? $("authorize") : $("authorize-finish");
  submit.disabled = true;
  message("account-message", "正在检查授权…");
  try {
    const result = await api("/api/account", { confirmed });
    setAccount(result.connected);
    if (result.connected) {
      $("authorize").hidden = true;
      $("authorize-link").hidden = true;
      $("authorize-finish").hidden = true;
      message("account-message", "已连接，可以在本页操作。");
    } else if (result.authorization_url) {
      $("authorize").hidden = true;
      $("authorize-link").href = result.authorization_url;
      $("authorize-link").hidden = false;
      $("authorize-finish").hidden = false;
      message("account-message", "在百度授权页确认后，回到这里检查授权。");
    } else {
      $("authorize").hidden = false;
      message("account-message", "等待授权。若入口已失效，可以重新获取。");
    }
  } catch (error) {
    message("account-message", error.message, true);
  } finally {
    submit.disabled = false;
  }
}

function showFnOSStatus(status) {
  $("fnos-account").hidden = !status.enabled;
  $("fnos-authorize").hidden = status.authorized;
  if (status.authorized) {
    $("fnos-link").hidden = true;
    $("fnos-link").removeAttribute("href");
    $("fnos-code-form").reset();
    $("fnos-code-form").hidden = true;
    message("fnos-message", status.device_vip ? "已连接 · 飞牛设备会员权益有效" : "已连接 · 飞牛百度网盘");
  } else {
    message("fnos-message", status.message || "请在授权页允许百度网盘权限，并保持飞牛应用登录。");
  }
}

async function refreshFnOS() {
  try {
    showFnOSStatus(await api("/api/fnos"));
  } catch (error) {
    if (!$("fnos-account").hidden) message("fnos-message", error.message, true);
  }
}

async function beginFnOSAuthorization() {
  const control = $("fnos-authorize");
  control.disabled = true;
  try {
    const result = await api("/api/fnos/authorize", {});
    $("fnos-link").href = result.authorization_url;
    $("fnos-link").hidden = false;
    $("fnos-code-form").hidden = false;
    $("fnos-code-form").reset();
    message("fnos-message", "打开飞牛授权页，允许百度网盘权限，再将一次性授权码填入下方。");
  } catch (error) {
    message("fnos-message", error.message, true);
  } finally {
    control.disabled = false;
  }
}

async function finishFnOSAuthorization(event) {
  event.preventDefault();
  const submit = event.submitter || $("fnos-code-form").querySelector("button");
  submit.disabled = true;
  try {
    showFnOSStatus(await api("/api/fnos/complete", { code: $("fnos-code").value.trim() }));
  } catch (error) {
    message("fnos-message", error.message, true);
  } finally {
    $("fnos-code").value = "";
    submit.disabled = false;
  }
}

function beginSearch() {
  state.search?.abort();
  state.search = new AbortController();
  return state.search.signal;
}

$("search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const signal = beginSearch();
  state.filters = filterValues();
  $("results").replaceChildren();
  showResultCount();
  closeBrowser();
  message("search-message", "正在爱盼搜索百度网盘资源…");
  try {
    const result = await api("/api/search", state.filters, {
      signal,
      onUpdate({ candidate, checked, total }) {
        if (candidate) showCandidate(candidate);
        message("search-message", "正在检查分享 " + checked + " / " + total + "，只显示能打开的结果。");
      },
    });
    if (signal.aborted) return;
    const empty = !$("results").childElementCount;
    if (result.unconfirmed) {
      message("search-message", result.unconfirmed + " 条分享暂时无法验证，已隐藏。可稍后重新搜索。", empty);
    } else if (empty) {
      message("search-message", result.total ? "没有可打开的分享。可换个关键词，或粘贴带提取码的链接。"
        : "没有找到百度网盘结果。可换个节目名或季数再试。");
    } else {
      message("search-message", "");
    }
  } catch (error) {
    if (!signal.aborted) message("search-message", error.message, true);
  }
});

$("example").addEventListener("click", () => {
  $("title").value = "现在就出发";
  $("season").value = "4";
  $("episode").value = "7";
  $("title").focus();
});

$("paste-toggle").addEventListener("click", () => {
  const form = $("paste-form");
  form.hidden = !form.hidden;
  $("paste-toggle").setAttribute("aria-expanded", String(!form.hidden));
  if (!form.hidden) $("share").focus();
});

$("paste-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const signal = beginSearch();
  const submit = event.submitter;
  submit.disabled = true;
  try {
    state.filters = filterValues();
    const candidate = await api("/api/candidates", {
      ...state.filters, url: $("share").value, password: $("share-password").value,
    }, { signal });
    if (signal.aborted) return;
    closeBrowser();
    $("paste-form").reset();
    $("paste-form").hidden = true;
    $("paste-toggle").setAttribute("aria-expanded", "false");
    message("search-message", "");
    await openCandidate(candidate);
  } catch (error) {
    if (!signal.aborted) message("search-message", error.message, true);
  } finally {
    submit.disabled = false;
  }
});

$("close-browser").addEventListener("click", closeBrowser);
$("browser").addEventListener("close", () => {
  if (!$("browser").open) resetBrowser();
});
$("parent-folder").addEventListener("click", () => {
  if (state.current) navigate(state.current.folders.slice(0, -1));
});
for (const tab of ["search", "tasks"]) {
  const control = $("tab-" + tab);
  control.addEventListener("click", () => setTab(tab));
  control.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === "Home" ? "search" : event.key === "End" ? "tasks" : tab === "search" ? "tasks" : "search";
    setTab(next);
    $("tab-" + next).focus();
  });
}
window.addEventListener("hashchange", () => selectTab(window.location.hash.slice(1)));
selectTab(window.location.hash.slice(1));
$("scan").addEventListener("click", () => loadFiles({ scan: true }));
$("code-form").addEventListener("submit", (event) => {
  event.preventDefault();
  loadFiles({ password: $("browse-password").value });
});

$("transfer").addEventListener("click", async () => {
  const current = state.current;
  if (!current || current.sending || !current.selected.size) return;
  current.sending = true;
  showSelection();
  try {
    await api("/api/jobs", {
      ...state.filters, candidate: current.candidate.id, files: Array.from(current.selected.keys()),
    });
    closeBrowser();
    setTab("tasks");
    $("tab-tasks").focus();
    await refreshJobs(true);
  } catch (error) {
    message("files-message", error.message, true);
  } finally {
    current.sending = false;
    showSelection();
  }
});

$("account").addEventListener("click", () => {
  $("account-dialog").showModal();
  refreshAccount();
  refreshFnOS();
});
$("fnos-authorize").addEventListener("click", beginFnOSAuthorization);
$("fnos-code-form").addEventListener("submit", finishFnOSAuthorization);
$("account-dialog").addEventListener("close", () => { $("fnos-code").value = ""; });
$("authorize").addEventListener("click", () => authorize(true));
$("authorize-finish").addEventListener("click", () => authorize(false));
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshJobs(); });
refreshAccount();
monitorJobs();
