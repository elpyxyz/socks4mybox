// The names in .env, in the order they are shown.
const DOCKER = {
  SOCKS_BIND: "Proxy listens on",
  SOCKS_PORT: "Proxy port",
  UDP_PORTS: "UDP ports",
  UI_BIND: "Web UI listens on",
  UI_PORT: "Web UI port",
};

/** The settings page; `tools` are the functions of app.js it uses. */
export function setUpSettings({ $, api, act, toast, element, onSubmit, whileBusy }) {
  const form = $("#proxy-settings");
  const restartForm = $("#restart-form");
  const passwordForm = $("#password-form");
  let answer; // what the proxy said last
  let filled; // what the form held after it was filled in or saved
  let restartFilled; // the same for the domain and memory
  let latest = 0; // counts the requests for the settings
  let timer;

  /** What the form holds, in the shape of `answer.settings`. */
  function read() {
    const parse = (value, field) => {
      if (Array.isArray(value)) return field.value.split(/[\s,]+/).filter(Boolean);
      return typeof value === "number" ? field.valueAsNumber : field.value.trim();
    };
    return Object.fromEntries(
      Object.entries(answer.settings).map(([name, value]) => [name, parse(value, form.elements[name])]),
    );
  }

  function fill(settings) {
    for (const [name, value] of Object.entries(settings)) {
      form.elements[name].value = Array.isArray(value) ? value.join("\n") : value;
    }
    $(".error", form).textContent = "";
  }

  const unsaved = () => filled !== undefined && JSON.stringify(read()) !== filled;

  function showDocker(docker) {
    const names = Object.keys(DOCKER).filter((name) => name in docker);
    $("#docker").hidden = !names.length;
    $("#docker dl").replaceChildren(
      ...names.map((name) =>
        element(
          "div",
          {},
          element("dt", {}, element("span", { textContent: DOCKER[name] }), element("code", { textContent: name })),
          element("dd", { textContent: docker[name] || "none", className: docker[name] ? "" : "muted" }),
        ),
      ),
    );
  }

  const readRestart = () => ({
    domain: restartForm.elements.domain.value.trim(),
    memory: restartForm.elements.memory.valueAsNumber,
  });

  /** Where to log in after a restart that changes the domain, or null. */
  function newAddress(domain, docker) {
    if (domain === (docker.UI_DOMAIN ?? "")) return null;
    if (!domain) return `http://localhost:${docker.UI_PORT || 8088} on the proxy’s machine`;
    const url = `https://${domain}`;
    return element("a", { href: url, textContent: url });
  }

  /** The domain and memory, or what is happening to the last change of them. */
  function showRestart({ restart, docker, memory }) {
    $("#restart").hidden = !restart;
    if (!restart) return;
    const { request, watched, error } = restart;
    restartForm.hidden = !!request;
    $("#waiting").hidden = !request;
    if (request) {
      const byItself = request.applying || watched;
      const chosen = `${request.domain || "no domain"} and ${request.memory} MB`;
      const address = newAddress(request.domain, docker);
      const login = address ? ["Then log in at ", address, "."] : ["Log in again when it is done."];
      const text = element(
        "p",
        {},
        ...(byItself
          ? [`Restarting with ${chosen}. `, ...login]
          : [
              `Waiting to restart with ${chosen}. `,
              ...(address ? ["After that, log in at ", address, ". "] : []),
              `On the proxy’s machine, run this in the folder with compose.yaml:`,
            ]),
      );
      // Only if it differs, or screen readers say it every time.
      if ($("#waiting-text").textContent !== text.textContent)
        $("#waiting-text").replaceChildren(...text.childNodes);
      $("#waiting .command").hidden = byItself;
      $("#cancel-restart").hidden = byItself;
      restartFilled = undefined;
      timer = setTimeout(load, 2000);
      return;
    }
    if (restartFilled !== undefined && JSON.stringify(readRestart()) !== restartFilled) return;
    restartForm.elements.domain.value = docker.UI_DOMAIN ?? "";
    restartForm.elements.memory.value = memory;
    restartFilled = JSON.stringify(readRestart());
    $(".error", restartForm).textContent = error;
  }

  /** Get the settings, but leave the form alone if somebody is changing it. */
  async function load() {
    clearTimeout(timer);
    const mine = ++latest;
    try {
      const settings = await api("settings");
      if (mine !== latest) return;
      answer = settings;
    } catch (error) {
      // If the login has ended, the page says so itself.
      if (mine !== latest || error.status === 401) return;
      if (!answer) $(".error", form).textContent = "Could not load the settings. Trying again.";
      timer = setTimeout(load, 3000);
      return;
    }
    $("#most").textContent = `${answer.most_connections} is the most the proxy has memory for.`;
    for (const field of form.querySelectorAll("[name^=connections]")) field.max = answer.most_connections;
    showDocker(answer.docker);
    showRestart(answer);
    form.inert = false;
    if (unsaved()) return;
    fill(answer.settings);
    filled = JSON.stringify(read());
  }

  /** Forget what was typed, when nobody is logged in any more. */
  function clear() {
    clearTimeout(timer);
    latest += 1;
    answer = filled = restartFilled = undefined;
    form.inert = true;
    $("#export .error").textContent = "";
    for (const each of [form, restartForm, passwordForm]) {
      each.reset();
      $(".error", each).textContent = "";
    }
  }

  onSubmit(form, async () => {
    const saved = read();
    const error = await act("settings/save", saved);
    if (!error) {
      if (answer) {
        filled = JSON.stringify(saved);
        await load();
      }
      toast("Saved the settings");
    }
    return error;
  });

  $("#defaults").addEventListener("click", () => {
    fill(answer.defaults);
    toast(unsaved() ? "Filled in the defaults. Save to use them." : "These are the defaults already.");
  });

  onSubmit(restartForm, async () => {
    const error = await act("restart", readRestart());
    if (!error && answer) await load();
    return error;
  });

  $("#cancel-restart").addEventListener("click", async () => {
    const error = await act("restart/cancel", {});
    if (answer) await load();
    toast(error || "Cancelled the restart");
  });

  /** Download what the proxy exports; return the error text to show, if any. */
  async function download(what) {
    try {
      const response = await fetch(`/api/export/${what}`);
      // If the login has ended, the page says so itself.
      if (response.status === 401) return "";
      if (!response.ok) {
        const answer = await response.json().catch(() => ({}));
        return answer.error ?? "The proxy is not answering. Try again.";
      }
      const day = new Date().toLocaleDateString("sv"); // as in 2026-12-24
      const link = element("a", {
        href: URL.createObjectURL(await response.blob()),
        download: `socks4mybox-${what}-${day}.${what === "database" ? "db" : "csv"}`,
      });
      link.click();
      // Not at once, as some browsers only start reading it later.
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      return "";
    } catch {
      return "Could not reach the web UI. Try again.";
    }
  }

  $("#export ul").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    $("#export .error").textContent = "";
    $("#export .error").textContent = await whileBusy(button, () => download(button.dataset.export));
  });

  onSubmit(passwordForm, async ({ current, new: chosen, again }) => {
    if (chosen.value !== again.value) {
      again.select();
      return "The two new passwords are not the same.";
    }
    const error = await act("password", { current: current.value, new: chosen.value });
    if (!error) {
      passwordForm.reset();
      toast("Changed the web UI’s password");
    }
    return error;
  });

  return { load, clear };
}
