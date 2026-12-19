package ca.matthieugagne.tvhub;

import android.view.KeyEvent;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Sends the phone's volume buttons to the web layer while capture is on (the TV is connected). */
@CapacitorPlugin(name = "VolumeKeys")
public class VolumeKeysPlugin extends Plugin {

    private volatile boolean capture = false;

    @PluginMethod
    public void setCapture(PluginCall call) {
        capture = Boolean.TRUE.equals(call.getBoolean("on", false));
        call.resolve();
    }

    /** True when the event was consumed, so the phone volume stays unchanged. */
    boolean handle(KeyEvent event) {
        int code = event.getKeyCode();
        if (!capture || (code != KeyEvent.KEYCODE_VOLUME_UP && code != KeyEvent.KEYCODE_VOLUME_DOWN)) {
            return false;
        }
        if (event.getAction() == KeyEvent.ACTION_DOWN) { // holding the button repeats ACTION_DOWN
            JSObject data = new JSObject();
            data.put("key", code == KeyEvent.KEYCODE_VOLUME_UP ? "VolumeUp" : "VolumeDown");
            notifyListeners("volumeKey", data);
        }
        return true;
    }
}
