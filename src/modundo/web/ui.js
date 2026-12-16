// Общие помощники интерфейса. Токен приходит в адресе окна и отправляется с каждым запросом.
const token = new URLSearchParams(location.search).get("t") ?? "";

export async function api(name, body = {}) {
  const response = await fetch(`/api/${name}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Token": token },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error ?? "Error");
  return data;
}

// Два языка: английский по умолчанию, русский по переключателю.
// STRINGS = { en: { key: "Text {n}" }, ru: { key: "Текст {n}" } }
export async function createI18n(STRINGS) {
  let lang = (await api("lang").catch(() => ({ lang: "en" }))).lang;
  const t = (key, vars = {}) =>
    (STRINGS[lang]?.[key] ?? STRINGS.en[key] ?? key).replace(/\{(\w+)\}/g, (all, name) => vars[name] ?? all);
  const switcher = (onChange) =>
    el("div", { class: "lang", role: "group", "aria-label": "Language" },
      ["en", "ru"].map((code) =>
        el("button", {
          class: code === lang ? "on" : "",
          onclick: async (event) => {
            lang = (await api("lang", { set: code })).lang;
            document.documentElement.lang = lang;
            for (const node of event.target.parentNode.children) node.classList.toggle("on", node === event.target);
            onChange(lang);
          },
        }, code.toUpperCase())));
  document.documentElement.lang = lang;
  return { t, switcher, get lang() { return lang; } };
}

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (value !== false && value != null) node.setAttribute(key, value === true ? "" : value);
  }
  // Строки добавляются как текст, чужие имена файлов не превращаются в разметку.
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
}

export function toast(message, bad = false) {
  const node = el("div", { class: bad ? "toast bad" : "toast", role: "status" }, message);
  document.body.append(node);
  setTimeout(() => node.remove(), 4000);
}

export function confirmDialog(title, text, ok = "OK", cancel = "Cancel") {
  return new Promise((resolve) => {
    const close = (value) => { overlay.remove(); resolve(value); };
    const overlay = el("div", { class: "overlay" },
      el("div", { class: "dialog", role: "dialog", "aria-modal": "true" },
        el("h2", {}, title),
        el("p", {}, text),
        el("div", { class: "row" },
          el("button", { class: "btn ghost", onclick: () => close(false) }, cancel),
          el("button", { class: "btn primary", onclick: () => close(true) }, ok))));
    document.body.append(overlay);
  });
}

// Пока окно открыто, сервер получает сигнал. Без сигнала программа сама завершается.
setInterval(() => api("ping").catch(() => {}), 2000);
