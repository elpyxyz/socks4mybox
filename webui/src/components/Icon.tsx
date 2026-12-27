// The icons, drawn like the letters in public/icon.svg: one thick line with round ends.

const SHAPES = {
  now: <path d="M3 12h4l3-8 4 16 3-8h4" />,
  activity: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3.5 2" />
    </>
  ),
  days: (
    <>
      <rect x="3.5" y="5" width="17" height="15.5" rx="4" />
      <path d="M8 2.5V7M16 2.5V7M3.5 11h17" />
    </>
  ),
  total: <path d="M5 20v-6M12 20V4M19 20V10" />,
  users: (
    <>
      <circle cx="9.5" cy="8" r="4" />
      <path d="M2.5 20.5c0-4 3-6 7-6s7 2 7 6M16.5 4.5a4 4 0 0 1 0 7M18.5 15c2 .8 3 2.7 3 5.5" />
    </>
  ),
  connect: (
    <path d="M8.5 2.500V7M15.5 2.500V7M5.5 7.500h13V11a6.5 6.5 0 0 1-13 0zM12 17.500v4" />
  ),
  settings: (
    <>
      <path d="M3 7.500h8M17 7.500h4M3 16.500h4M13 16.500h8" />
      <circle cx="14" cy="7.5" r="3" />
      <circle cx="10" cy="16.5" r="3" />
    </>
  ),
  dashboard: (
    <>
      <rect x="3.5" y="3.5" width="7" height="9.5" rx="2" />
      <rect x="13.5" y="11" width="7" height="9.5" rx="2" />
      <path d="M14.5 5h5M4.5 19h5" />
    </>
  ),
  logs: <path d="M8.5 6.500H20M8.5 12H20M8.5 17.500H15M4 6.500h.01M4 12h.01M4 17.500h.01" />,
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11.500V16M12 7.800h.01" />
    </>
  ),
  warning: <path d="M12 4 2.8 19.500h18.400zM12 10.500V14M12 16.700h.01" />,
  error: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m9 9 6 6M15 9l-6 6" />
    </>
  ),
  leave: (
    <path d="M10 3.500H8a4 4 0 0 0-4 4v9a4 4 0 0 0 4 4h2M10 12h10.500M16.5 7.5 21 12l-4.5 4.5" />
  ),
  add: <path d="M12 4.500v15M4.5 12h15" />,
  copy: (
    <>
      <rect x="8.5" y="8.5" width="12" height="12" rx="3.5" />
      <path d="M15.5 5A3 3 0 0 0 13 3.500H7A3.5 3.5 0 0 0 3.5 7v6A3 3 0 0 0 5 15.5" />
    </>
  ),
  refresh: <path d="M20 12a8 8 0 1 1-2.6-5.9L20 8.2M20 3.500v4.700h-4.700" />,
  export: (
    <path d="M12 3.500v11M7.5 10.500l4.5 4.5 4.500-4.5M4 16.500v1a3.5 3.5 0 0 0 3.5 3.500h9a3.5 3.5 0 0 0 3.500-3.500v-1" />
  ),
  shield: (
    <path d="M12 2.8 4.5 5.500V11c0 5 3 8.5 7.5 10.2 4.5-1.7 7.5-5.2 7.5-10.200V5.500zM8.8 11.800l2.3 2.3 4.2-4.4" />
  ),
  ports: (
    <>
      <rect x="3.5" y="3.5" width="17" height="7" rx="2.5" />
      <rect x="3.5" y="13.5" width="17" height="7" rx="2.5" />
      <path d="M7.5 7h.01M7.5 17h.01M12 7h4.500M12 17h4.5" />
    </>
  ),
  lock: (
    <>
      <rect x="4.5" y="10.5" width="15" height="10.5" rx="3.5" />
      <path d="M8 10.500V7a4 4 0 0 1 8 0v3.500M12 15v2" />
    </>
  ),
};

export type IconName = keyof typeof SHAPES;

export function Icon({
  name,
  className = "size-[1.25em]",
}: {
  name: IconName;
  className?: string;
}) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className={`flex-none fill-none stroke-current stroke-[2.4] ${className}`}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {SHAPES[name]}
    </svg>
  );
}
