package ca.matthieugagne.tvhub;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

public class CardStateTest {

    private static final String TUBI = "41468";
    private static final CardState.Session HEAT =
        new CardState.Session("Heat", 1995, "https://img/backdrop.jpg", TUBI, 10_200L);

    private static CardState.Poll playing(String appId, Long pos, Long dur) {
        return CardState.Poll.tv(appId, "Tubi", "play", pos, dur);
    }

    private static CardState.Card shown(CardState.Decision d) {
        assertEquals(CardState.Decision.Kind.SHOW, d.kind());
        return d.card();
    }

    @Test public void matchedShowsFilmWithArtwork() {
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 600L, 10_200L), HEAT, 1000));
        assertEquals("Heat", c.title());
        assertEquals("1995 \u00b7 Tubi", c.subtitle());
        assertEquals(CardState.Play.PLAYING, c.play());
        assertEquals(Long.valueOf(600), c.positionS());
        assertEquals(Long.valueOf(10_200), c.durationS());
        assertEquals("https://img/backdrop.jpg", c.artworkUrl());
        assertNull(c.iconAppId());
    }

    @Test public void matchedWithoutArtworkUsesAppIcon() {
        CardState.Session s = new CardState.Session("Heat", null, null, TUBI, null);
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 1L, 2L), s, 1));
        assertNull(c.artworkUrl());
        assertEquals(TUBI, c.iconAppId());
        assertEquals("Tubi", c.subtitle());
    }

    @Test public void unmatchedShowsAppNameAndIcon() {
        CardState.Card c = shown(new CardState(0).next(CardState.Poll.tv("12", "Netflix", "pause", 5L, 50L), HEAT, 1));
        assertEquals("Netflix", c.title());
        assertEquals("On the TV", c.subtitle());
        assertEquals(CardState.Play.PAUSED, c.play());
        assertNull(c.artworkUrl());
        assertEquals("12", c.iconAppId());
    }

    @Test public void noSessionIsUnmatched() {
        assertEquals("Tubi", shown(new CardState(0).next(playing(TUBI, 1L, 2L), null, 1)).title());
    }

    @Test public void adHidesProgress() {
        // 10 200 s film; a 30 s stream is far shorter: an ad
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 10L, 30L), HEAT, 1));
        assertEquals("Ad", c.subtitle());
        assertNull(c.positionS());
        assertNull(c.durationS());
    }

    @Test public void bufferingState() {
        CardState.Card c = shown(new CardState(0).next(CardState.Poll.tv(TUBI, "Tubi", "buffer", null, null), HEAT, 1));
        assertEquals(CardState.Play.BUFFERING, c.play());
    }

    @Test public void homeScreenLingersTwoMinutesThenStops() {
        CardState s = new CardState(0);
        shown(s.next(playing(TUBI, 1L, 2L), HEAT, 1000));
        CardState.Poll home = CardState.Poll.tv(null, null, "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, HEAT, 1000 + CardState.LINGER_MS - 1).kind());
        assertEquals(CardState.Decision.Kind.STOP, s.next(home, HEAT, 1000 + CardState.LINGER_MS).kind());
    }

    @Test public void mediaAgainWithinLingerRestartsTheClock() {
        CardState s = new CardState(0);
        CardState.Poll home = CardState.Poll.tv(null, null, "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, null, 100_000).kind());
        shown(s.next(playing(TUBI, 1L, 2L), null, 110_000));
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, null, 110_000 + CardState.LINGER_MS - 1).kind());
    }

    @Test public void appWithoutMediaAlsoLingers() {
        CardState.Poll idle = CardState.Poll.tv("12", "Netflix", "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, new CardState(0).next(idle, null, 1).kind());
    }

    @Test public void standbyStops() {
        assertEquals(CardState.Decision.Kind.STOP, new CardState(0).next(CardState.Poll.standby(), HEAT, 1).kind());
    }

    @Test public void controlDisabledStops() {
        assertEquals(CardState.Decision.Kind.STOP, new CardState(0).next(CardState.Poll.controlDisabled(), HEAT, 1).kind());
    }

    @Test public void unreachableKeepsThenStopsAfterThirtySeconds() {
        CardState s = new CardState(0);
        shown(s.next(playing(TUBI, 1L, 2L), HEAT, 5000));
        assertEquals(CardState.Decision.Kind.KEEP, s.next(CardState.Poll.unreachable(), HEAT, 5000 + CardState.UNREACHABLE_MS - 1).kind());
        assertEquals(CardState.Decision.Kind.STOP, s.next(CardState.Poll.unreachable(), HEAT, 5000 + CardState.UNREACHABLE_MS).kind());
    }

    @Test public void positionChangeKeepsTheSameMetadata() {
        CardState s = new CardState(0);
        CardState.Card a = shown(s.next(playing(TUBI, 600L, 10_200L), HEAT, 1));
        CardState.Card b = shown(s.next(playing(TUBI, 602L, 10_200L), HEAT, 2));
        assertEquals(a.withoutPosition(), b.withoutPosition());
        assertEquals(Long.valueOf(10_200), b.withoutPosition().durationS());
    }
}
