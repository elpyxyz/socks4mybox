const isLoopback = (host) => /^(127\.|\[?::1\]?$)/.test(host);

/** The settings page; `tools` are the functions of app.js it uses. */
export function setUpSettings(tools) {
  const { $, api, act, toast, element, onSubmit, whileBusy, setUpDialog, users } = tools;
  const liveForms = [$("#access-form"), $("#limits-form")];
  const restartForm = $("#restart-form");
  const passwordForm = $("#password-form");
  const confirmDialog = $("#confirm-dialog");
  const filled = new Map(); // what each form held after it was filled in or saved
  let answer; // what the proxy said last
  let latest = 0; // counts the requests for the settings
  let timer;

  /** What a form holds, with its values in the shape that `settings` has them. */
  function read(form, settings) {
    const parse = (value, field) => {
      if (Array.isArray(value)) return field.value.split(/[\s,]+/).filter(Boolean);
      return typeof value === "number" ? field.valueAsNumber : field.value.trim();
    };
    return Object.fromEntries(
      Object.entries(settings)
        .filter(([name]) => form.elements[name])
        .map(([name, value]) => [name, parse(value, form.elements[name])]),
    );
  }

  function fill(form, settings) {
    for (const [name, value] of Object.entries(settings)) {
      if (form.elements[name]) form.elements[name].value = Array.isArray(value) ? value.join("\n") : value;
    }
    $(".error", form).textContent = "";
  }

  const readLive = (form) => read(form, answer.settings);
  const readRestart = () => read(restartForm, answer.docker);
  const same = (one, other) => JSON.stringify(one) === JSON.stringify(other);
  const unsaved = (form, values) => filled.has(form) && !same(values, filled.get(form));

  /** Ask before doing something with consequences; without any, just do it. */
  let confirmed;
  async function confirmFirst(title, button, consequences, action) {
    if (!consequences.length) return action();
    confirmed = action;
    $("h2", confirmDialog).textContent = title;
    $("[data-submit]", confirmDialog).textContent = button;
    $("ul", confirmDialog).replaceChildren(
      ...consequences.map((parts) => element("li", {}, ...[parts].flat())),
    );
    $(".error", confirmDialog).textContent = "";
    confirmDialog.showModal();
    return "";
  }
  setUpDialog(confirmDialog, () => confirmed());

  /** Where the web UI is with these settings, as text or a link. */
  function address({ UI_DOMAIN, UI_BIND, UI_PORT }) {
    const link = (url) => element("a", { href: url, textContent: url });
    if (UI_DOMAIN) return [link(`https://${UI_DOMAIN}`)];
    if (isLoopback(UI_BIND)) return [`http://localhost:${UI_PORT} on the proxy’s machine`];
    if (!/^(0\.0\.0\.0|\[?::\]?)$/.test(UI_BIND)) return [link(`http://${UI_BIND}:${UI_PORT}`)];
    // The domain may no longer lead anywhere without its HTTPS.
    if (location.hostname === answer.docker.UI_DOMAIN) return [`http:// and the machine’s address, port ${UI_PORT}`];
    return [link(`http://${location.hostname}:${UI_PORT}`)];
  }
  const moves = (values) =>
    ["UI_DOMAIN", "UI_BIND", "UI_PORT"].some((name) => values[name] !== answer.docker[name]);

  /** What to know before restarting with these settings, one text or list each. */
  function consequences(values) {
    const now = answer.docker;
    const found = [];
    if (isLoopback(now.SOCKS_BIND) && !isLoopback(values.SOCKS_BIND)) {
      const open = answer.settings.anonymous === "anyone";
      const nobody = users() ? "" : " There is no user yet, so nobody can use it until you add one.";
      found.push(
        `Other machines can reach the proxy. ${
          open
            ? "It needs no login, so anyone who finds it can use it."
            : `Every program needs a login, also on this machine.${nobody}`
        }`,
      );
    } else if (!isLoopback(now.SOCKS_BIND) && isLoopback(values.SOCKS_BIND)) {
      found.push("Programs on other machines can no longer use the proxy.");
    }
    if (values.SOCKS_PORT !== now.SOCKS_PORT) {
      found.push(`Programs that use the proxy have to be set to port ${values.SOCKS_PORT}.`);
    }
    if (isLoopback(now.UI_BIND) && !isLoopback(values.UI_BIND)) {
      found.push(
        "Other machines can open this web UI over plain HTTP, where others on the network can read its password. With a domain it uses HTTPS.",
      );
    }
    if (values.UI_DOMAIN && values.UI_DOMAIN !== now.UI_DOMAIN) {
      found.push("Everyone can open the web UI’s login page, so it needs a long password.");
    }
    if (moves(values)) {
      found.push([
        "Log in again at ",
        ...address(values),
        ". If that does not open, change it back in the .env file on the machine and run ./deploy/run.sh there.",
      ]);
    }
    return found;
  }

  /** The form for what needs a restart, or what is happening to the last change. */
  function showRestart({ restart, docker }) {
    $("#restart").hidden = !restart;
    if (!restart) return;
    const { request, watched, error } = restart;
    restartForm.hidden = !!request;
    $("#waiting").hidden = !request;
    if (request) {
      const byItself = request.applying || watched;
      const values = { ...docker, ...request.values };
      const where = moves(values) ? ["Then log in at ", ...address(values), ". "] : ["Log in again when it is done. "];
      const text = element(
        "p",
        {},
        ...(byItself ? ["Restarting. "] : ["Waiting to restart. "]),
        ...where,
        ...(byItself ? [] : ["To start it, run this on the proxy’s machine, in the folder with compose.yaml:"]),
      );
      // Only if it differs, or screen readers say it every time.
      if ($("#waiting-text").textContent !== text.textContent)
        $("#waiting-text").replaceChildren(...text.childNodes);
      $("#waiting .command").hidden = byItself;
      $("#cancel-restart").hidden = byItself;
      filled.delete(restartForm);
      timer = setTimeout(load, 2000);
      return;
    }
    if (unsaved(restartForm, readRestart())) return;
    fill(restartForm, docker);
    filled.set(restartForm, readRestart());
    showRestartButton();
    $(".error", restartForm).textContent = error;
  }

  function showRestartButton() {
    const button = $("[data-submit]", restartForm);
    button.textContent = answer && unsaved(restartForm, readRestart()) ? "Save and restart" : "Restart";
  }
  restartForm.addEventListener("input", showRestartButton);

  /** Get the settings, but leave a form alone if somebody is changing it. */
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
      if (!answer) $(".error", liveForms[0]).textContent = "Could not load the settings. Trying again.";
      timer = setTimeout(load, 3000);
      return;
    }
    $("#most").textContent = `${answer.most_connections} is the most the proxy has memory for.`;
    $("#anonymous-now").textContent = answer.local
      ? ""
      : "Other machines can reach the proxy now, so “this machine only” lets nobody in without a login.";
    showRestart(answer);
    for (const form of liveForms) {
      for (const field of form.querySelectorAll("[name^=connections]")) field.max = answer.most_connections;
      form.inert = false;
      if (unsaved(form, readLive(form))) continue;
      fill(form, answer.settings);
      filled.set(form, readLive(form));
    }
  }

  /** Forget what was typed, when nobody is logged in any more. */
  function clear() {
    clearTimeout(timer);
    latest += 1;
    answer = undefined;
    filled.clear();
    confirmDialog.close();
    $("#export .error").textContent = "";
    for (const form of liveForms) form.inert = true;
    for (const each of [...liveForms, restartForm, passwordForm]) {
      each.reset();
      $(".error", each).textContent = "";
    }
  }

  for (const form of liveForms) {
    onSubmit(form, () => {
      const saved = readLive(form);
      const opens = saved.anonymous === "anyone" && answer.settings.anonymous !== "anyone";
      const warning = answer.local
        ? "Only this machine can reach the proxy now. If you open it to others later, they need no login either."
        : "Other machines can reach the proxy, so anyone who finds it can use your internet connection. What they do looks like it comes from you.";
      return confirmFirst("Let anyone in without a login?", "Let anyone in", opens ? [warning] : [], async () => {
        const error = await act("settings/save", saved);
        if (!error) {
          if (answer) {
            filled.set(form, saved);
            await load();
          }
          toast("Saved the settings");
        }
        return error;
      });
    });
    $("[data-defaults]", form).addEventListener("click", () => {
      fill(form, answer.defaults);
      toast(
        unsaved(form, readLive(form))
          ? "Filled in the defaults. Save to use them."
          : "These are the defaults already.",
      );
    });
  }

  onSubmit(restartForm, () => {
    const values = readRestart();
    return confirmFirst("Restart with these changes?", "Save and restart", consequences(values), async () => {
      const error = await act("restart", values);
      if (!error && answer) await load();
      return error;
    });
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
