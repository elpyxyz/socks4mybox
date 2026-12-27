import { useEffect, useState } from "react";
import { buttonClasses } from "../components/Button";
import { PAGE_CARD, PageHead, Tray } from "../components/layout";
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
    <main className="mx-auto flex min-h-dvh max-w-[104rem] flex-col px-(--edge) py-10 max-sm:pt-6">
      <PageHead
        mark={<img className="size-16 flex-none max-sm:size-14" src="/icon.svg" alt="" />}
        title="Site map"
        note={map?.note}
        actions={
          <a className={buttonClasses({ look: "quiet" })} href="#overview">
            Back to the web UI
          </a>
        }
      />
      <Tray>
        <ErrorText>{error}</ErrorText>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-10 sm:gap-2">
          {map?.pages.map(({ name, about, holds, calls }) => (
            <article key={name} className={PAGE_CARD}>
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
      </Tray>
    </main>
  );
}
