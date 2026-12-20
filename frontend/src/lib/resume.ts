import { api, type Session } from './api';
import { nowPlaying } from './nowPlayingStore.svelte';
import { tv } from './tv';

/** Relaunch a session on its service from the last position (the service resumes).
 *  Returns an error message, or null on success. */
export async function resumeSession(session: Session): Promise<string | null> {
  const detail = await api.filmById(session.film_id);
  const plan = detail.plans.find((p) => p.service_id === session.service_id) ?? detail.plans[0];
  if (!plan) return `${session.title} is not streaming on your services.`;
  await tv.play(session.film_id, plan, () => void nowPlaying.refreshSessions());
  return null;
}
