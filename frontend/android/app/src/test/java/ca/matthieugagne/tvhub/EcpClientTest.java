package ca.matthieugagne.tvhub;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.Test;

public class EcpClientTest {

    /** Answers by path suffix; a missing path is a network failure. */
    static final class FakeHttp implements EcpClient.Http {
        final Map<String, EcpClient.Response> routes = new HashMap<>();
        final List<String> posts = new ArrayList<>();

        FakeHttp on(String path, int status, String body) {
            routes.put(path, new EcpClient.Response(status, body.getBytes(StandardCharsets.UTF_8)));
            return this;
        }

        @Override public EcpClient.Response get(String url, int timeoutMs) throws IOException {
            for (Map.Entry<String, EcpClient.Response> e : routes.entrySet()) {
                if (url.endsWith(e.getKey())) return e.getValue();
            }
            throw new IOException("unreachable: " + url);
        }

        @Override public void post(String url, int timeoutMs) {
            posts.add(url);
        }
    }

    private static final String ON = "<device-info><power-mode>PowerOn</power-mode></device-info>";

    @Test public void playingAppWithPositionAndDuration() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200, "<active-app><app id=\"13\" type=\"appl\">Prime Video</app></active-app>")
            .on("/query/media-player", 200,
                "<player error=\"false\" state=\"play\"><position>61500 ms</position><duration>5400000 ms</duration></player>");
        CardState.Poll p = new EcpClient("10.0.0.5", http).poll();
        assertEquals(CardState.Poll.Kind.TV, p.kind());
        assertEquals("13", p.appId());
        assertEquals("Prime Video", p.appName());
        assertEquals("play", p.state());
        assertEquals(Long.valueOf(61), p.positionS());
        assertEquals(Long.valueOf(5400), p.durationS());
    }

    @Test public void homeScreenHasNoApp() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200,
                "<active-app>\n\t<app id=\"562859\" type=\"home\" version=\"26.40.12\">Roku Dynamic Menu</app>\n</active-app>")
            .on("/query/media-player", 200, "<player error=\"false\" state=\"close\"></player>");
        CardState.Poll p = new EcpClient("10.0.0.5", http).poll();
        assertEquals(CardState.Poll.Kind.TV, p.kind());
        assertNull(p.appId());
        assertEquals("close", p.state());
        assertNull(p.positionS());
    }

    @Test public void appWithoutIdIsHome() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200, "<active-app><app>Roku</app></active-app>")
            .on("/query/media-player", 200, "<player error=\"false\" state=\"close\"></player>");
        assertNull(new EcpClient("10.0.0.5", http).poll().appId());
    }

    @Test public void emptyPowerModeIsOn() {
        FakeHttp http = new FakeHttp()
            .on("/query/device-info", 200, "<device-info><power-mode></power-mode></device-info>")
            .on("/query/active-app", 200, "<active-app><app id=\"13\" type=\"appl\">Prime Video</app></active-app>")
            .on("/query/media-player", 200,
                "<player error=\"false\" state=\"play\"><position>61500 ms</position><duration>5400000 ms</duration></player>");
        assertEquals(CardState.Poll.Kind.TV, new EcpClient("10.0.0.5", http).poll().kind());
    }

    @Test public void standbyWhenPowerModeIsNotPowerOn() {
        FakeHttp http = new FakeHttp()
            .on("/query/device-info", 200, "<device-info><power-mode>DisplayOff</power-mode></device-info>");
        assertEquals(CardState.Poll.Kind.STANDBY, new EcpClient("10.0.0.5", http).poll().kind());
    }

    @Test public void forbiddenIsControlDisabled() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 403, "");
        assertEquals(CardState.Poll.Kind.CONTROL_DISABLED, new EcpClient("10.0.0.5", http).poll().kind());
    }

    @Test public void networkFailureIsUnreachable() {
        assertEquals(CardState.Poll.Kind.UNREACHABLE, new EcpClient("10.0.0.5", new FakeHttp()).poll().kind());
    }

    @Test public void invalidXmlIsUnreachable() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, "<html>");
        assertEquals(CardState.Poll.Kind.UNREACHABLE, new EcpClient("10.0.0.5", http).poll().kind());
    }

    @Test public void keypressPostsTheKey() {
        FakeHttp http = new FakeHttp();
        new EcpClient("10.0.0.5", http).keypress("InstantReplay");
        assertEquals("http://10.0.0.5:8060/keypress/InstantReplay", http.posts.get(0));
    }
}
