import { api, confirmDialog, createI18n, el, toast } from "./ui.js";
import { STRINGS } from "./strings.js";

let i18n;
let data = { games: [], selected: null, changes: [], counts: null, history: [], snapshot_total_bytes: 0 };
let selectedGameId = null;
let filterKind = "all";
let selectedPaths = new Set();
let activeJob = false;

const t = (key, vars = {}) => i18n.t(key, vars);
const locale = () => (i18n.lang === "ru" ? "ru-RU" : "en-US");

function errorText(code) {
  const raw = String(code ?? "");
  const key = `err_${raw}`;
  if (STRINGS[i18n.lang]?.[key] || STRINGS.en?.[key]) return t(key);
  return raw ? `${t("error_generic")}: ${raw}` : t("error_generic");
}

async function call(name, body = {}) {
  try {
    return await api(name, body);
  } catch (error) {
    throw new Error(errorText(error.message));
  }
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  const units = ["B", "KB", "MB", "GB", "TB"];
  let number = value;
  let unit = 0;
  while (number >= 1024 && unit < units.length - 1) {
    number /= 1024;
    unit += 1;
  }
  const formatted = new Intl.NumberFormat(locale(), { maximumFractionDigits: number >= 100 || unit === 0 ? 0 : 1 }).format(number);
  return `${formatted} ${units[unit]}`;
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function snapshotDateFromId(snapshotId) {
  const match = String(snapshotId ?? "").match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})/);
  if (!match) return null;
  return new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5]), Number(match[6])));
}

function displayPath(path) {
  return String(path ?? "").replaceAll("/", "\\");
}

function promoBox() {
  return el("div", { class: "promo" },
    el("small", {}, t("promo_more")),
    el("a", { href: "https://modvault.space", target: "_blank", rel: "noopener" },
      el("b", {}, "ModVault"),
      el("span", {}, t("promo_modvault"))),
    el("a", { href: "https://vault3d.app", target: "_blank", rel: "noopener" },
      el("b", {}, "Vault 3D"),
      el("span", {}, t("promo_vault3d"))));
}

function gameBadge(game) {
  const status = game.status || {};
  if (status.kind === "no_snapshot") return el("span", { class: "badge" }, t("no_snapshot"));
  if (status.kind === "clean") return el("span", { class: "badge ok" }, t("clean"));
  if (status.kind === "changes") return el("span", { class: "badge warn" }, String(status.changes ?? 0));
  return el("span", { class: "badge" }, t("snapshot_at", { date: "" }).trim());
}

function sidebar() {
  const list = el("div", { class: "side-list" });
  for (const game of data.games) {
    const selected = String(game.id) === String(selectedGameId ?? data.selected?.id);
    list.append(el("button", {
      class: selected ? "nav on" : "nav",
      onclick: async () => {
        selectedGameId = String(game.id);
        filterKind = "all";
        await reload();
      },
    }, el("span", {}, game.name), gameBadge(game)));
  }

  const children = [
    el("div", { class: "brand" }, el("i", {}, "M"), el("span", { class: "brand-name" }, "mod-undo")),
    el("div", { class: "side-title" }, t("games")),
    list,
    el("button", { class: "btn side-add", onclick: addGame }, t("add_game")),
    i18n.switcher(() => render()),
    promoBox(),
  ];
  return el("aside", { class: "side" }, children);
}

async function addGame() {
  try {
    const result = await call("pick_game_folder", { title: t("pick_game_title") });
    if (result.state) {
      data = result.state;
      selectedGameId = String(data.selected?.id ?? selectedGameId ?? "");
      resetSelection();
      render();
    }
  } catch (error) {
    toast(error.message, true);
  }
}

async function reload() {
  try {
    data = await call("state", { game_id: selectedGameId });
    if (data.selected?.id) selectedGameId = String(data.selected.id);
    if (!selectedPaths.size) resetSelection();
    render();
  } catch (error) {
    toast(error.message, true);
    render();
  }
}

function resetSelection() {
  selectedPaths = new Set((data.changes ?? []).map((change) => change.path));
}

