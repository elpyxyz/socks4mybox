const $ = (selector, root = document) => root.querySelector(selector);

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
export function setUpSettings({ api, act, toast, element }) {
  const form = $("#proxy-settings");
  const passwordForm = $("#password-form");
  let answer; // what the proxy said last
  let filled; // what the form held after it was filled in

  function read() {
    const { private_network, block_networks, udp_address, connections_per_user, connections_in_total } = form.elements;
    return {
      private_network: private_network.value,
      block_networks: block_networks.value.split(/[\s,]+/).filter(Boolean),
      udp_address: udp_address.value.trim(),
      connections_per_user: connections_per_user.valueAsNumber,
      connections_in_total: connections_in_total.valueAsNumber,
    };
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

  /** Get the settings, but leave the form alone if somebody is changing it. */
  async function load() {
    try {
      answer = await api("settings");
    } catch {
      // The page says so itself if the proxy is gone or the login has ended.
      return;
    }
    $("#most").textContent = answer.most_connections;
    for (const name of ["connections_per_user", "connections_in_total"]) {
      form.elements[name].max = answer.most_connections;
    }
    showDocker(answer.docker);
    if (unsaved()) return;
    fill(answer.settings);
    filled = JSON.stringify(read());
  }

  /** Forget what was typed, when nobody is logged in any more. */
  function clear() {
    filled = undefined;
    form.reset();
    passwordForm.reset();
    for (const error of [$(".error", form), $(".error", passwordForm)]) error.textContent = "";
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("[data-submit]", form);
    button.disabled = true;
    const error = await act("settings/save", read());
    if (!error) {
      filled = undefined;
      await load();
      toast("Saved the settings");
    }
    button.disabled = false;
    $(".error", form).textContent = error;
  });

  $("#defaults").addEventListener("click", () => {
    if (!answer) return;
    fill(answer.defaults);
    toast(unsaved() ? "Filled in the defaults. Save to use them." : "These are the defaults already.");
  });

  passwordForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const { current, new: chosen, again } = passwordForm.elements;
    const problem = $(".error", passwordForm);
    if (chosen.value !== again.value) {
      problem.textContent = "The two new passwords are not the same.";
      again.select();
      return;
    }
    const button = $("[data-submit]", passwordForm);
    button.disabled = true;
    const error = await act("password", { current: current.value, new: chosen.value });
    button.disabled = false;
    problem.textContent = error;
    if (error) return;
    passwordForm.reset();
    toast("Changed the web UI’s password");
  });

  return { load, clear };
}
