// The names in .env, in the order they are shown.
const DOCKER = {
  SOCKS_BIND: "Proxy listens on",
  SOCKS_PORT: "Proxy port",
  UDP_PORTS: "UDP ports",
  UI_BIND: "Web UI listens on",
  UI_PORT: "Web UI port",
  UI_DOMAIN: "Web UI domain",
};

/** The settings page; `tools` are the functions of app.js it uses. */
export function setUpSettings({ $, api, act, toast, element, onSubmit }) {
  const form = $("#proxy-settings");
  const passwordForm = $("#password-form");
  let answer; // what the proxy said last
  let filled; // what the form held after it was filled in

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

  function setLoading(loading) {
    form.ariaBusy = String(loading);
    form.inert = loading;
  }

  /** Get the settings, but leave the form alone if somebody is changing it. */
  async function load() {
    try {
      answer = await api("settings");
    } catch {
      // The page says so itself if the proxy is gone or the login has ended.
      return;
    }
    $("#most").textContent = `${answer.most_connections} is the most the proxy has memory for.`;
    for (const field of form.querySelectorAll("[type=number]")) field.max = answer.most_connections;
    showDocker(answer.docker);
    setLoading(false);
    if (unsaved()) return;
    fill(answer.settings);
    filled = JSON.stringify(read());
  }

  /** Forget what was typed, when nobody is logged in any more. */
  function clear() {
    filled = undefined;
    setLoading(true);
    form.reset();
    passwordForm.reset();
    for (const error of [$(".error", form), $(".error", passwordForm)]) error.textContent = "";
  }

  onSubmit(form, async () => {
    const error = await act("settings/save", read());
    if (!error) {
      filled = undefined;
      await load();
      toast("Saved the settings");
    }
    return error;
  });

  $("#defaults").addEventListener("click", () => {
    fill(answer.defaults);
    toast(unsaved() ? "Filled in the defaults. Save to use them." : "These are the defaults already.");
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
