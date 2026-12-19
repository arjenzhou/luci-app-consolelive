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
import android.widget.ScrollView;
import android.widget.TextView;
import java.net.Inet4Address;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int FG=0xfff2f8ff, MUTED=0xffa9bfca, MINT=0xff76f1cc;
    private static final String[] PLACES={"右上","左上","右下","左下"};
    private static final String[] SCALES={"小","中","大"};
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private Button permission, demo, checkHost, pair, stop, corner, scale;
    private TextView message, identity, state;
    private EditText host, pin;
    private CheckBox matches, standalone;
    private FrameLayout screens;
    private ScrollView page;
    private TextView purpose;
    private Board board;
    private Gateway gateway;
    private boolean busy, visible;
    private int position=0, size=1, generation;
    private final Runnable updateState=this::tick;
    private int dp(int v) { return Math.round(v*getResources().getDisplayMetrics().density); }

    private GradientDrawable shape(int color,int stroke) {
        GradientDrawable d=new GradientDrawable();
        d.setCornerRadius(dp(11));
        d.setColor(color);
        if (stroke!=0) d.setStroke(dp(2),stroke);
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
    private LinearLayout card(LinearLayout parent,boolean wide,boolean second) {
        LinearLayout box=column();
        box.setBackground(shape(0xff102635,0));
        box.setPadding(dp(18),dp(15),dp(18),dp(18));
        LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(wide?0:-1,-2,wide?1:0);
        if(second){ if(wide)params.leftMargin=dp(16); else params.topMargin=dp(16); }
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
    private Button button(LinearLayout parent,String str,boolean primary,View.OnClickListener handler) {
        Button b=new Button(this);
        b.setText(str);
        b.setTextSize(16);
        b.setAllCaps(false);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(46));
        b.setPadding(dp(9),dp(8),dp(9),dp(8));
        StateListDrawable colors=new StateListDrawable();
        colors.addState(new int[]{-android.R.attr.state_enabled},shape(0xff203541,0));
        colors.addState(new int[]{android.R.attr.state_focused},shape(0xffe5fff6,MINT));
        colors.addState(new int[]{android.R.attr.state_pressed},shape(0xffbafbe6,MINT));
        colors.addState(new int[]{},shape(primary?MINT:0xff224156,0));
        b.setBackground(colors);
        b.setTextColor(new ColorStateList(new int[][]{{-android.R.attr.state_enabled},
                {android.R.attr.state_focused},{android.R.attr.state_pressed},{}},
                new int[]{0xff91a5b3,0xff071d22,0xff071d22,primary?0xff071d22:FG}));
        b.setOnClickListener(handler);
        append(parent,b,9);
        return b;
    }
    private EditText entry(LinearLayout parent, boolean code) {
        EditText e=new EditText(this);
        e.setSaveEnabled(false);
        e.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        e.setHint(code?"8 位配对码":"路由器局域网 IP，可加 HTTPS 端口");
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
        text(content,"ConsoleLive   /   本地看板",16,MINT,0);
        text(content,"游戏时看弹幕",28,FG,5);
        state=text(content,"",15,MUTED,5);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        LinearLayout body=column();
        if(wide) body.setOrientation(LinearLayout.HORIZONTAL);
        append(content,body,16);
        LinearLayout first=card(body,wide,false);
        text(first,"1   选择显示方式",20,FG,0);
        standalone=new CheckBox(this);
        standalone.setText(R.string.screen);
        standalone.setTextColor(FG);
        standalone.setSaveEnabled(false);
        standalone.setTextSize(15);
        append(first,standalone,5);
        purpose=text(first,getString(R.string.overlay_hint),14,MUTED,6);
        permission=button(first,"允许显示在其他应用上层",false,v->settings());
        demo=button(first,"测试悬浮窗 · 45 秒",true,v->show(null));
        corner=button(first,"",false,v->{position=(position+1)%PLACES.length; labels();});
        scale=button(first,"",false,v->{size=(size+1)%SCALES.length; labels();});
        labels();
        stop=button(first,"停止显示",false,v->{
            OverlayService.stop(this);
            message.setText("");
            refresh();
        });
        LinearLayout second=card(body,wide,true);
        text(second,"2   连接直播看板",20,FG,0);
        text(second,"在 LuCI 打开「直播看板」并启动演示或授权消息源。在这里核对同一网关的证书。",14,MUTED,6);
        host=entry(second,false);
        host.setText(guessGateway());
        checkHost=button(second,"检查网关",false,v->probe());
        identity=text(second,"",15,MINT,8);
        identity.setTypeface(Typeface.MONOSPACE);
        matches=new CheckBox(this);
        matches.setText(R.string.matches);
        matches.setTextColor(FG);
        matches.setTextSize(14);
        matches.setSaveEnabled(false);
        matches.setOnCheckedChangeListener((v,on)->refresh());
        append(second,matches,4);
        pin=entry(second,true);
        pair=button(second,"连接并显示",true,v->pair());
        message=text(second,"",15,0xffffd7a2,9);
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        text(content,"只在自己控制的屏幕上使用。不要录屏或再次播出弹幕。配对最长两小时，停止或关屏即清除。",13,MUTED,13);
        host.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s,int start,int count,int after){}
            public void onTextChanged(CharSequence s,int start,int before,int count){}
            public void afterTextChanged(Editable s){resetIdentity();message.setText("");}
        });
        standalone.setOnCheckedChangeListener((v,full)->{
            resetIdentity();
            purpose.setText(full?R.string.full_hint:R.string.overlay_hint);
            demo.setText(full?R.string.preview:R.string.overlay);
            message.setText("");
        });
        screens=new FrameLayout(this);
        screens.addView(page);
        setContentView(screens);
        refresh();
        if (!Settings.canDrawOverlays(this)) permission.requestFocus();
        else demo.requestFocus();
    }

    private void labels() {
        corner.setText(getString(R.string.corner,PLACES[position]));
        scale.setText(getString(R.string.size,SCALES[size]));
    }
    private void settings() {
        try {
            Intent request=new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:"+getPackageName()));
            startActivity(request);
        } catch (RuntimeException unavailable) {
            try { startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION)); }
            catch (RuntimeException unsupported) { message.setText("设备未提供悬浮窗设置，可在另一块屏幕使用独立看板。"); }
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
        if (!allowed && gateway != null) {
            gateway=null;
            identity.setText("");
            pin.setText("");
            matches.setChecked(false);
        }
        String note=OverlayService.status;
        String label=note.isEmpty()?(allowed?"已获悬浮窗权限，请先测试。":"请在系统设置中授权悬浮窗。"):note;
        if (full) label="独立看板只在此应用内显示。";
        if(!state.getText().toString().equals(label))state.setText(label);
        permission.setVisibility(!allowed?View.VISIBLE:View.GONE);
        boolean ready=allowed&&!busy&&!live;
        demo.setEnabled(ready);
        scale.setEnabled(!live&&!busy);
        standalone.setEnabled(!live&&!busy);
        corner.setVisibility(full?View.GONE:View.VISIBLE);
        stop.setVisibility(full?View.GONE:View.VISIBLE);
        corner.setEnabled(!live&&!busy);
        checkHost.setEnabled(ready);
        host.setEnabled(!busy&&!live);
        boolean confirm=ready&&gateway!=null;
        matches.setVisibility(confirm?View.VISIBLE:View.GONE);
        pin.setEnabled(confirm&&matches.isChecked());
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
        message.setText("正在读取网关证书…");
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
                main.post(()->failed(attempt,"连接失败。检查局域网 IPv4、HTTPS 端口、时间和证书。"));
            }
        });
    }

    private void failed(int attempt,String hint){
        if (!visible || generation!=attempt) return;
        busy=false;
        message.setText(hint);
        refresh();
    }
    private void pair(){
        if (busy || gateway==null || !matches.isChecked() || OverlayService.active()) return;
        String code=pin.getText().toString();
        pin.setText("");
        if(!code.matches("[0-9]{8}")){
            message.setText("请输入 8 位数字配对码。"); return;
        }
        int attempt=++generation;
        Gateway destination=gateway;
        busy=true; refresh();
        message.setText("正在配对…");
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
                main.post(()->failed(attempt,"配对未完成，请重新核对证书、本机地址和配对码。"));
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
            message.setText("已退出独立看板。若连接中断，请重新配对。");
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
            message.setText("现在可以切换输入源或返回串流应用。");
            if (Build.VERSION.SDK_INT>=33 && session!=null
                    && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED
                    && !shouldShowRequestPermissionRationale(android.Manifest.permission.POST_NOTIFICATIONS)) {
                try { requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},1); }
                catch (RuntimeException ignored) { /* Stop remains available in the activity. */ }
            }
        }catch(RuntimeException denied) {
            abandon(session);
            message.setText("请先授权悬浮窗，并检查系统是否允许前台服务。");
        }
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
