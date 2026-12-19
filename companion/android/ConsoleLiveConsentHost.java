package org.consolelive.bridge;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Handler;
import android.os.Looper;

import java.lang.ref.WeakReference;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Optional native confirmation UI for a single foreground host. SDK calls and
 * their exact argument types stay in the app that received the private SDK.
 */
public abstract class ConsoleLiveConsentHost implements ConsoleLiveDevice.Host {
    public interface LoginResult {
        void complete(boolean authorized);
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private WeakReference<Activity> window = new WeakReference<>(null);
    private AlertDialog dialog;

    /** Bind to the resumed activity and detach before it is destroyed. */
    public final void attach(Activity activity) {
        if (Looper.myLooper() != Looper.getMainLooper())
            throw new IllegalStateException("Attach on the UI thread");
        if (window.get() != activity && dialog != null) dialog.dismiss();
        window = new WeakReference<>(activity);
    }

    /** Use DouyinLiveApi.isAuthorized() from the approved host. */
    protected abstract boolean isAuthorized();

    /** Launch the approved login UI and deliver its result, including cancellation. */
    protected abstract void login(Activity activity, LoginResult result);

    @Override public final boolean canPrompt() {
        Activity activity = window.get();
        return activity != null && !activity.isFinishing() && !activity.isDestroyed()
                && activity.hasWindowFocus() && dialog == null;
    }

    private void authorize(Activity activity, ConsoleLiveDevice.Decision decision) {
        AtomicBoolean answered = new AtomicBoolean();
        LoginResult result = success -> {
            if (!answered.compareAndSet(false, true)) return;
            main.post(() -> {
                try {
                    if (success && isAuthorized()) decision.accept();
                    else decision.decline();
                } catch (RuntimeException failure) {
                    decision.decline();
                }
            });
        };
        try {
            if (isAuthorized()) result.complete(true);
            else login(activity, result);
        } catch (RuntimeException failure) {
            result.complete(false);
        }
    }

    @Override public final void confirm(String label, String title, String area,
                                        ConsoleLiveDevice.Decision decision) {
        prompt(label, title, area, false, decision);
    }

    @Override public final boolean supportsLogin() { return true; }

    @Override public final void confirmLogin(String label, ConsoleLiveDevice.Decision decision) {
        prompt(label, "", "", true, decision);
    }

    private void prompt(String label, String title, String area, boolean loginOnly,
                        ConsoleLiveDevice.Decision decision) {
        Activity activity = window.get();
        if (activity == null || activity.isFinishing() || activity.isDestroyed() || dialog != null) {
            decision.decline();
            return;
        }
        String details = loginOnly
                ? "设备  " + label + "\n\n仅登录并告知已配对的路由器授权结果。本次不会开播或申请推流地址。"
                : "目标  " + label
                + (title.isEmpty() ? "" : "\n预设标题  " + title)
                + (area.isEmpty() ? "" : "\n分区  " + area)
                + "\n\n确认后，应用将申请本场推流地址并交给已配对的路由器。请保持应用在线。";
        AtomicBoolean chosen = new AtomicBoolean();
        try {
            AlertDialog prompt = new AlertDialog.Builder(activity)
                    .setTitle(loginOnly ? "允许确认抖音登录？" : "允许本场抖音直播？")
                    .setMessage(details)
                    .setPositiveButton(loginOnly ? "确认登录" : "授权本场", (d, which) -> {
                        if (chosen.compareAndSet(false, true)) authorize(activity, decision);
                    })
                    .setNegativeButton("拒绝", (d, which) -> {
                        if (chosen.compareAndSet(false, true)) decision.decline();
                    })
                    .create();
            prompt.setOnDismissListener(d -> {
                if (dialog == prompt) dialog = null;
                if (chosen.compareAndSet(false, true)) decision.decline();
            });
            dialog = prompt;
            prompt.show();
        } catch (RuntimeException failure) {
            dialog = null;
            if (chosen.compareAndSet(false, true)) decision.decline();
        }
    }
}
