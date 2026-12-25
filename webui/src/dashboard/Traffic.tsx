import { useState } from "react";
import { explain } from "../api";
import { Button } from "../components/Button";
import { Chart } from "../components/Chart";
import { Key } from "../components/DaysChart";
import { Dialog, dialogKey } from "../components/Dialog";
import { Icon } from "../components/Icon";
import { Card } from "../components/layout";
import { Note } from "../components/text";
import { useToast } from "../components/Toast";
import { bytes, clock, counted, rate } from "../format";
import { useBusy } from "../useBusy";
import { useProxy, useProxyStateNow } from "../useProxy";

const STITCH = 10; // the smallest width of one, in CSS pixels

/** What the proxy moved in each of the last seconds. */
export function Traffic({ onPhone }: { onPhone: boolean }) {
  const { offline } = useProxy();
  const { now, history, sent, received, opened } = useProxyStateNow();
  /** The second under the pointer, counted back from now. */
  const [pointed, setPointed] = useState<number | null>(null);

  const columns = history.map(([sent, received]) => ({ sent, received }));
  const fitting = (width: number) =>
    Math.max(1, Math.min(columns.length - 1, Math.floor(width / STITCH)));
  const back = Math.min(pointed ?? 0, columns.length - 1);
  const shown = columns.at(-1 - back) ?? { sent: 0, received: 0 };

  return (
    <Card icon="total" title="Traffic" action={<CheckConnection />} onPhone={onPhone}>
      <Chart
        data={(width) => {
          const seconds = fitting(width);
          return {
            columns: columns.slice(-seconds - 1),
            times: secondMarks(seconds),
            glideTo: now,
          };
        }}
        shape={() => 120}
        minHeight={170}
        amount={rate}
        faded={offline}
        onPoint={(across, width) => {
          const seconds = fitting(width);
          setPointed(
            across === null ? null : Math.max(0, seconds - 1 - Math.floor(across * seconds)),
          );
        }}
      />
      <div className="mt-5 flex flex-wrap items-end gap-x-12 gap-y-3 max-sm:gap-x-6">
        {(["received", "sent"] as const).map((way) => (
          <p key={way} className="min-w-44 max-sm:min-w-32">
            <span className="block leading-[1.3] text-text-muted">
              <Key of={way} />
              {way === "sent" ? "Sent" : "Received"}
              {pointed !== null && ` ${back} s ago`}
            </span>
            <strong className="text-new-number max-sm:text-new-number-phone">
              {pointed === null ? rate(shown[way]) : bytes(shown[way])}
            </strong>
          </p>
        ))}
        <Note className="flex-[1_1_18rem] text-right text-balance max-[900px]:basis-full max-[900px]:text-left">
          {bytes(sent + received)} in {counted(opened, "connection")} since the start.
        </Note>
      </div>
    </Card>
  );
}

/** Marks below the cloth every 10 or 30 seconds. */
function secondMarks(seconds: number) {
  const marks = [];
  for (let back = 0; back < seconds; back += seconds > 60 ? 30 : 10)
    marks.push({ at: 1 - (back + 0.5) / seconds, text: back ? `${back} s ago` : "Now" });
  return marks;
}

/** A button that asks the proxy for an answer now, and a dialog if none comes. */
function CheckConnection() {
  const { refresh, latest, offline } = useProxy();
  const { now } = useProxyStateNow();
  const toast = useToast();
  const [busy, run] = useBusy();
  const [problem, setProblem] = useState({ text: "", key: 0 });

  /** Returns the error text, or "". */
  async function check() {
    const error = await refresh();
    if (!latest()) return ""; // the login has ended, and that page says why
    if (error) return explain(error);
    toast("The proxy is answering");
    return "";
  }

  return (
    <>
      <Button
        look="quiet"
        busy={busy}
        onClick={() =>
          void run(async () => setProblem({ text: await check(), key: dialogKey() }))
        }
      >
        <Icon name="refresh" />
        Check connection
      </Button>
      {problem.text && (
        <Dialog
          key={problem.key}
          title="Connection check failed"
          submitLabel="Check again"
          cancelLabel="Close"
          firstError={problem.text}
          errorFirst
          done={!offline}
          onSubmit={check}
          onClosed={() => setProblem({ text: "", key: 0 })}
        >
          <Note>
            The last answer came at {clock(now, now)}. The page keeps trying, and closes this
            when the proxy is back.
          </Note>
        </Dialog>
      )}
    </>
  );
}
