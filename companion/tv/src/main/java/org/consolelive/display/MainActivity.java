package org.consolelive.display;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.RouteInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputFilter;
import android.text.InputType;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.FrameLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.TextView;
import java.net.Inet4Address;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int FG=0xfff3f5f8, MUTED=0xff8e96a4;
    private static final int[] PLACES={R.string.top_right,R.string.top_left,R.string.bottom_right,R.string.bottom_left};
    private static final int[] SCALES={R.string.small,R.string.medium,R.string.large};
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private Button permission, demo, checkHost, request, pair, stop, corner, scale;
    private TextView message, identity, state;
    private EditText host, pin;
    private CheckBox matches;
    private RadioButton standalone, overlay;
    private FrameLayout screens;
    private ScrollView page;
    private TextView purpose, connectTitle, connectHint;
    private Board board;
    private Gateway gateway;
    private boolean busy, visible;
    private int position=0, size=1, generation;
    private final Runnable updateState=this::tick;
    private int dp(int v) { return Math.round(v*getResources().getDisplayMetrics().density); }

    private GradientDrawable shape(int color) {
        GradientDrawable d=new GradientDrawable();
        d.setCornerRadius(dp(8));
        d.setColor(color);
        return d;
    }
    private void append(LinearLayout group,View item,int top) {
        LinearLayout.LayoutParams args=new LinearLayout.LayoutParams(-1,-2);
        args.topMargin=dp(top);
        group.addView(item,args);
    }
    private LinearLayout column() {
        LinearLayout layout=new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }
    private LinearLayout section(LinearLayout parent,boolean wide,boolean second) {
        LinearLayout box=column();
        LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(wide?0:-1,-2,wide?1:0);
        if(second){ if(wide)params.setMarginStart(dp(36)); else params.topMargin=dp(24); }
        parent.addView(box,params);
        return box;
    }
    private TextView text(LinearLayout parent,String str,int sp,int color,int margin) {
        TextView t=new TextView(this);
        t.setText(str);
        t.setTextSize(sp);
        t.setTextColor(color);
        t.setLineSpacing(dp(2),1);
        if(sp>=20) t.setTypeface(Typeface.DEFAULT_BOLD);
        append(parent,t,margin);
        return t;
    }
    private void style(Button b, boolean primary) {
        b.setTextSize(16);
        b.setAllCaps(false);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(46));
        b.setPadding(dp(9),dp(8),dp(9),dp(8));
        StateListDrawable colors=new StateListDrawable();
        colors.addState(new int[]{-android.R.attr.state_enabled},shape(0x08ffffff));
        colors.addState(new int[]{android.R.attr.state_focused},shape(0xffffffff));
        colors.addState(new int[]{android.R.attr.state_pressed},shape(0xffffffff));
        colors.addState(new int[]{android.R.attr.state_checked},shape(0x1f2b9bff));
        colors.addState(new int[]{},shape(primary?0xff1f8fff:0x11ffffff));
        b.setBackground(colors);
        b.setTextColor(new ColorStateList(new int[][]{{-android.R.attr.state_enabled},
                {android.R.attr.state_focused},{android.R.attr.state_pressed},{}},
                new int[]{MUTED,0xff090b0e,0xff090b0e,primary?0xff090b0e:FG}));
    }
    private Button button(LinearLayout parent,String str,boolean primary,View.OnClickListener handler) {
        Button b=new Button(this);
        b.setText(str);
        style(b,primary);
        b.setOnClickListener(handler);
        append(parent,b,9);
        return b;
    }
    private RadioButton mode(RadioGroup group, String name) {
        RadioButton choice=new RadioButton(this);
        choice.setText(name);
        choice.setId(View.generateViewId());
        choice.setSaveEnabled(false);
        style(choice,false);
        group.addView(choice,new RadioGroup.LayoutParams(-1,-2));
        return choice;
    }
    private EditText entry(LinearLayout parent, boolean code) {
        EditText e=new EditText(this);
        e.setSaveEnabled(false);
        e.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        e.setHint(code?getString(R.string.code):getString(R.string.address));
        e.setTextDirection(View.TEXT_DIRECTION_LTR);
        e.setTextSize(17);
        e.setTextColor(FG);
        e.setHintTextColor(MUTED);
        e.setSingleLine();
        e.setFilters(new InputFilter[]{new InputFilter.LengthFilter(code?8:21)});
        e.setInputType(code?InputType.TYPE_CLASS_NUMBER|InputType.TYPE_NUMBER_VARIATION_PASSWORD:
                InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        append(parent,e,7);
        return e;
    }
    private String guessGateway() {
        ConnectivityManager cm=getSystemService(ConnectivityManager.class);
        try {
            LinkProperties props=cm.getLinkProperties(cm.getActiveNetwork());
            if(props!=null) for(RouteInfo route:props.getRoutes()){
                if(route.isDefaultRoute() && route.getGateway() instanceof Inet4Address)
                    return new Gateway.Endpoint(route.getGateway().getHostAddress()).address;
            }
        } catch (RuntimeException ignored) {}
        return "";
    }
    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        boolean wide=getResources().getConfiguration().screenWidthDp>=680;
        page=new ScrollView(this);
        page.setFitsSystemWindows(true);
        page.setFillViewport(true);
        LinearLayout content=column();
        int margin=dp(wide?40:20);
        content.setPadding(margin,dp(wide?26:20),margin,dp(28));
        page.addView(content);
        TextView title=text(content,getString(R.string.title),26,FG,0);
        title.setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.emblem,0,0,0);
        title.setCompoundDrawablePadding(dp(10));
        state=text(content,"",15,MUTED,5);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        LinearLayout body=column();
        if(wide) body.setOrientation(LinearLayout.HORIZONTAL);
        append(content,body,16);
        LinearLayout first=section(body,wide,false);
        text(first,getString(R.string.display_mode),20,FG,0);
        RadioGroup modes=new RadioGroup(this);
        append(first,modes,8);
        standalone=mode(modes,getString(R.string.screen));
        overlay=mode(modes,getString(R.string.overlay_mode));
        modes.check(OverlayService.active()?overlay.getId():standalone.getId());
        purpose=text(first,getString(standalone.isChecked()?R.string.full_hint:R.string.overlay_hint),14,MUTED,8);
        permission=button(first,getString(R.string.allow_overlay),false,v->settings());
        demo=button(first,getString(standalone.isChecked()?R.string.preview:R.string.overlay),false,v->show(null));
        corner=button(first,"",false,v->{position=(position+1)%PLACES.length; labels();});
        scale=button(first,"",false,v->{size=(size+1)%SCALES.length; labels();});
        labels();
        stop=button(first,getString(R.string.stop),false,v->{
            OverlayService.stop(this);
            message.setText("");
            refresh();
        });
        LinearLayout second=section(body,wide,true);
        connectTitle=text(second,getString(R.string.connect),20,FG,0);
        connectHint=text(second,getString(R.string.first_step),14,MUTED,6);
        host=entry(second,false);
        host.setText(guessGateway());
        checkHost=button(second,getString(R.string.check),true,v->probe());
        identity=text(second,"",15,FG,8);
        identity.setTypeface(Typeface.MONOSPACE);
        identity.setTextDirection(View.TEXT_DIRECTION_LTR);
        matches=new CheckBox(this);
        matches.setText(R.string.matches);
        style(matches,false);
        matches.setSaveEnabled(false);
        matches.setOnCheckedChangeListener((v,on)->{
            if (!on) {
                pin.setText("");
                if (gateway!=null) message.setText(R.string.compare);
            } else {
                message.setText(R.string.request_hint);
            }
            refresh();
        });
        append(second,matches,4);
        request=button(second,getString(R.string.request),false,v->requestDisplay());
        pin=entry(second,true);
        pair=button(second,getString(R.string.pair),true,v->pair());
        message=text(second,"",15,FG,9);
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        text(content,getString(R.string.privacy),13,MUTED,13);
        host.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s,int start,int count,int after){}
            public void onTextChanged(CharSequence s,int start,int before,int count){}
            public void afterTextChanged(Editable s){resetIdentity();message.setText("");}
        });
        modes.setOnCheckedChangeListener((v,id)->{
            boolean full=id==standalone.getId();
            resetIdentity();
            purpose.setText(full?R.string.full_hint:R.string.overlay_hint);
            demo.setText(full?R.string.preview:R.string.overlay);
            message.setText("");
        });
        screens=new FrameLayout(this);
        screens.addView(page);
        setContentView(screens);
        refresh();
        if (OverlayService.active()) stop.requestFocus();
        else standalone.requestFocus();
    }

    private void labels() {
        corner.setText(getString(R.string.corner,getString(PLACES[position])));
        scale.setText(getString(R.string.size,getString(SCALES[size])));
    }
    private void settings() {
        try {
            Intent request=new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:"+getPackageName()));
            startActivity(request);
        } catch (RuntimeException unavailable) {
            try { startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION)); }
            catch (RuntimeException unsupported) { message.setText(R.string.unsupported); }
        }
    }
    private void resetIdentity(){
        gateway=null;
        identity.setText("");
        pin.setText("");
        matches.setChecked(false);
        refresh();
    }
    private void refresh(){
        boolean full=standalone.isChecked();
        boolean allowed=full || Settings.canDrawOverlays(this);
        boolean live=OverlayService.active();
        if (!allowed && (gateway != null || busy)) {
            ++generation;
            busy=false;
            gateway=null;
            identity.setText("");
            pin.setText("");
            matches.setChecked(false);
        }
        String label=full?"":allowed?OverlayService.status:getString(R.string.grant);
        state.setVisibility(label.isEmpty()?View.GONE:View.VISIBLE);
        if(!state.getText().toString().equals(label))state.setText(label);
        permission.setVisibility(!allowed?View.VISIBLE:View.GONE);
        boolean ready=allowed&&!busy&&!live;
        demo.setVisibility(allowed&&!live?View.VISIBLE:View.GONE);
        demo.setEnabled(ready);
        scale.setEnabled(!live&&!busy);
        standalone.setEnabled(!live&&!busy);
        overlay.setEnabled(!live&&!busy);
        corner.setVisibility(full||!allowed?View.GONE:View.VISIBLE);
        scale.setVisibility(allowed?View.VISIBLE:View.GONE);
        stop.setVisibility(live?View.VISIBLE:View.GONE);
        corner.setEnabled(!live&&!busy);
        checkHost.setEnabled(ready);
        host.setEnabled(ready);
        connectTitle.setVisibility(allowed&&!live?View.VISIBLE:View.GONE);
        connectHint.setVisibility(allowed&&!live&&gateway==null?View.VISIBLE:View.GONE);
        host.setVisibility(allowed&&!live?View.VISIBLE:View.GONE);
        checkHost.setVisibility(allowed&&!live&&gateway==null?View.VISIBLE:View.GONE);
        boolean confirm=allowed&&!live&&gateway!=null;
        identity.setVisibility(confirm?View.VISIBLE:View.GONE);
        matches.setVisibility(confirm?View.VISIBLE:View.GONE);
        matches.setEnabled(confirm&&!busy);
        boolean confirmed=confirm&&matches.isChecked();
        request.setVisibility(confirmed?View.VISIBLE:View.GONE);
        request.setEnabled(confirmed&&!busy);
        pin.setVisibility(confirmed?View.VISIBLE:View.GONE);
        pair.setVisibility(confirmed?View.VISIBLE:View.GONE);
        pin.setEnabled(confirmed&&!busy);
        pair.setEnabled(pin.isEnabled());
        stop.setEnabled(live);
    }
    private void tick(){
        if(!visible)return;
        refresh();
        main.postDelayed(updateState,750);
    }
    private void probe(){
        if (busy || OverlayService.active()) return;
        resetIdentity();
        busy=true; refresh();
        int attempt=++generation;
        String addr=host.getText().toString().trim();
        message.setText(R.string.checking);
        io.execute(()->{
            try{
                Gateway candidate=Gateway.probe(addr);
                main.post(()->{
                    if(!visible || generation!=attempt)return;
                    busy=false;
                    gateway=candidate;
                    identity.setText(getString(R.string.identity,gateway.local,gateway.fingerprint()));
                    message.setText(R.string.compare);
                    refresh();
                    matches.requestFocus();
                });
            }catch(Exception e){
                main.post(()->failed(attempt,getString(R.string.failed)));
            }
        });
    }

    private void failed(int attempt,String hint){
        if (!visible || generation!=attempt) return;
        busy=false;
        message.setText(hint);
        refresh();
    }
    private void requestDisplay() {
        if (busy || gateway==null || !matches.isChecked() || OverlayService.active()) return;
        Gateway target=gateway;
        int attempt=++generation;
        busy=true;
        refresh();
        message.setText(R.string.requesting);
        io.execute(()->{
            try {
                target.requestDisplay();
                main.post(()->{
                    if(!visible || generation!=attempt || gateway!=target)return;
                    busy=false;
                    refresh();
                    message.setText(R.string.confirm);
                    pin.requestFocus();
                });
            } catch(Exception e) {
                main.post(()->failed(attempt,getString(R.string.manual)));
            }
        });
    }
    private void pair(){
        if (busy || gateway==null || !matches.isChecked() || OverlayService.active()) return;
        String code=pin.getText().toString();
        pin.setText("");
        if(!code.matches("[0-9]{8}")){
            message.setText(R.string.enter_code); return;
        }
        int attempt=++generation;
        Gateway destination=gateway;
        busy=true; refresh();
        message.setText(R.string.pairing);
        io.execute(()->{
            try {
                Gateway.ViewSession active=destination.pair(code);
                main.post(()->{
                    if(!visible || generation!=attempt) { abandon(active);return; }
                    busy=false;
                    resetIdentity();
                    show(active);
                });
            } catch(Exception e) {
                main.post(()->failed(attempt,getString(R.string.verify)));
            }
        });
    }
    private static void abandon(Gateway.ViewSession session){
        if(session!=null) new Thread(session::leave,"release-view").start();
    }
    private void dismissBoard() {
        if(board==null)return;
        board.stop();
        screens.removeView(board);
        board=null;
        page.setVisibility(View.VISIBLE);
        if(visible) {
            refresh();
            demo.requestFocus();
            message.setText(R.string.left);
        }
    }
    private void show(Gateway.ViewSession session) {
        if (standalone.isChecked()) {
            board=new Board(this,size,io,this::dismissBoard);
            page.setVisibility(View.GONE);
            screens.addView(board);
            board.start(session);
            return;
        }
        try {
            OverlayService.begin(this,session,position,size);
            refresh();
            stop.requestFocus();
            message.setText(R.string.switch_input);
            if (Build.VERSION.SDK_INT>=33 && session!=null
                    && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED
                    && !shouldShowRequestPermissionRationale(android.Manifest.permission.POST_NOTIFICATIONS)) {
                try { requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},1); }
                catch (RuntimeException ignored) { /* Stop remains available in the activity. */ }
            }
        }catch(RuntimeException denied) {
            abandon(session);
            message.setText(R.string.service_permission);
        }
    }
    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() {
        if (board!=null) dismissBoard();
        else super.onBackPressed();
    }
    @Override protected void onResume(){super.onResume();visible=true;tick();}
    @Override protected void onPause(){
        visible=false;
        ++generation;
        busy=false;
        main.removeCallbacks(updateState);
        dismissBoard();
        resetIdentity();
        message.setText("");
        super.onPause();
    }
    @Override protected void onDestroy(){ io.shutdown();super.onDestroy(); }
}
