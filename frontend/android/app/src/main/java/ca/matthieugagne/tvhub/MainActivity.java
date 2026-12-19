package ca.matthieugagne.tvhub;

import android.os.Bundle;
import android.view.KeyEvent;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.PluginHandle;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(VolumeKeysPlugin.class); // before super.onCreate, per Capacitor's local-plugin docs
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        PluginHandle handle = getBridge() == null ? null : getBridge().getPlugin("VolumeKeys");
        if (handle != null && ((VolumeKeysPlugin) handle.getInstance()).handle(event)) {
            return true;
        }
        return super.dispatchKeyEvent(event);
    }
}
