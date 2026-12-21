// Whether the backend is unreachable (phone offline / server down). Set from api.request(),
// the one choke point every API call passes through, so a single success or failure is the
// signal; no screen needs its own reachability logic.
class Connectivity {
  offline = $state(false);
}

export const connectivity = new Connectivity();
