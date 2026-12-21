import type { ServiceInfo } from './api';

export type InstalledApp = { id: string; name: string };

export function ruleForApp(appName: string, services: ServiceInfo[]): ServiceInfo | undefined {
  for (const s of services) {
    try {
      if (new RegExp(s.app_name_re).test(appName)) return s;
    } catch {
      /* malformed pattern: ignore */
    }
  }
  return undefined;
}

/** Map each installed app to the known service it matches; returns serviceId -> channelId. */
export function matchInstalledApps(apps: InstalledApp[], services: ServiceInfo[]): Map<string, string> {
  const matched = new Map<string, string>();
  for (const app of apps) {
    const rule = ruleForApp(app.name, services);
    if (rule && !matched.has(rule.id)) matched.set(rule.id, app.id);
  }
  return matched;
}

export function servicesSaveBody(
  order: string[],
  services: ServiceInfo[],
  apps: InstalledApp[],
): { services: { id: string; channel_id?: string }[] } {
  const channels = matchInstalledApps(apps, services);
  return { services: order.map((id) => (channels.has(id) ? { id, channel_id: channels.get(id) } : { id })) };
}
