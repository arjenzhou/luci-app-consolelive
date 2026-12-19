package org.consolelive.bridge;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Resources;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Locale;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.net.ssl.HttpsURLConnection;

/**
 * Bridge for a foreground approved host. The host supplies the exact SDK types
 * from its private Douyin distribution. One controller per account and device.
 */
public final class ConsoleLiveDevice {
    public interface Decision {
        void accept();
        void decline();
    }

    public interface Host {
        // Invoked on the main thread. Display the request, obtain explicit
        // consent and complete Douyin login before calling accept().
        default boolean canPrompt() { return true; }
        // Separate opt-in for preflight login. Older hosts receive only live jobs.
        default boolean supportsLogin() { return false; }
        default void confirmLogin(String label, Decision decision) { decision.decline(); }
        void confirm(String label, String title, String area, Decision decision);
        void status(String message);

        // Invoked on a worker. Use the approved hardware-push mode. Never
        // return an existing room or one created outside this request.
        Broadcast startHardwareBroadcast(String title, String area) throws Exception;
        void closeHardwareBroadcast(String openRoomId) throws Exception;
    }

    public static final class Broadcast {
        public final String room;
        public final String address;

        public Broadcast(String openRoomId, String pushUrl) {
            room = openRoomId;
            address = pushUrl;
        }
    }

    private final Host host;
    private final Resources resources;
    private final URL endpoint;
    private final String key;
    private final SharedPreferences journal;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor();
    private final AtomicBoolean running = new AtomicBoolean();
    private volatile boolean finish, closeRequested, prompting;
    private boolean closed, uncertain;
    private String id, claim, room, address;
    private long contact;

    public ConsoleLiveDevice(Context context, URL appEndpoint, String deviceKey, Host host) {
        if (!"https".equals(appEndpoint.getProtocol()) || appEndpoint.getUserInfo() != null
                || appEndpoint.getHost().isEmpty() || appEndpoint.getQuery() != null
                || appEndpoint.getRef() != null || !appEndpoint.getPath().endsWith("/v1/app")
                || !deviceKey.matches("[a-zA-Z0-9._~-]{32,256}"))
            throw new IllegalArgumentException("Invalid ConsoleLive endpoint or key");
        this.endpoint = appEndpoint;
        this.key = deviceKey;
        this.host = host;
        this.resources = context.getResources();
        journal = context.getSharedPreferences("consolelive_owner", Context.MODE_PRIVATE);
        id = journal.getString("id", "");
        room = journal.getString("room", "");
        claim = journal.getString("claim", "");
        closed = journal.getBoolean("closed", false);
        uncertain = journal.getBoolean("uncertain", false);
        closeRequested = closed || uncertain;
        if (!id.isEmpty() && (!endpoint.toExternalForm().equals(journal.getString("endpoint", ""))
                || room.isEmpty() != uncertain || claim.isEmpty() || (uncertain && closed)))
            throw new IllegalStateException("Restore the original account and endpoint first");
        contact = SystemClock.elapsedRealtime();
    }

    public void startPolling() {
        if (running.compareAndSet(false, true))
            worker.scheduleWithFixedDelay(this::tick, 0, 3, TimeUnit.SECONDS);
    }

    // Keep this instance alive until the end acknowledgement is delivered.
    public void stopPolling() {
        finish = true;
        closeRequested = true;
    }

    public void endCurrentBroadcast() {
        closeRequested = true;
    }

