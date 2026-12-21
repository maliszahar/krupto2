export function buildViteServerOptions(env?: Record<string, string | undefined>): {
  host: string;
  allowedHosts: true | string[];
};
