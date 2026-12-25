package ca.matthieugagne.tvhub;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.support.v4.media.MediaMetadataCompat;
import android.util.Log;
import android.support.v4.media.session.MediaSessionCompat;
import android.support.v4.media.session.PlaybackStateCompat;
import android.util.Log;
import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;
import androidx.core.content.ContextCompat;
import androidx.media.VolumeProviderCompat;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Shows what's playing on the Roku as the system media card (quick settings, lock screen) and sends the card's
 * buttons and the volume keys to the TV (#171). Started while the app sees media (MediaControlsPlugin.sync); keeps
 * polling after the app closes, and stops itself per CardState's rules. Owns its start mode.
 */
public class MediaControlsService extends Service {

    private static final String ACTION_SYNC = "ca.matthieugagne.tvhub.media.SYNC";
    private static final String ACTION_RESHOW = "ca.matthieugagne.tvhub.media.RESHOW";
    private static final String ACTION_KEY = "ca.matthieugagne.tvhub.media.KEY";
    private static final String EXTRA_IP = "ip";
    private static final String EXTRA_KEY = "key";

    private static final String TAG = "MediaControls";
    private static final String CHANNEL_ID = "tv_playback";
    private static final int NOTIFICATION_ID = 171;
    private static final long POLL_MS = 2000;
    private static final long AFTER_KEY_MS = 300;
    private static final String CUSTOM_REPLAY = "replay";
    private static final String CUSTOM_FWD = "fwd";

    /** True from onCreate to onDestroy. */
    private static volatile boolean running = false;
    /** The running service's TV client: the IP it polls and the actions it sends. */
    private static volatile EcpClient current = null;
    /** The last open session the app sent; read by every poll, kept while the app is closed. */
    private static volatile CardState.Session session = null;

    /** After each foreground poll of the app. */
    static void sync(Context context, String ip) {
        if (ip == null || ip.isEmpty() || (running && current != null && ip.equals(current.ip))) return;
        Intent i = new Intent(context, MediaControlsService.class).setAction(ACTION_SYNC).putExtra(EXTRA_IP, ip);
        if (running) context.startService(i);
        else ContextCompat.startForegroundService(context, i);
    }

    static void setSession(CardState.Session s) {
        session = s;
    }

    /** Opening tvhub again reposts the card, which the user may have hidden in SystemUI. */
    static void reshow(Context context) {
        if (running) context.startService(new Intent(context, MediaControlsService.class).setAction(ACTION_RESHOW));
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private ScheduledExecutorService worker;
    private MediaSessionCompat mediaSession;
    private NotificationManager notifications;
    private PendingIntent openApp;
    private PendingIntent replay;
    private PendingIntent playPause;
    private PendingIntent fwd;
    private volatile CardState state;  // created on main before the worker's first poll; then worker only
    private String artUrl;             // worker only
    private Bitmap art;                // worker only
    private CardState.Card shownMeta;  // main only
    private Bitmap shownArt;           // main only

    @Override public IBinder onBind(Intent intent) {
        return null;
    }

    @Override public void onCreate() {
        super.onCreate();
        running = true;
        worker = Executors.newSingleThreadScheduledExecutor();
        notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(
            new NotificationChannel(CHANNEL_ID, "Playing on the TV", NotificationManager.IMPORTANCE_LOW));
        openApp = PendingIntent.getActivity(this, 0,
            new Intent(this, MainActivity.class)
                .putExtra(MediaControlsPlugin.EXTRA_OPEN_NOW_PLAYING, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        replay = keyIntent("InstantReplay", 1);
        playPause = keyIntent("Play", 2);
        fwd = keyIntent("Fwd", 3);
        mediaSession = new MediaSessionCompat(this, "tvhub-tv");
        mediaSession.setPlaybackToRemote(new VolumeProviderCompat(VolumeProviderCompat.VOLUME_CONTROL_RELATIVE, 100, 50) {
            @Override public void onAdjustVolume(int direction) {
                if (direction > 0) press("VolumeUp");
                else if (direction < 0) press("VolumeDown");
            }
        });
        mediaSession.setCallback(new MediaSessionCompat.Callback() {
            @Override public void onPlay() { press("Play"); }

            @Override public void onPause() { press("Play"); }

            @Override public void onCustomAction(String action, Bundle extras) {
                if (CUSTOM_REPLAY.equals(action)) press("InstantReplay");
                else if (CUSTOM_FWD.equals(action)) press("Fwd");
            }
        });
        mediaSession.setSessionActivity(openApp);
        mediaSession.setActive(true);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_SYNC.equals(action)) {
            String ip = intent.getStringExtra(EXTRA_IP);
            current = new EcpClient(ip, new EcpClient.UrlHttp());
            if (state == null) {
                // Must run within 5 s of startForegroundService.
                enterForeground(notification(null, null));
                state = new CardState(System.currentTimeMillis());
                worker.scheduleWithFixedDelay(this::poll, 0, POLL_MS, TimeUnit.MILLISECONDS);
            } else {
                // New TV: fresh clocks, same single scheduled poll; assigned on the worker like every later read.
                worker.execute(() -> state = new CardState(System.currentTimeMillis()));
            }
        } else if (ACTION_RESHOW.equals(action)) {
            if (shownMeta != null) {
                // SystemUI ignores updates to a player the user dismissed; a fresh post brings it back.
                ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE);
                try {
                    enterForeground(notification(shownMeta, shownArt));
                } catch (RuntimeException e) {
                    Log.w(TAG, "reshow: startForeground refused", e);
                    notifications.notify(NOTIFICATION_ID, notification(shownMeta, shownArt));
                }
            }
        } else if (ACTION_KEY.equals(action)) {
            press(intent.getStringExtra(EXTRA_KEY));
        }
        if (state == null) stopSelf(); // a stale PendingIntent started a fresh instance: nothing to show
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        running = false;
        current = null;
        main.removeCallbacksAndMessages(null);
        worker.shutdownNow();
        mediaSession.setActive(false);
        mediaSession.release();
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    /** Worker thread. An escaping error would cancel scheduleWithFixedDelay, so reset artwork state and retry next poll. */
    private void poll() {
        try {
            EcpClient client = current;
            CardState.Decision d = state.next(client.poll(), session, System.currentTimeMillis());
            if (d.kind() == CardState.Decision.Kind.KEEP) return;
            Bitmap bitmap = d.kind() == CardState.Decision.Kind.SHOW ? artwork(client, d.card()) : null;
            main.post(() -> apply(d, bitmap));
        } catch (RuntimeException | OutOfMemoryError e) {
            artUrl = null;
            art = null;
        }
    }

    /** Worker thread: one download per artwork or icon URL; a failure waits for the next URL change. */
    private Bitmap artwork(EcpClient client, CardState.Card card) {
        String url = card.artworkUrl() != null ? card.artworkUrl() : client.iconUrl(card.iconAppId());
        if (!url.equals(artUrl)) {
            artUrl = url;
            byte[] bytes = client.fetch(url);
            art = bytes == null ? null : BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
        }
        return art;
    }

    /** Main thread. Position changes only update the playback state; the rest is rebuilt when it changes. */
    private void apply(CardState.Decision d, Bitmap bitmap) {
        if (!running) return;
        if (d.kind() == CardState.Decision.Kind.STOP) {
            stopSelf();
            return;
        }
        if (d.kind() == CardState.Decision.Kind.KEEP) return;
        CardState.Card card = d.card();
        mediaSession.setPlaybackState(playbackState(card));
        CardState.Card meta = card.withoutPosition();
        if (meta.equals(shownMeta) && bitmap == shownArt) return;
        shownMeta = meta;
        shownArt = bitmap;
        mediaSession.setMetadata(metadata(card, bitmap));
        notifications.notify(NOTIFICATION_ID, notification(card, bitmap));
    }

    /** Main thread. The press, then a quick poll so the card catches up (single worker: runs after the press). */
    private void press(String key) {
        EcpClient client = current;
        if (client == null || key == null || !running) return;
        worker.execute(() -> client.keypress(key));
        // Volume isn't on the card, and holding the button repeats: no catch-up poll per step.
        if (!"VolumeUp".equals(key) && !"VolumeDown".equals(key)) {
            worker.schedule(this::poll, AFTER_KEY_MS, TimeUnit.MILLISECONDS);
        }
    }

    private static MediaMetadataCompat metadata(CardState.Card c, Bitmap bitmap) {
        MediaMetadataCompat.Builder b = new MediaMetadataCompat.Builder()
            .putString(MediaMetadataCompat.METADATA_KEY_TITLE, c.title())
            .putString(MediaMetadataCompat.METADATA_KEY_ARTIST, c.subtitle())
            .putString(MediaMetadataCompat.METADATA_KEY_DISPLAY_TITLE, c.title())
            .putString(MediaMetadataCompat.METADATA_KEY_DISPLAY_SUBTITLE, c.subtitle());
        if (c.durationS() != null) b.putLong(MediaMetadataCompat.METADATA_KEY_DURATION, c.durationS() * 1000);
        if (bitmap != null) b.putBitmap(MediaMetadataCompat.METADATA_KEY_ART, bitmap);
        return b.build();
    }

    /** No ACTION_SEEK_TO: ECP can't jump to a time, so the bar is display-only. */
    private static PlaybackStateCompat playbackState(CardState.Card c) {
        int st = c.play() == CardState.Play.PLAYING ? PlaybackStateCompat.STATE_PLAYING
            : c.play() == CardState.Play.PAUSED ? PlaybackStateCompat.STATE_PAUSED
            : PlaybackStateCompat.STATE_BUFFERING;
        long position = c.positionS() == null ? PlaybackStateCompat.PLAYBACK_POSITION_UNKNOWN : c.positionS() * 1000;
        return new PlaybackStateCompat.Builder()
            .setActions(PlaybackStateCompat.ACTION_PLAY | PlaybackStateCompat.ACTION_PAUSE | PlaybackStateCompat.ACTION_PLAY_PAUSE)
            .addCustomAction(CUSTOM_REPLAY, "Back", android.R.drawable.ic_media_rew)
            .addCustomAction(CUSTOM_FWD, "Forward", android.R.drawable.ic_media_ff)
            .setState(st, position, c.play() == CardState.Play.PLAYING ? 1f : 0f)
            .build();
    }

    /** c is null only for the placeholder shown by startForeground before the first poll. */
    private Notification notification(CardState.Card c, Bitmap bitmap) {
        boolean playing = c != null && c.play() == CardState.Play.PLAYING;
        return new NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(c == null ? "On the TV" : c.title())
            .setContentText(c == null ? null : c.subtitle())
            .setLargeIcon(bitmap)
            .setContentIntent(openApp)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOnlyAlertOnce(true)
            .setOngoing(playing)
            .addAction(android.R.drawable.ic_media_rew, "Back", replay)
            .addAction(playing ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play,
                playing ? "Pause" : "Play", playPause)
            .addAction(android.R.drawable.ic_media_ff, "Forward", fwd)
            .setStyle(new androidx.media.app.NotificationCompat.MediaStyle()
                .setMediaSession(mediaSession.getSessionToken())
                .setShowActionsInCompactView(0, 1, 2))
            .build();
    }

    private PendingIntent keyIntent(String key, int requestCode) {
        Intent i = new Intent(this, MediaControlsService.class).setAction(ACTION_KEY).putExtra(EXTRA_KEY, key);
        return PendingIntent.getService(this, requestCode, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private void enterForeground(Notification n) {
        ServiceCompat.startForeground(this, NOTIFICATION_ID, n,
            Build.VERSION.SDK_INT >= 29 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK : 0);
    }
}
