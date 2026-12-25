package ca.matthieugagne.tvhub;

import android.os.Bundle;
import android.view.KeyEvent;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import androidx.activity.OnBackPressedCallback;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.PluginHandle;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(VolumeKeysPlugin.class); // before super.onCreate, per Capacitor's local-plugin docs
        registerPlugin(WakeOnLanPlugin.class);
        registerPlugin(MediaControlsPlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        // Back (button or gesture) goes to the web app's back stack (src/lib/nav.ts): each screen, menu and form
        // is an entry. WebView.goBack() can't be used: Chromium skips history entries added without a user
        // gesture (e.g. a stack rebuilt at launch), while history.back() from the page doesn't.
        // With nothing left to go back to, Android's default applies and the app closes.
        OnBackPressedCallback back = new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                WebView webView = getBridge() == null ? null : getBridge().getWebView();
                if (webView == null) {
                    leave(this);
                    return;
                }
                webView.evaluateJavascript("window.tvhubBack ? window.tvhubBack() : false", handled -> {
                    if (!"true".equals(handled)) leave(this);
                });
            }
        };
        getOnBackPressedDispatcher().addCallback(this, back);
    }

    private void leave(OnBackPressedCallback back) {
        back.setEnabled(false);
        getOnBackPressedDispatcher().onBackPressed();
        back.setEnabled(true);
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
