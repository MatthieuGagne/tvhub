package ca.matthieugagne.tvhub;

/**
 * What the phone's media card shows for one Roku poll, and when the service should stop (#171).
 * Pure Java, no Android types: unit-tested in CardStateTest. Used from the service's single worker thread.
 */
final class CardState {

    static final long LINGER_MS = 120_000;
    static final long UNREACHABLE_MS = 30_000;

    enum Play { PLAYING, PAUSED, BUFFERING }

    /** The open tvhub session as the app sent it (mediaControls.ts cardSession: artwork already resolved). */
    record Session(String title, Integer year, String artworkUrl, String channelId, Long runtimeS) {}

    /** One ECP poll result; appId is null on the Roku home screen. */
    record Poll(Kind kind, String appId, String appName, String state, Long positionS, Long durationS) {
        enum Kind { TV, STANDBY, UNREACHABLE, CONTROL_DISABLED }

        static Poll tv(String appId, String appName, String state, Long positionS, Long durationS) {
            return new Poll(Kind.TV, appId, appName, state, positionS, durationS);
        }

        static Poll standby() { return new Poll(Kind.STANDBY, null, null, null, null, null); }

        static Poll unreachable() { return new Poll(Kind.UNREACHABLE, null, null, null, null, null); }

        static Poll controlDisabled() { return new Poll(Kind.CONTROL_DISABLED, null, null, null, null, null); }

        /** Same rule as nowPlaying.ts `media`: an active app reports play, pause or buffer. */
        boolean media() {
            return kind == Kind.TV && appId != null
                && ("play".equals(state) || "pause".equals(state) || "buffer".equals(state));
        }
    }

    /**
     * positionS/durationS are null during an ad or when the TV reports none (no progress bar).
     * artworkUrl is the film's backdrop or poster when matched; otherwise iconAppId names the Roku app icon.
     */
    record Card(String title, String subtitle, Play play, Long positionS, Long durationS, String artworkUrl, String iconAppId) {
        /** Everything but the position: what the metadata and notification show. */
        Card withoutPosition() {
            return new Card(title, subtitle, play, null, durationS, artworkUrl, iconAppId);
        }
    }

    record Decision(Kind kind, Card card) {
        enum Kind { SHOW, KEEP, STOP }

        static final Decision KEEP = new Decision(Kind.KEEP, null);
        static final Decision STOP = new Decision(Kind.STOP, null);

        static Decision show(Card card) { return new Decision(Kind.SHOW, card); }
    }

    private long lastOkAt;
    private long lastMediaAt;

    /** The service starts because the app just saw media, so both clocks start now. */
    CardState(long startMs) {
        lastOkAt = startMs;
        lastMediaAt = startMs;
    }

    Decision next(Poll p, Session s, long nowMs) {
        switch (p.kind()) {
            case STANDBY:
            case CONTROL_DISABLED:
                return Decision.STOP;
            case UNREACHABLE:
                return nowMs - lastOkAt >= UNREACHABLE_MS ? Decision.STOP : Decision.KEEP;
            default:
                break;
        }
        lastOkAt = nowMs;
        if (!p.media()) return nowMs - lastMediaAt >= LINGER_MS ? Decision.STOP : Decision.KEEP;
        lastMediaAt = nowMs;
        return Decision.show(card(p, s));
    }

    static Card card(Poll p, Session s) {
        boolean matched = s != null && s.channelId() != null && s.channelId().equals(p.appId());
        Long runtimeS = matched ? s.runtimeS() : null;
        boolean ad = runtimeS != null && p.durationS() != null && p.durationS() > 0 && p.durationS() < runtimeS / 2.0;
        String subtitle;
        if (ad) subtitle = "Ad";
        else if (matched) subtitle = s.year() != null ? s.year() + " \u00b7 " + p.appName() : p.appName();
        else subtitle = "On the TV";
        Play play = "play".equals(p.state()) ? Play.PLAYING : "pause".equals(p.state()) ? Play.PAUSED : Play.BUFFERING;
        String artwork = matched ? s.artworkUrl() : null;
        return new Card(
            matched ? s.title() : p.appName(),
            subtitle,
            play,
            ad ? null : p.positionS(),
            ad ? null : p.durationS(),
            artwork,
            artwork == null ? p.appId() : null);
    }
}
