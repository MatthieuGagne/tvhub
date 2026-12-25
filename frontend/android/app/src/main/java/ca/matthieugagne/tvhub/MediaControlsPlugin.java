package ca.matthieugagne.tvhub;

import android.content.Intent;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Bridge for the phone media card (#171): src/lib/mediaControls.ts. MediaControlsService owns the behaviour. */
@CapacitorPlugin(name = "MediaControls")
public class MediaControlsPlugin extends Plugin {

    static final String EXTRA_OPEN_NOW_PLAYING = "ca.matthieugagne.tvhub.OPEN_NOW_PLAYING";

    @Override public void load() {
        openFrom(getActivity().getIntent());
    }

    @Override protected void handleOnNewIntent(Intent intent) {
        super.handleOnNewIntent(intent);
        openFrom(intent);
    }

    @Override protected void handleOnResume() {
        super.handleOnResume();
        try {
            MediaControlsService.reshow(getContext());
        } catch (RuntimeException ignored) {
            // the card comes back on the next content change
        }
    }

    /** Retained until the app listens, so a cold start from the card still reaches Now Playing. */
    private void openFrom(Intent intent) {
        if (intent == null || !intent.getBooleanExtra(EXTRA_OPEN_NOW_PLAYING, false)) return;
        intent.removeExtra(EXTRA_OPEN_NOW_PLAYING);
        notifyListeners("openNowPlaying", new JSObject(), true);
    }

    @PluginMethod
    public void sync(PluginCall call) {
        try {
            MediaControlsService.sync(getContext(), call.getString("ip"), Boolean.TRUE.equals(call.getBoolean("media", false)));
            call.resolve();
        } catch (RuntimeException e) {
            call.reject("media card: " + e.getMessage());
        }
    }

    @PluginMethod
    public void update(PluginCall call) {
        JSObject s = call.getObject("session");
        MediaControlsService.setSession(s == null ? null : new CardState.Session(
            s.isNull("title") ? null : s.optString("title"),
            s.isNull("year") ? null : s.optInt("year"),
            s.isNull("artwork_url") ? null : s.optString("artwork_url"),
            s.isNull("channel_id") ? null : s.optString("channel_id"),
            s.isNull("runtime_s") ? null : s.optLong("runtime_s")));
        call.resolve();
    }
}
