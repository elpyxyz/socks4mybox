import { useEffect, useState } from "react";
import { buttonClasses } from "../components/Button";
import { HEADER, LOGO } from "../components/Header";
import { CARD } from "../components/layout";
import { ErrorText, Note } from "../components/text";

interface MappedPage {
  name: string;
  about: string;
  holds: string[];
  calls: string[];
}

interface SiteMap {
  note: string;
  pages: MappedPage[];
}

const words = (element: Element | null) =>
  element?.textContent.trim().replace(/\s+/g, " ") ?? "";

/** Everything the page shows comes from public/sitemap.xml, so that a page that changes is
    written down in one place only. */
async function load(): Promise<SiteMap> {
  const answer = await fetch("/sitemap.xml", { cache: "no-cache" });
  if (!answer.ok) throw new Error(`sitemap.xml: ${answer.status}`);
  const map = new DOMParser().parseFromString(await answer.text(), "text/xml");
  if (map.querySelector("parsererror")) throw new Error("sitemap.xml is not valid XML");
  return {
    note: words(map.querySelector("sitemap > note")),
    pages: [...map.querySelectorAll("sitemap > page")].map((page) => ({
      name: page.getAttribute("name") ?? "",
      about: words(page.querySelector("about")),
      holds: [...page.querySelectorAll("holds > item")].map(words),
      calls: [...page.querySelectorAll("calls > call")].map(
        (call) => `${call.getAttribute("method")} ${call.getAttribute("path")}`,
      ),
    })),
  };
}

/** Every page of the web UI. It needs no login. */
export function SiteMapPage() {
  const [map, setMap] = useState<SiteMap>();
  const [error, setError] = useState("");
  useEffect(() => {
    load().then(setMap, (problem: Error) =>
      setError(`The site map could not be read. ${problem.message}`),
    );
    const { title } = document;
    document.title = `Site map · ${title}`;
    return () => {
      document.title = title;
    };
  }, []);

  return (
    <>
      <header className={`${HEADER} flex-wrap`}>
        <img className={LOGO} src="/icon.svg" alt="" />
        <h1 className="min-w-0 grow text-[clamp(1.25rem,11vw-0.75rem,2.25rem)] leading-[1.15] font-bold tracking-[-0.01em]">
          Site map
        </h1>
        <a className={buttonClasses({ look: "quiet" })} href="#now">
          Back to the web UI
        </a>
        <Note className="flex-[1_0_100%]">{map?.note}</Note>
      </header>
      <main className="px-(--edge) pb-16">
        <ErrorText>{error}</ErrorText>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-4">
          {map?.pages.map(({ name, about, holds, calls }) => (
            <article key={name} className={CARD}>
              <h2 className="mb-1 font-semibold">{name}</h2>
              <Note className="mb-2">{about}</Note>
              <ul>
                {holds.map((item) => (
                  <li key={item} className="border-t border-border py-2">
                    {item}
                  </li>
                ))}
              </ul>
              <ul className="text-text-muted">
                {calls.map((call) => (
                  <li key={call} className="border-t border-border py-2">
                    <code>{call}</code>
                  </li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      </main>
    </>
  );
}
