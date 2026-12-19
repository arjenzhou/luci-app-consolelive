package org.consolelive.display;

import android.content.Context;
import android.graphics.Typeface;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.List;
import java.util.concurrent.Executor;
import org.json.JSONObject;

/** Foreground-only display. No system windows, background service or overlay grant. */
// Only created by MainActivity with a scoped worker and disconnect callback. Never inflated.
@android.annotation.SuppressLint("ViewConstructor")
final class Board extends LinearLayout {
    private final TextView heading;
    private final TextView[] lines = new TextView[3];
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Messages messages;
    private final Executor worker;
    private final Runnable close;
    private Gateway.ViewSession session;
    private long until, last;
    private boolean stopped;

    Board(Context context, int size, Executor executor, Runnable onExit) {
        super(context);
        messages = new Messages(getResources());
        worker=executor;
        close=onExit;
        setOrientation(VERTICAL);
        setFitsSystemWindows(true);
        setBackgroundColor(0xff090a0d);
        setKeepScreenOn(true);
        int pad=Math.round(18*getResources().getDisplayMetrics().density);
        setPadding(pad,pad,pad,pad);
        heading=new TextView(context);
        heading.setTextColor(0xff8e96a4);
        heading.setTextSize(17);
        heading.setGravity(Gravity.CENTER);
        addView(heading,new LayoutParams(-1,-2));
        for(int i=0;i<lines.length;i++) {
            TextView row=new TextView(context);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setTextColor(0xfff3f5f8);
            row.setTypeface(Typeface.DEFAULT_BOLD);
            row.setTextSize(OverlayService.SIZES[size]+(getResources().getConfiguration().screenWidthDp>=680?13:6));
            row.setMaxLines(2);
            row.setEllipsize(TextUtils.TruncateAt.END);
            row.setSaveEnabled(false);
            row.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
            addView(row, new LayoutParams(-1,0,1));
            lines[i]=row;
        }
        Button end=new Button(context);
        end.setText(R.string.close);
        end.setTextSize(16);
        end.setOnClickListener(v->close.run());
        addView(end,new LayoutParams(-1,-2));
        end.requestFocus();
    }

    void start(Gateway.ViewSession active) {
        session=active;
        last=SystemClock.elapsedRealtime();
        until=last+(session==null?OverlayService.TEST_MS:7200000L);
        if (session==null) {
            lines[0].setText(R.string.sample_0);
            lines[1].setText(R.string.sample_1);
            lines[2].setText(R.string.route);
        } else {
            heading.setText(R.string.waiting);
            poll();
        }
        watch();
    }

    private void watch() {
        if (stopped) return;
        long now=SystemClock.elapsedRealtime();
        if(now>=until || (session!=null && now-last>=OverlayService.MAX_NO_FEED)) {
            close.run();
            return;
        }
        if(session==null)
            heading.setText(getResources().getString(R.string.full_demo,(until-now+999)/1000));
        main.postDelayed(this::watch,500);
    }

    private void poll() {
        if(stopped)return;
        Gateway.ViewSession active=session;
        worker.execute(()->{
            try {
                JSONObject data=active.feed();
                int remain=data.getInt("remain");
                long received=SystemClock.elapsedRealtime();
                List<Messages.Line> current=messages.current(data,received);
                main.post(()->{
                    if(stopped)return;
                    if(SystemClock.elapsedRealtime()-last>=OverlayService.MAX_NO_FEED || remain<1){
                        close.run();
                        return;
                    }
                    last=received;
                    heading.setText(getResources().getString(active.demo?R.string.full_sample:R.string.full_live,(remain+59)/60));
                    for(int i=0;i<lines.length;i++) {
                        if(i<current.size()) {
                            Messages.Line item=current.get(i);
                            lines[i].setText(getResources().getString(R.string.line,item.source,item.text));
                        } else lines[i].setText("");
                    }
                    if(current.isEmpty())lines[0].setText(R.string.waiting);
                    main.postDelayed(this::poll,1600);
                });
            } catch(Exception lost){ main.post(()->{if(!stopped)close.run();}); }
        });
    }

    void stop() {
        if(stopped)return;
        stopped=true;
        main.removeCallbacksAndMessages(null);
        setKeepScreenOn(false);
        setVisibility(INVISIBLE);
        for(TextView row:lines)row.setText("");
        if(session!=null)worker.execute(session::leave);
        session=null;
    }
}