    // This source-only bridge must also compile in apps with a different R package.
    enum Text {
        UNKNOWN("Check Douyin to see whether the broadcast started", "开播结果未知，请在抖音核实"),
        ENDED("Broadcast request ended", "已结束本次开播请求"),
        RECEIVED("The router received the URL", "路由器已接收地址"),
        WAITING("Waiting for the router", "正在等待路由器"),
        EXPIRED("Broadcast request expired", "开播请求已失效"),
        VERIFY("Broadcast unconfirmed. Check the platform status", "未确认开播，请核实平台状态"),
        RETRY("Sending the URL or ending the broadcast will be retried", "地址回传或关播待重试"),
        LOGIN_EXPIRED("Sign-in request expired. Start again on the router", "登录请求已过期，请在路由器重新发起"),
        SIGNED_IN("Douyin sign-in confirmed. No broadcast started", "已确认抖音登录，未开播"),
        REJECTED("Sign-in request declined", "已拒绝登录请求"),
        UNCONFIRMED("Sign-in unconfirmed. Check the router", "登录结果未确认，请到路由器检查"),
        CLOSING("End of broadcast unconfirmed. Stay online and check the platform", "关播尚未确认，请保持应用在线并在平台核实"),
        UNAVAILABLE("Cannot reach the callback service", "暂时无法连接回调服务"),
        DEVICE("Device  %1$s\n\nOnly sign in and send the result to the paired router. This will not start a broadcast or request a streaming URL.", "设备  %1$s\n\n仅登录并告知已配对的路由器授权结果。本次不会开播或申请推流地址。"),
        DESTINATION("Destination  %1$s", "目标  %1$s"),
        TITLE("Preset title  %1$s", "预设标题  %1$s"),
        CATEGORY("Category  %1$s", "分区  %1$s"),
        APPROVE("If you confirm, the app will request a streaming URL for this broadcast and send it to the paired router. Keep the app online.", "确认后，应用将申请本场推流地址并交给已配对的路由器。请保持应用在线。"),
        SIGN_IN("Confirm Douyin sign-in?", "允许确认抖音登录？"),
        BROADCAST("Allow this Douyin broadcast?", "允许本场抖音直播？"),
        CONFIRM("Confirm sign-in", "确认登录"),
        ALLOW("Allow this broadcast", "授权本场"),
        DECLINE("Decline", "拒绝");

        private final String english, chinese;

        Text(String english, String chinese) {
            this.english = english;
            this.chinese = chinese;
        }

        String in(Resources resources, Object... args) {
            Locale locale = Build.VERSION.SDK_INT >= 24
                    ? resources.getConfiguration().getLocales().get(0) : Locale.getDefault();
            String value = "zh".equals(locale.getLanguage()) ? chinese : english;
            return args.length == 0 ? value : String.format(locale, value, args);
        }
    }

    private void status(Text message) {
        main.post(() -> host.status(message.in(resources)));
    }

    private JSONObject post(String op, JSONObject data) throws Exception {
        data.put("op", op);
        if (!id.isEmpty()) data.put("id", id).put("claim", claim);
        byte[] request = data.toString().getBytes(StandardCharsets.UTF_8);
        HttpsURLConnection conn = (HttpsURLConnection) endpoint.openConnection();
        try {
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(6000);
            conn.setReadTimeout(6000);
            conn.setDoOutput(true);
            conn.setRequestMethod("POST");
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("Authorization", "Bearer " + key);
            conn.setFixedLengthStreamingMode(request.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(request);
            }
            if (conn.getResponseCode() != 200) throw new IOException();
            ByteArrayOutputStream response = new ByteArrayOutputStream();
            try (InputStream in = conn.getInputStream()) {
                byte[] buf = new byte[2048];
                int count;
                while ((count = in.read(buf)) != -1) {
                    if (response.size() + count > 65536) throw new IOException();
                    response.write(buf, 0, count);
                }
            }
            JSONObject result = new JSONObject(response.toString("UTF-8"));
            if (!result.optBoolean("ok") || (!id.isEmpty() && !id.equals(result.optString("id"))))
                throw new IOException();
            return result;
        } finally {
            conn.disconnect();
        }
    }

    private boolean save() {
        // Exclude consolelive_owner.xml from host backups. No URL, account
        // login or bearer secret is persisted here.
        return journal.edit().putString("endpoint", endpoint.toExternalForm())
                .putString("id", id).putString("claim", claim)
                .putString("room", room).putBoolean("closed", closed)
                .putBoolean("uncertain", uncertain).commit();
    }

    private void clear() throws IOException {
        if (!journal.edit().clear().commit()) throw new IOException();
        address = null;
        id = claim = room = "";
        closed = closeRequested = uncertain = false;
    }

    private void closeOwned() throws Exception {
        address = null;
        if (!closed && !room.isEmpty()) {
            host.closeHardwareBroadcast(room);
            closed = true;
            save();
        }
        String op = uncertain ? "uncertain" : "ended";
        String state = post(op, new JSONObject().put("room_id", room)).getString("state");
        if (!op.equals(state) && !"expired".equals(state)) throw new IOException();
        boolean unknown = uncertain;
        clear();
        status(unknown ? Text.UNKNOWN : Text.ENDED);
    }

    private void monitor() throws Exception {
        JSONObject request = new JSONObject();
        if (address != null) request.put("room_id", room).put("push_url", address);
        String state = post(address != null ? "started" : "status", request).getString("state");
        contact = SystemClock.elapsedRealtime();
        if ("ready".equals(state) || "live".equals(state)) {
            address = null;
            status("live".equals(state) ? Text.RECEIVED : Text.WAITING);
        } else {
            closeRequested = true;
            closeOwned();
        }
    }

