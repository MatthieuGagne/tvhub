# The side that acts owns the rule

Some rules are needed by both the app and the backend. The app talks to the Roku itself, so it owns TV control: the remote key set, Roku app ordering and launch-poll timing. The backend owns **Films**, **Services** and **Plans**: **Service** ranking, **Plans** and **Offers**. When the other side still needs a copy (the backend's direct Roku mode, the app showing **Service** order), that copy gets a test that it agrees with the owner (#215, #118).

## Considered Options

- **The backend owns every shared rule and the app reads it from the API.** Rejected: the app controls the TV without a round trip to the backend, and must keep working when the backend is slow or unreachable.
- **Two copies of everything, each with a parity test.** Rejected: nobody would know which copy to change first.
