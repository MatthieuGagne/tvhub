package ca.matthieugagne.tvhub;

import android.util.Base64;
import com.getcapacitor.JSArray;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;

/** Sends a prepared Wake-on-LAN packet over UDP; the bytes and targets come from src/lib/wol.ts. */
@CapacitorPlugin(name = "WakeOnLan")
public class WakeOnLanPlugin extends Plugin {

    @PluginMethod
    public void send(PluginCall call) {
        String data = call.getString("data");
        JSArray hosts = call.getArray("hosts");
        int port = call.getInt("port", 9);
        if (data == null || hosts == null) {
            call.reject("data and hosts are required");
            return;
        }
        new Thread(() -> {
            byte[] bytes = Base64.decode(data, Base64.DEFAULT);
            int sent = 0;
            try (DatagramSocket socket = new DatagramSocket()) {
                socket.setBroadcast(true);
                for (int i = 0; i < hosts.length(); i++) {
                    try {
                        InetAddress to = InetAddress.getByName(hosts.getString(i));
                        socket.send(new DatagramPacket(bytes, bytes.length, to, port));
                        sent++;
                    } catch (Exception ignored) {
                        // One unreachable target (e.g. global broadcast blocked) must not stop the others.
                    }
                }
            } catch (Exception e) {
                call.reject("WoL socket failed: " + e.getMessage());
                return;
            }
            if (sent == 0) call.reject("WoL: no packet sent");
            else call.resolve();
        }).start();
    }
}