    private void decide(JSONObject job, boolean accepted) {
        prompting = false;
        if (finish) return;
        try {
            id = job.getString("id");
            byte[] bytes = new byte[32];
            new SecureRandom().nextBytes(bytes);
            claim = android.util.Base64.encodeToString(bytes, android.util.Base64.URL_SAFE
                    | android.util.Base64.NO_PADDING | android.util.Base64.NO_WRAP);
            if (!accepted || closeRequested) {
                post("reject", new JSONObject());
                clear();
                return;
            }
            String state = post("claim", new JSONObject()).getString("state");
            if (!"claimed".equals(state)) {
                clear();
                status(Text.EXPIRED);
                return;
            }
            if (!finish && !closeRequested) {
                // An app kill while the SDK is opening a room cannot be retried
                // automatically. Save the claim before making that one request.
                uncertain = true;
                if (!save() || finish || closeRequested) {
                    uncertain = false;
                    closeRequested = true;
                    closeOwned();
                    return;
                }
                Broadcast created = host.startHardwareBroadcast(job.optString("title"), job.optString("area"));
                if (created == null || created.room == null || created.room.isEmpty())
                    throw new IOException();
                room = created.room;
                uncertain = false;
                address = created.address;
                contact = SystemClock.elapsedRealtime();
                if (!save() || address == null || address.isEmpty()) closeRequested = true;
            }
            if (finish || closeRequested) closeOwned();
            else monitor();
        } catch (Exception failure) {
            if (uncertain) {
                closeRequested = true;
                status(Text.UNKNOWN);
            } else if (room.isEmpty()) {
                // Do not repeat a start after an ambiguous response.
                try { post("reject", new JSONObject()); } catch (Exception ignored) { }
                id = claim = "";
                status(Text.VERIFY);
            } else {
                status(Text.RETRY);
            }
        }
    }

    private void loginResult(JSONObject request, boolean approved) {
        try {
            if (finish || !id.isEmpty()) return;
            String loginId = request.getString("id");
            JSONObject result = post("login_result", new JSONObject().put("id", loginId)
                    .put("authorized", approved));
            if (!loginId.equals(result.optString("id")) ||
                    !(approved ? "ready" : "denied").equals(result.optString("state"))) {
                status(Text.LOGIN_EXPIRED);
                return;
            }
            status(approved ? Text.SIGNED_IN : Text.REJECTED);
        } catch (Exception failure) {
            status(Text.UNCONFIRMED);
        } finally {
            prompting = false;
        }
    }

    private void offer(JSONObject job, boolean loginOnly) {
        prompting = true;
        Decision decision = new Decision() {
            private final AtomicBoolean answered = new AtomicBoolean();

            private void reply(boolean approved) {
                if (!answered.compareAndSet(false, true) || finish) return;
                try {
                    worker.execute(() -> {
                        if (loginOnly) loginResult(job, approved);
                        else decide(job, approved);
                    });
                } catch (RejectedExecutionException stopped) {
                    // The host stopped polling while the SDK was returning.
                    prompting = false;
                }
            }

            @Override public void accept() { reply(true); }
            @Override public void decline() { reply(false); }
        };
        main.post(() -> {
            try {
                if (finish || !host.canPrompt()) {
                    prompting = false;
                    return;
                }
                if (loginOnly) host.confirmLogin(job.optString("label"), decision);
                else host.confirm(job.optString("label"), job.optString("title"),
                                  job.optString("area"), decision);
            } catch (RuntimeException failure) {
                decision.decline();
            }
        });
    }

    private void tick() {
        try {
            if (finish && id.isEmpty()) {
                worker.shutdown();
                return;
            }
            if (!id.isEmpty()) {
                if (closeRequested || finish) closeOwned();
                else monitor();
            } else if (!prompting) {
                closeRequested = false;
                boolean supportsLogin = host.supportsLogin();
                JSONObject tasks = post("list", new JSONObject().put("can_login", supportsLogin));
                JSONArray logins = tasks.optJSONArray("logins");
                JSONArray jobs = tasks.getJSONArray("jobs");
                if (finish) return;
                if (supportsLogin && logins != null && logins.length() > 0)
                    offer(logins.getJSONObject(0), true);
                else if (jobs.length() > 0) offer(jobs.getJSONObject(0), false);
            }
        } catch (Exception failure) {
            if (!id.isEmpty() && SystemClock.elapsedRealtime() - contact >= 70000)
                closeRequested = true;
            status(closeRequested ? Text.CLOSING : Text.UNAVAILABLE);
        }
    }
}
