/* Only aggregate the visible list. No record, title, ID or user text crosses this boundary. */
(() => {
  "use strict";
  function summarize({tasks, workflows}) {
    const counts = {total:tasks.length, active:0, queued:0, review:0, failed:0, done:0, workflows};
    for (const task of tasks) {
      if (task.status === "queued") counts.queued++;
      if (task.status === "running" || task.status === "packaging") counts.active++;
      if (task.status === "failed") counts.failed++;
      if (task.status === "done") {
        counts.done++;
        if (task.acceptance === "pending") counts.review++;
      }
    }
    return counts;
  }

  window.createBriefing = ({api, signedOut, snapshot}) => {
    const byId = id => document.getElementById(id);
    const button = byId("brief-open"), panel = byId("brief-body");
    const run = byId("brief-run"), output = byId("brief-output");
    const model = byId("model-name"), label = byId("brief-counts");
    const selector = byId("brief-model");
    let revision = 0, pending = null, ready = false, previous = "";
    function update() {
      const view = snapshot();
      const counts = view && summarize(view);
      const key = selector.value + "/" + JSON.stringify(counts);
      if (previous !== key) {
        pending?.abort();
        previous = key;
        revision++;
        output.textContent = "";
        output.className = "";
        label.textContent = !counts ? "等待看板同步" :
          "当前视图 · 计算任务 " + counts.total + "　待验收 " + counts.review +
          "　失败 " + counts.failed + "　工作流 " + counts.workflows;
      }
      selector.disabled = !!pending || !ready;
      run.disabled = !!pending || !ready || !counts;
      run.textContent = pending ? "生成中…" : output.textContent ? "重新生成" : "生成摘要";
      return counts;
    }
    async function connect() {
      ready = false;
      model.textContent = "Codex";
      try {
        const info = await api("GET", "/api/web-model");
        ready = info.available === true;
        const choices = info.models || [info.model];
        selector.textContent = "";
        for (const id of choices) selector.append(new Option(id, id));
        selector.value = info.model;
        selector.hidden = !ready || choices.length < 2;
        model.textContent = "Codex · " + info.model + (ready ? "" : " · 未安装");
      } catch (error) {
        if (error.name === "AbortError") return;
        if (error.status === 401) return signedOut("登录已过期，请重新登录");
        model.textContent = "Codex · 暂不可用";
      }
      update();
    }
    selector.onchange = () => {
      model.textContent = "Codex · " + selector.value;
      update();
    };
    function reset() {
      revision++;
      pending?.abort();
      pending = null;
      ready = false;
      previous = "";
      model.textContent = "Codex";
      selector.hidden = true;
      selector.textContent = "";
      label.textContent = output.textContent = "";
      panel.hidden = true;
      button.setAttribute("aria-expanded", "false");
      button.textContent = "查看摘要";
      run.disabled = true;
      panel.removeAttribute("aria-busy");
    }
    button.onclick = () => {
      panel.hidden = !panel.hidden;
      button.setAttribute("aria-expanded",String(!panel.hidden));
      button.textContent = panel.hidden ? "查看摘要" : "收起摘要";
      if (!panel.hidden) {
        update();
        if (!ready) connect();
      }
    };
    run.onclick = async () => {
      const counts = update();
      if (!counts || !ready || pending) return;
      const current = revision;
      const request = new AbortController();
      pending = request;
      panel.setAttribute("aria-busy","true");
      output.textContent = "";
      output.className = "";
      update();
      try {
        const data = await api("POST", "/api/web-model/summary?model=" + encodeURIComponent(selector.value),
          {counts}, request.signal);
        if (current === revision) output.textContent = data.summary;
      } catch (error) {
        if (error.name === "AbortError") return;
        if (error.status === 401) return signedOut("登录已过期，请重新登录");
        if (current === revision) {
          output.className = "is-error";
          output.textContent = error.message || "摘要生成失败，请重试。";
        }
      } finally {
        if (pending === request) {
          pending = null;
          panel.removeAttribute("aria-busy");
          update();
        }
      }
    };
    return {connect, update, reset};
  };
})();
