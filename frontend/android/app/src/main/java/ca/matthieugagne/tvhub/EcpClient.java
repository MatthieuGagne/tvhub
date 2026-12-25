package ca.matthieugagne.tvhub;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import javax.xml.parsers.DocumentBuilderFactory;
import javax.xml.parsers.ParserConfigurationException;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

/** Minimal Roku ECP client for the media card; mirrors src/lib/roku.ts (activeApp, mediaPlayer, power mode). */
final class EcpClient {

    static final int PORT = 8060;
    static final int TIMEOUT_MS = 2000;
    static final int ARTWORK_TIMEOUT_MS = 5000;

    /** Built once; only the service's single worker thread parses. */
    private static final DocumentBuilderFactory XML = DocumentBuilderFactory.newInstance();

    static {
        try {
            XML.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
        } catch (ParserConfigurationException ignored) {
            // parser doesn't support the feature
        }
    }

    interface Http {
        Response get(String url, int timeoutMs) throws IOException;
        void post(String url, int timeoutMs) throws IOException;
    }

    record Response(int status, byte[] body) {}

    private final Http http;
    final String ip;
    private final String base;

    EcpClient(String ip, Http http) {
        this.http = http;
        this.ip = ip;
        this.base = "http://" + ip + ":" + PORT;
    }

    /** One poll: power mode first (standby keeps the network up), then the active app and media player. */
    CardState.Poll poll() {
        try {
            Response info = http.get(base + "/query/device-info", TIMEOUT_MS);
            if (info.status() == 403) return CardState.Poll.controlDisabled();
            if (info.status() >= 400) return CardState.Poll.unreachable();
            String mode = childText(parse(info.body()), "power-mode");
            if (mode != null && !mode.isEmpty() && !mode.equals("PowerOn")) return CardState.Poll.standby();
            Response app = http.get(base + "/query/active-app", TIMEOUT_MS);
            if (app.status() == 403) return CardState.Poll.controlDisabled();
            if (app.status() >= 400) return CardState.Poll.unreachable();
            Element active = activeApp(app.body());
            if (active == null || active.getAttribute("id").isEmpty() || "home".equals(active.getAttribute("type"))) {
                return CardState.Poll.tv(null, null, "close", null, null);
            }
            Response media = http.get(base + "/query/media-player", TIMEOUT_MS);
            if (media.status() == 403) return CardState.Poll.controlDisabled();
            if (media.status() >= 400) return CardState.Poll.unreachable();
            return parseTv(active, media.body());
        } catch (IOException | RuntimeException e) {
            return CardState.Poll.unreachable();
        }
    }

    /** Best effort: a failed press shows up on the next poll. */
    void keypress(String key) {
        try {
            http.post(base + "/keypress/" + key, TIMEOUT_MS);
        } catch (IOException ignored) {
            // the next poll shows the real state
        }
    }

    String iconUrl(String appId) {
        return base + "/query/icon/" + appId;
    }

    byte[] fetch(String url) {
        try {
            Response r = http.get(url, ARTWORK_TIMEOUT_MS);
            return r.status() == 200 && r.body().length > 0 ? r.body() : null;
        } catch (IOException e) {
            return null;
        }
    }

    private static Element activeApp(byte[] activeApp) {
        NodeList apps = parse(activeApp).getElementsByTagName("app");
        return apps.getLength() == 0 ? null : (Element) apps.item(0);
    }

    private static CardState.Poll parseTv(Element app, byte[] mediaPlayer) {
        Element player = parse(mediaPlayer);
        String state = player.getAttribute("state");
        return CardState.Poll.tv(
            app.getAttribute("id"),
            app.getTextContent().trim(),
            state.isEmpty() ? "none" : state,
            seconds(childText(player, "position")),
            seconds(childText(player, "duration")));
    }

    private static Element parse(byte[] xml) {
        try {
            return XML.newDocumentBuilder().parse(new ByteArrayInputStream(xml)).getDocumentElement();
        } catch (Exception e) {
            throw new IllegalArgumentException("invalid ECP XML", e);
        }
    }

    private static String childText(Element root, String tag) {
        NodeList nodes = root.getElementsByTagName(tag);
        return nodes.getLength() == 0 ? null : nodes.item(0).getTextContent().trim();
    }

    /** "61500 ms" → 61. */
    private static Long seconds(String text) {
        if (text == null) return null;
        int end = 0;
        while (end < text.length() && Character.isDigit(text.charAt(end))) end++;
        return end == 0 ? null : Long.parseLong(text.substring(0, end)) / 1000;
    }

    /** HttpURLConnection; Roku ECP is plain HTTP on the LAN (network_security_config allows cleartext). */
    static final class UrlHttp implements Http {
        @Override public Response get(String url, int timeoutMs) throws IOException {
            return send("GET", url, timeoutMs);
        }

        @Override public void post(String url, int timeoutMs) throws IOException {
            send("POST", url, timeoutMs);
        }

        private static Response send(String method, String url, int timeoutMs) throws IOException {
            HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
            try {
                conn.setRequestMethod(method);
                conn.setConnectTimeout(timeoutMs);
                conn.setReadTimeout(timeoutMs);
                if (method.equals("POST")) {
                    conn.setDoOutput(true);
                    conn.getOutputStream().close();
                }
                int status = conn.getResponseCode();
                InputStream in = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
                return new Response(status, in == null ? new byte[0] : readAll(in));
            } finally {
                conn.disconnect();
            }
        }

        private static byte[] readAll(InputStream in) throws IOException {
            try (InputStream s = in; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[8192];
                for (int n; (n = s.read(buf)) > 0; ) out.write(buf, 0, n);
                return out.toByteArray();
            }
        }
    }
}
