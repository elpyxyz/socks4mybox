// The site map page. Everything it shows comes from sitemap.xml, so a page
// that changes is written down in one place only.

const $ = (selector, root = document) => root.querySelector(selector);

/** The text of a child element, with its line breaks and spacing tidied. */
function text(element, name) {
  const child = element.querySelector(name);
  return child ? child.textContent.trim().replace(/\s+/g, " ") : "";
}

function element(name, className, words) {
  const made = document.createElement(name);
  if (className) made.className = className;
  if (words !== undefined) made.textContent = words;
  return made;
}

function card(page) {
  const article = element("article");
  article.append(element("h3", "", page.getAttribute("name") ?? ""));
  const about = text(page, "about");
  if (about) article.append(element("p", "muted", about));
  const holds = [...page.querySelectorAll("holds > item")];
  if (holds.length) {
    const list = element("ul");
    for (const item of holds)
      list.append(element("li", "", item.textContent.trim()));
    article.append(list);
  }
  const calls = [...page.querySelectorAll("calls > call")];
  if (calls.length) {
    const list = element("ul", "calls");
    for (const call of calls) {
      const line = element("li");
      line.append(
        element(
          "code",
          "",
          `${call.getAttribute("method")} ${call.getAttribute("path")}`,
        ),
      );
      list.append(line);
    }
    article.append(list);
  }
  return article;
}

async function show() {
  let map;
  try {
    const answer = await fetch("sitemap.xml", { cache: "no-cache" });
    if (!answer.ok) throw new Error(`sitemap.xml: ${answer.status}`);
    map = new DOMParser().parseFromString(await answer.text(), "text/xml");
    if (map.querySelector("parsererror"))
      throw new Error("sitemap.xml is not valid XML");
  } catch (problem) {
    $(".error").textContent =
      `The site map could not be read. ${problem.message}`;
    return;
  }
  $("#note").textContent = text(map.documentElement, "note");
  $("#sitemap").append(
    ...[...map.querySelectorAll("sitemap > page")].map(card),
  );
}

show();
