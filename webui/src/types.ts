// What the proxy's API answers. It is made in socks4mybox/control.py.

export interface Traffic {
  sent: number;
  received: number;
}

export interface Usage extends Traffic {
  opened: number;
}

export interface Day extends Usage {
  /** As in 2026-12-25, in UTC. */
  day: string;
}

export interface Connection extends Traffic {
  id: number;
  client: string;
  user: string | null;
  /** What the program asked for. Empty for a UDP relay that has sent nothing yet. */
  host: string;
  /** Where that led to, or "" while it is being looked up. */
  ip: string;
  port: number;
  udp: boolean;
  started: number;
}

export interface ProxyEvent extends Traffic {
  kind: "closed" | "failed" | "login";
  client: string;
  user: string | null;
  target: string;
  detail: string;
  seconds: number;
  time: number;
}

export interface LogEntry {
  /** Higher is later. */
  id: number;
  severity: "info" | "warning" | "error";
  /** What kind of thing happened, in a few words. */
  event: string;
  /** The user of the proxy it is about, if any. */
  user: string | null;
  time: number;
  /** Empty if it is missing. */
  message: string;
}

export interface ProxyState extends Traffic {
  now: number;
  started: number;
  port: number;
  opened: number;
  public_address: string;
  public_address_failed: boolean;
  /** Bytes [sent, received] in each of the last seconds, oldest first. */
  history: [number, number][];
  needs_login: boolean;
  /** Whether only the proxy's own machine can reach it. */
  local: boolean;
  users: string[];
  connections: Connection[];
  /** Newest first. */
  events: ProxyEvent[];
  /** Days that had traffic, oldest first. */
  days: Day[];
  /** By user, over the last year. */
  usage: Record<string, Usage>;
}

/** Settings the proxy changes at once. */
export interface LiveSettings {
  anonymous: string;
  private_network: string;
  block_networks: string[];
  udp_address: string;
  connections_per_user: number;
  connections_in_total: number;
  wrong_passwords: number;
  /** An IP address or a domain, or "" for none. */
  control_center_host: string;
  control_center_port: number;
  /** "all" or "totals". */
  control_center_report: string;
  /** "allow" or "refuse". */
  control_center_orders: string;
}

/** Settings only a restart can change, by their name in .env. */
export interface DockerSettings {
  SOCKS_BIND: string;
  SOCKS_PORT: string;
  UDP_PORTS: string;
  PROXY_MEMORY: string;
  UI_BIND: string;
  UI_PORT: string;
  UI_DOMAIN: string;
}

export interface Restart {
  request: { values: Partial<DockerSettings>; applying: boolean } | null;
  /** Whether the helper is there to do it. */
  watched: boolean;
  /** Why the last one failed, or "". */
  error: string;
}

export interface SettingsAnswer {
  settings: LiveSettings;
  defaults: LiveSettings;
  most_connections: number;
  docker: DockerSettings;
  local: boolean;
  /** Null without Docker. */
  restart: Restart | null;
}
