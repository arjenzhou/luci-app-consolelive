package org.consolelive.display;

import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.TextUtils;
import android.text.style.ForegroundColorSpan;
import android.text.style.RelativeSizeSpan;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;

public final class OverlayService extends Service {
    private static final String CHANNEL="panel";
    private static final String RUN="org.consolelive.display.SHOW";
    private static final String STOP="org.consolelive.display.STOP";
    // The setting names a physical screen corner, independent of reading direction.
    @android.annotation.SuppressLint("RtlHardcoded")
    static final int[] CORNERS={Gravity.TOP|Gravity.RIGHT,Gravity.TOP|Gravity.LEFT,
            Gravity.BOTTOM|Gravity.RIGHT,Gravity.BOTTOM|Gravity.LEFT};
    static final int[] SIZES={15,18,22};
    static final long TEST_MS=45000;
    static final long MAX_NO_FEED=6500;
    private static final AtomicReference<Request> pending = new AtomicReference<>();
    static volatile boolean running=false;
    static volatile String status="";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private Messages history;
    private Request request;
    private WindowManager windows;
    private LinearLayout panel;
    private TextView[] labels;
    private long until;
    private long last;
    private boolean finished;
    private boolean connected;

    private static final class Request {
        final Gateway.ViewSession session;
        final int corner, size;
        Request(Gateway.ViewSession session,int corner,int size) {
            this.session=session;
            this.corner=corner;
            this.size=size;
        }
    }

    static boolean active() { return running || pending.get() != null; }

    static void begin(Context ctx, Gateway.ViewSession session, int corner, int size) {
        if (running || !Settings.canDrawOverlays(ctx) || corner<0 || corner>=CORNERS.length
                || size<0 || size>=SIZES.length) throw new IllegalStateException();
        Request next=new Request(session,corner,size);
        if (!pending.compareAndSet(null,next)) throw new IllegalStateException();
        try {
            // Credentials never cross the Android intent/binder boundary.
            if (ctx.startForegroundService(new Intent(ctx,OverlayService.class).setAction(RUN)) == null)
                throw new IllegalStateException();
        } catch (RuntimeException e) {
            pending.compareAndSet(next,null);
            throw e;
        }
    }