function showProgressOverlay(titleKey) {
  const bar = el("i", { style: "width:5%" });
  const text = el("div", { class: "progress-path" }, "");
  const overlay = el("div", { class: "overlay" },
    el("div", { class: "dialog progress-box", role: "dialog", "aria-modal": "true" },
      el("h2", {}, t(titleKey)),
      el("div", { class: "progress" }, bar),
      text));
  document.body.append(overlay);
  return {
    overlay,
    update(job) {
      const percent = job.total > 0 ? Math.round((job.current / job.total) * 100) : 0;
      bar.classList.toggle("indeterminate", !(job.total > 0));
      if (job.total > 0) bar.style.width = `${Math.max(3, percent)}%`;
      text.textContent = job.path ? `${job.current} / ${job.total} · ${displayPath(job.path)}` : `${job.current}`;
    },
    close() {
      overlay.remove();
    },
  };
}

async function pollJob(job, titleKey, onPhase) {
  activeJob = true;
  renderFooterStateOnly();
  const progress = showProgressOverlay(titleKey);
  try {
    let current = job;
    for (;;) {
      if (current.phase === "confirm" && onPhase) {
        const action = await onPhase(current);
        if (action === "confirm") {
          current = await call("confirm_snapshot", { job_id: current.id });
          progress.update(current);
          continue;
        }
        progress.close();
        return current;
      }
      progress.update(current);
      if (current.phase === "done" || current.phase === "error") break;
      await new Promise((resolve) => setTimeout(resolve, 350));
      current = await call("job_status", { job_id: current.id });
    }
    return current;
  } finally {
    progress.close();
    activeJob = false;
  }
}

function renderFooterStateOnly() {
  render();
}

async function snapshotFlow(gameId) {
  try {
    let job = await call("prepare_snapshot", { game_id: gameId });
    job = await pollJob(job, "progress_snapshot", async (confirmJob) => {
      if (confirmJob.required_bytes > confirmJob.free_bytes) {
        await confirmDialog(t("snapshot_confirm_title"), t("snapshot_no_space"), t("close"), t("cancel"));
        return "cancel";
      }
      const ok = await confirmDialog(
        t("snapshot_confirm_title"),
        t("snapshot_confirm_text", {
          files: new Intl.NumberFormat(locale()).format(confirmJob.file_count),
          need: formatBytes(confirmJob.required_bytes),
          free: formatBytes(confirmJob.free_bytes),
        }),
        t("copy_files"),
        t("cancel"),
      );
      return ok ? "confirm" : "cancel";
    });
    if (job.phase === "done") {
      toast(t("snapshot_done"));
      selectedPaths = new Set();
      await reload();
    } else if (job.phase === "error") {
      toast(errorText(job.error), true);
      await reload();
    }
  } catch (error) {
    toast(error.message, true);
  }
}

async function checkFlow(gameId) {
  try {
    const job = await pollJob(await call("check_game", { game_id: gameId }), "progress_check");
    if (job.phase === "done") {
      toast(t("check_done"));
      resetSelection();
    } else {
      toast(errorText(job.error), true);
    }
    await reload();
  } catch (error) {
    toast(error.message, true);
  }
}

async function restoreFlow() {
  const game = data.selected;
  if (!game) return;
  const chosen = (data.changes ?? []).filter((change) => selectedPaths.has(change.path));
  if (!chosen.length) {
    toast(errorText("nothing_selected"), true);
    return;
  }
  const ok = await confirmDialog(
    t("confirm_restore_title"),
    t("confirm_restore_text", { files: chosen.length }),
    t("restore_original"),
    t("cancel"),
  );
  if (!ok) return;
  try {
    const job = await pollJob(await call("restore", { game_id: game.id, paths: chosen.map((c) => c.path) }), "progress_restore");
    if (job.phase === "done") {
      const result = job.result || {};
      toast(t("restore_done", { restored: result.restored ?? 0, errors: (result.errors ?? []).length }));
    } else if (job.phase === "error") {
      toast(errorText(job.error), true);
    }
    await reload();
  } catch (error) {
    toast(error.message, true);
    await reload();
  }
}

