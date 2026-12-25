import { CopyButton } from "./CopyButton";

/** A command to run, broken between its arguments only. */
export function Command({ parts }: { parts: string[] }) {
  return (
    // The button goes below the command where they do not fit side by side.
    <div className="flex flex-wrap items-center justify-end gap-2 self-stretch justify-self-stretch rounded-new-control bg-bg py-[0.6rem] pr-[0.6rem] pl-[0.9rem] max-sm:bg-surface-1">
      <code className="min-w-0 flex-[1_1_14rem]">
        {parts.map((part, index) => (
          <span key={index}>
            {index > 0 && " "}
            <span className="inline-block">{part}</span>
          </span>
        ))}
      </code>
      <CopyButton label="Copy the command" text={() => parts.join(" ")} />
    </div>
  );
}