    static void stop(Context ctx) {
        Request skipped = pending.getAndSet(null);
        if (skipped != null && skipped.session != null)
            new Thread(skipped.session::leave, "cancel-pending-view").start();
        ctx.stopService(new Intent(ctx,OverlayService.class));
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    private void foreground(boolean test) {
        NotificationManager nm=getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL,getString(R.string.dashboard), NotificationManager.IMPORTANCE_LOW));
        int flags=PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent open=PendingIntent.getActivity(this,1,new Intent(this,MainActivity.class),flags);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,OverlayService.class).setAction(STOP),flags);
        Notification card=new Notification.Builder(this,CHANNEL).setSmallIcon(R.drawable.icon)
                .setContentTitle(getString(R.string.app_name)).setContentIntent(open)
                .setContentText(test?getString(R.string.testing):request.session.demo?getString(R.string.demo_running):getString(R.string.manage))
                .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setOngoing(true)
                .addAction(new Notification.Action.Builder(null,getString(R.string.stop),stop).build()).build();
        if (Build.VERSION.SDK_INT>=34) startForeground(12,card,ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(12,card);
    }

    @Override public int onStartCommand(Intent intent,int flags,int id) {
        if (intent==null || !RUN.equals(intent.getAction())) {
            finish(getString(R.string.overlay_closed));
            return START_NOT_STICKY;
        }
        if (request!=null || finished) return START_NOT_STICKY;
        request=pending.getAndSet(null);
        if (request==null) { stopSelf(); return START_NOT_STICKY; }
        boolean test=request.session==null;
        try {
            history=new Messages(getResources());
            foreground(test);
            if (!Settings.canDrawOverlays(this)) throw new SecurityException();
            attach();
            running=true;
            status=test?getString(R.string.test_status):request.session.demo?getString(R.string.paired_demo):getString(R.string.paired_live);
            last=SystemClock.elapsedRealtime();
            until=last+(test?TEST_MS:7200000L);
            if (!test) poll();
            else main.postDelayed(() -> finish(getString(R.string.test_end)), TEST_MS);
            check();
        } catch (RuntimeException e) {
            finish(getString(R.string.overlay_failed));
        }
        return START_NOT_STICKY;
    }

    private int dp(float v) { return Math.round(v*getResources().getDisplayMetrics().density); }

    static WindowManager.LayoutParams layout(int width,int corner,int padding) {
        int flags=WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                | WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                | WindowManager.LayoutParams.FLAG_SECURE;
        WindowManager.LayoutParams args=new WindowManager.LayoutParams(width,
                WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                flags, PixelFormat.TRANSLUCENT);
        args.gravity=CORNERS[corner];
        args.x=padding;
        args.y=padding;
        args.alpha=0.79f;
        args.setTitle("ConsoleLive");
        return args;
    }

    private void attach() {
        windows=getSystemService(WindowManager.class);
        panel=new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setVisibility(View.INVISIBLE);
        panel.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        labels=new TextView[3];
        for(int i=0;i<labels.length;i++){
            TextView row=new TextView(this);
            row.setTextColor(Color.WHITE);
            row.setTextSize(SIZES[request.size]);
            row.setTypeface(Typeface.DEFAULT_BOLD);
            row.setShadowLayer(dp(2),0,dp(1),Color.BLACK);
            row.setMaxLines(2);
            row.setEllipsize(TextUtils.TruncateAt.END);
            row.setPadding(dp(12),dp(6),dp(12),dp(6));
            GradientDrawable card=new GradientDrawable();
            card.setColor(0xEB121419);
            card.setCornerRadius(dp(9));
            row.setBackground(card);
            LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(-2,-2);
            params.gravity=CORNERS[request.corner]&Gravity.HORIZONTAL_GRAVITY_MASK;
            params.bottomMargin=dp(4);
            labels[i]=row;
            panel.addView(row,params);
        }
        int width=Math.min(dp(340), (int)(getResources().getDisplayMetrics().widthPixels*.52));
        windows.addView(panel, layout(width,request.corner,dp(22)));
    }

    private void draw(List<Messages.Line> lines) {
        if (finished) return;
        for (int i=0;i<labels.length;i++) {
            TextView label=labels[i];
            if (i>=lines.size()) {
                label.setText("");
                label.setVisibility(View.GONE);
                continue;
            }
            Messages.Line l=lines.get(i);
            SpannableStringBuilder line=new SpannableStringBuilder(l.source);
            line.setSpan(new ForegroundColorSpan(0xff5ab4ff),
                         0,line.length(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            line.setSpan(new RelativeSizeSpan(.8f),0,line.length(),Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            label.setText(line.append("  ").append(l.text));
            label.setVisibility(View.VISIBLE);
        }
        panel.setVisibility(lines.isEmpty()?View.INVISIBLE:View.VISIBLE);
    }

    private void check() {
        if (finished) return;
        long now=SystemClock.elapsedRealtime();
        if (!Settings.canDrawOverlays(this) || !getSystemService(PowerManager.class).isInteractive()
                || getSystemService(KeyguardManager.class).isKeyguardLocked()) {
            finish(getString(R.string.overlay_change));
        } else if (now>=until) {
            finish(request.session==null?getString(R.string.test_end):getString(R.string.paired_end));
        } else if (request.session==null) {
            draw(Collections.singletonList(new Messages.Line(getString(R.string.local_test),
                    getString(R.string.check_text,(until-now+999)/1000))));
        } else if (now-last>=MAX_NO_FEED) {
            finish(getString(R.string.timeout));
        }
        if (!finished) main.postDelayed(this::check,500);
    }

    private void poll() {
        if (finished) return;
        Gateway.ViewSession live=request.session;
        worker.execute(()->{
            try {
                JSONObject data=live.feed();
                long sampled=SystemClock.elapsedRealtime();
                List<Messages.Line> lines=history.current(data,sampled);
                main.post(()->{
                    if (finished) return;
                    if (sampled-last>=MAX_NO_FEED || SystemClock.elapsedRealtime()>=until) {
                        finish(getString(R.string.expired));
                        return;
                    }
                    last=sampled;
                    if (!connected && lines.isEmpty())
                        draw(Collections.singletonList(new Messages.Line(getString(R.string.board),getString(R.string.paired_wait))));
                    else draw(lines);
                    connected=true;
                    main.postDelayed(this::poll,1600);
                });
            } catch(Exception lost) {
                main.post(()->finish(getString(R.string.lost)));
            }
        });
    }

    private void finish(String reason) {
        if (finished) return;
        status=reason;
        finished=true;
        clear();
        stopSelf();
    }

    private void clear() {
        main.removeCallbacksAndMessages(null);
        if(panel!=null) {
            panel.setVisibility(View.INVISIBLE);
            panel.removeAllViews();
            try { windows.removeViewImmediate(panel); } catch(RuntimeException ignored) {}
            panel=null;
            labels=null;
        }
    }

    @Override public void onDestroy() {
        if(!finished) status=getString(R.string.overlay_closed);
        finished=true;
        running=false;
        clear();
        if(request!=null && request.session!=null) worker.execute(request.session::leave);
        request=null;
        worker.shutdown();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