async function undoFlow(restoreId) {
  const game = data.selected;
  if (!game) return;
  try {
    const job = await pollJob(await call("undo_restore", { game_id: game.id, restore_id: restoreId }), "progress_undo");
    if (job.phase === "done") {
      const result = job.result || {};
      toast(t("undo_done", { restored: result.restored ?? 0, errors: (result.errors ?? []).length }));
    } else if (job.phase === "error") {
      toast(errorText(job.error), true);
    }
    await reload();
  } catch (error) {
    toast(error.message, true);
    await reload();
  }
}

function header(game) {
  const snapshotDate = snapshotDateFromId(game.latest_snapshot_id);
  const subtitle = game.latest_snapshot_id
    ? `${game.path}. ${t("snapshot_at", { date: snapshotDate ? formatDate(snapshotDate) : "" })}`
    : game.path;
  const actions = [
    el("button", {
      class: "btn ghost",
      onclick: async () => {
        try {
          await call("open_folder", { path: game.path });
        } catch (error) {
          toast(error.message, true);
        }
      },
    }, t("open_folder")),
  ];
  if (!game.latest_snapshot_id) {
    actions.push(el("button", { class: "btn primary", onclick: () => snapshotFlow(game.id), disabled: activeJob ? "" : null }, t("take_snapshot")));
  } else {
    actions.push(
      el("button", { class: "btn ghost", onclick: () => snapshotFlow(game.id), disabled: activeJob ? "" : null }, t("take_new_snapshot")),
      el("button", { class: "btn", onclick: () => checkFlow(game.id), disabled: activeJob ? "" : null }, t("check_again")),
    );
  }
  return el("header", { class: "head" },
    el("div", {}, el("h1", {}, game.name), el("p", {}, subtitle)),
    el("div", { class: "row" }, actions));
}

function statsRow() {
  const counts = data.counts ?? { added: 0, changed: 0, removed: 0 };
  return el("div", { class: "stats" },
    el("div", { class: "stat" }, el("b", { style: "color:var(--success)" }, String(counts.added ?? 0)), el("span", {}, t("stat_added"))),
    el("div", { class: "stat" }, el("b", { style: "color:var(--accent)" }, String(counts.changed ?? 0)), el("span", {}, t("stat_changed"))),
    el("div", { class: "stat" }, el("b", { style: "color:var(--error)" }, String(counts.removed ?? 0)), el("span", {}, t("stat_removed"))),
    el("div", { class: "stat" }, el("b", {}, formatBytes(data.snapshot_total_bytes ?? 0)), el("span", {}, t("stat_total_size"))));
}

function changesCard() {
  const counts = data.counts ?? { added: 0, changed: 0, removed: 0 };
  const filters = [
    ["all", t("filter_all"), (data.changes ?? []).length],
    ["added", t("filter_added"), counts.added ?? 0],
    ["changed", t("filter_changed"), counts.changed ?? 0],
    ["removed", t("filter_removed"), counts.removed ?? 0],
  ].map(([kind, label, count]) => el("button", {
    class: filterKind === kind ? "chip-btn on" : "chip-btn",
    "aria-pressed": filterKind === kind ? "true" : "false",
    onclick: () => {
      filterKind = kind;
      render();
    },
  }, `${label} · ${count}`));

  const visible = (data.changes ?? []).filter((change) => filterKind === "all" || change.kind === filterKind);
  const allCheckbox = el("input", {
    type: "checkbox",
    "aria-label": t("all_files"),
    onchange: (event) => {
      if (event.target.checked) visible.forEach((change) => selectedPaths.add(change.path));
      else visible.forEach((change) => selectedPaths.delete(change.path));
      render();
    },
  });
  const allSelected = visible.length > 0 && visible.every((change) => selectedPaths.has(change.path));
  if (allSelected) allCheckbox.checked = true;
  if (visible.some((change) => selectedPaths.has(change.path)) && !allSelected) allCheckbox.indeterminate = true;

  const bodyRows = visible.map((change) => {
    const checkbox = el("input", {
      type: "checkbox",
      onchange: (event) => {
        if (event.target.checked) selectedPaths.add(change.path);
        else selectedPaths.delete(change.path);
        renderFooterOnly();
      },
    });
    if (selectedPaths.has(change.path)) checkbox.checked = true;
    const badgeClass = change.kind === "added" ? "badge ok kind-added" : change.kind === "changed" ? "badge warn kind-changed" : "badge bad kind-removed";
    return el("tr", {},
      el("td", {}, checkbox),
      el("td", { class: "path-cell" }, displayPath(change.path)),
      el("td", {}, el("span", { class: badgeClass }, t(`change_${change.kind}`))),
      el("td", { class: "num" }, formatBytes(change.size)));
  });

  const table = el("table", { class: "table" },
    el("thead", {}, el("tr", {},
      el("th", { style: "width:34px" }, allCheckbox),
      el("th", {}, t("col_file")),
      el("th", {}, t("col_change")),
      el("th", { class: "num" }, t("col_size")))),
    el("tbody", {}, bodyRows));
  return el("section", { class: "card" },
    el("div", { class: "chips" }, filters),
    el("div", { class: "table-wrap" }, table));
}

