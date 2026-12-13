/* Both entry points use the same credentials form. Each owns its API and token store. */
"use strict";
window.bindAccess = ({login, setToken, boot}) => {
  const byId = id => document.getElementById(id);
  const dialog = byId("login"), error = byId("login-error"), submit = byId("login-btn");
  const username = byId("l-user"), password = byId("l-pass"), toggle = byId("password-toggle");

  function reveal(visible) {
    password.type = visible ? "text" : "password";
    toggle.textContent = visible ? "隐藏密码" : "显示密码";
    toggle.setAttribute("aria-pressed", String(visible));
  }
  function message(text) {
    error.textContent = text || "";
    error.hidden = !text;
  }
  function show(text) {
    password.value = "";
    reveal(false);
    message(text === "请登录" || text === "已退出" ? "" : text);
    if (!dialog.open) dialog.showModal();
    username.focus();
  }

  toggle.onclick = () => reveal(password.type !== "text");
  dialog.addEventListener("cancel", event => event.preventDefault());
  byId("login-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    submit.textContent = "登录中…";
    message("");
    try {
      const result = await login({username: username.value.trim(), password: password.value});
      if (!result?.token) throw new Error("未收到登录凭据，请重试。");
      setToken(result.token);
      password.value = "";
      reveal(false);
      dialog.close();
      await boot();
    } catch (err) {
      if (err.name === "AbortError") return;
      message(err.message || "登录失败，请重试。");
      if (dialog.open) password.focus();
    } finally {
      submit.disabled = false;
      submit.textContent = "登录";
    }
  });
  return {show};
};