function renderFooterOnly() {
  const footer = document.querySelector(".foot");
  if (footer) footer.replaceWith(mainFooter());
}

function historyCard() {
  const rows = (data.history ?? []).map((entry) => {
    const meta = `${t("restored_count", { n: entry.restored ?? 0 })} · ${t("moved_count", { n: entry.removed_count ?? 0 })}`;
    const children = [
      el("div", { class: "history-main" },
        el("div", { class: "history-date" }, formatDate(entry.started_at)),
        el("div", { class: "history-meta" }, entry.undone ? `${meta} · ${t("undone")}` : meta)),
    ];
    if (!entry.undone && entry.action_count > 0) {
      children.push(el("button", { class: "btn", onclick: () => undoFlow(entry.restore_id), disabled: activeJob ? "" : null }, t("undo_restore")));
    }
    return el("div", { class: "history-row" }, children);
  });
  return el("section", { class: "card" },
    el("h2", {}, t("history")),
    rows.length ? rows : el("p", { class: "span-muted" }, t("history_empty")));
}

function mainFooter() {
  const changes = data.changes ?? [];
  const selectedCount = changes.filter((change) => selectedPaths.has(change.path)).length;
  const allSelected = changes.length > 0 && selectedCount === changes.length;
  const label = allSelected ? t("restore_original") : t("restore_selected", { n: selectedCount });
  const footCheckbox = el("input", { type: "checkbox", checked: "", disabled: "" });
  return el("footer", { class: "foot" },
    el("label", { class: "check" }, footCheckbox, el("span", {}, t("foot_note"))),
    el("button", {
      class: "btn primary big",
      disabled: !selectedCount || activeJob ? "" : null,
      onclick: restoreFlow,
    }, label));
}

function mainArea() {
  const game = data.selected;
  if (!data.games.length) {
    return el("main", { class: "main" },
      el("header", { class: "head" }, el("div", {}, el("h1", {}, t("app_name")))),
      el("div", { class: "content" },
        el("div", { class: "empty" },
          el("b", {}, t("no_games_title")),
          el("p", {}, t("no_games_text")),
          el("button", { class: "btn primary big", onclick: addGame }, t("add_game")))),
      el("footer", { class: "foot" }, el("span", {}, t("foot_note"))));
  }

  if (!game?.latest_snapshot_id) {
    return el("main", { class: "main" },
      header(game),
      el("div", { class: "content" },
        el("div", { class: "empty" },
          el("b", {}, t("no_snapshot_title")),
          el("p", {}, t("no_snapshot_text")),
          el("button", { class: "btn primary big", onclick: () => snapshotFlow(game.id), disabled: activeJob ? "" : null }, t("take_snapshot")))),
      el("footer", { class: "foot" }, el("span", {}, t("foot_note"))));
  }

  return el("main", { class: "main" },
    header(game),
    el("div", { class: "content" }, statsRow(), changesCard(), historyCard()),
    mainFooter());
}

function render() {
  document.title = t("app_name");
  const app = document.getElementById("app");
  app.replaceChildren(el("div", { class: "app" }, sidebar(), mainArea()));
}

i18n = await createI18n(STRINGS);
await reload();
