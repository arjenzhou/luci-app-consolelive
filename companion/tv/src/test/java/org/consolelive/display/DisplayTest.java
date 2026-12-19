package org.consolelive.display;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;
import android.app.Application;
import java.nio.file.Files;
import java.nio.file.Paths;
import android.content.Intent;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.robolectric.util.ReflectionHelpers;
import java.time.Duration;
import java.util.List;
import org.junit.After;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.json.JSONArray;
import org.json.JSONObject;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.shadows.ShadowSettings;
import org.junit.Assume;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=35, qualifiers="zh-rCN")
@LooperMode(LooperMode.Mode.PAUSED)
public class DisplayTest {
    @After public void clear(){
        ShadowSettings.setCanDrawOverlays(false);
        OverlayService.running=false;
        OverlayService.status="";
    }

    private static Button find(View view,String label) {
        if (view instanceof Button && ((Button)view).getText().toString().startsWith(label)) return (Button)view;
        if (view instanceof ViewGroup) {
            ViewGroup g=(ViewGroup)view;
            for(int i=0;i<g.getChildCount();i++){
                Button found=find(g.getChildAt(i),label);
                if(found!=null)return found;
            }
        }
        return null;
    }

    @Test public void gatewayIsOnlyNumericPrivateIPv4(){
        for (String addr:new String[]{"192.168.88.1","172.31.1.1:8443","172.16.0.3:1","10.0.0.1:65535"})
            assertTrue(new Gateway.Endpoint(addr).port>0);
        for (String addr:new String[]{"127.0.0.1","192.168.99.3:0","192.168.0.1:65536","192.168.1.1/abc",
                "10.000.10.3","10.90.1.380","172.32.1.1","test.invalid","0.0.0.0","10.0.0.3@host",
                "10.0.0.1#test","https://10.90.0.1","8.8.8.8","08.8.8.8","::1"}){
            assertThrows(IllegalArgumentException.class,()->new Gateway.Endpoint(addr));
        }
        byte[] pin=new byte[32];
        pin[1]=1;pin[8]=(byte)0xab;
        assertEquals("0001 0000 0000 0000\nAB00 0000 0000 0000",Gateway.displayHash(pin));
        assertThrows(IllegalArgumentException.class,()->Gateway.displayHash(new byte[31]));
    }

    @Test public void exerciseRealPairingThroughIsolatedTLS() throws Exception {
        String dir=System.getProperty("displayFixture");
        Assume.assumeNotNull(dir);
        String endpoint="192.168.88.1:"+new String(Files.readAllBytes(Paths.get(dir,"port"))).trim();
        Gateway gateway=Gateway.probe(endpoint);
        assertEquals("192.168.88.8",gateway.local);
        assertEquals(new String(Files.readAllBytes(Paths.get(dir,"fingerprint"))),
                gateway.fingerprint().replace('\n',' '));
        Gateway invalid=new Gateway(new Gateway.Endpoint(endpoint),gateway.local,new byte[32]);
        assertThrows(Exception.class,()->invalid.pair("36371285"));
        assertThrows(Exception.class,invalid::requestDisplay);
        gateway.requestDisplay();
        Gateway.ViewSession view=gateway.pair("36371285");
        assertTrue(view.demo);
        JSONObject answer=view.feed();
        assertTrue(answer.getBoolean("demo"));
        assertFalse(new Messages(RuntimeEnvironment.getApplication().getResources()).current(answer,100).isEmpty());
        view.leave();
        assertThrows(java.io.IOException.class,view::feed);
    }

    @Test public void nonInteractiveSecureWindows(){
        for(int i=0;i<4;i++){
            WindowManager.LayoutParams args=OverlayService.layout(272,i,15);
            assertEquals(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,args.type);
            assertEquals(OverlayService.CORNERS[i],args.gravity);
            int expected=WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                |WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE|WindowManager.LayoutParams.FLAG_SECURE;
            assertEquals(expected,args.flags&expected);
            assertTrue(args.alpha<=0.8f);
        }
    }
    private JSONObject payload(int... ids) throws Exception {
        JSONArray list=new JSONArray();
        for(int id:ids)list.put(new JSONObject().put("source","bili").put("id",id).put("text","消息"+id));
        return new JSONObject().put("rows",list).put("demo",false).put("remain",500);
    }
    @Test public void externalCommentsAreVisibleOnlyInLiveFeeds() throws Exception {
        JSONObject data=payload(1,2);
        data.getJSONArray("rows").getJSONObject(0).put("source","ext");
        data.getJSONArray("rows").getJSONObject(1).put("source","unknown");
        Messages state=new Messages(RuntimeEnvironment.getApplication().getResources());
        List<Messages.Line> lines=state.current(data,0);
        assertEquals(1,lines.size());
        assertEquals("直播管理",lines.get(0).source);
        assertEquals("消息1",lines.get(0).text);
        assertTrue(state.current(payload(),1).isEmpty());
        assertTrue(state.current(data,2).isEmpty());
        assertTrue(new Messages(RuntimeEnvironment.getApplication().getResources()).current(data.put("demo",true),0).isEmpty());
    }
    @Test public void rowsAreTemporaryBoundedAndNotReplayed() throws Exception {
        Messages state=new Messages(RuntimeEnvironment.getApplication().getResources());
        List<Messages.Line> rows=state.current(payload(1,2,3,4,5),0);
        assertEquals(3,rows.size());
        assertEquals("消息3",rows.get(0).text);
        assertEquals("B 站",rows.get(0).source);
        assertTrue(state.current(payload(3,4,5),Messages.LIFETIME).isEmpty());
        assertEquals(1,state.current(payload(5,6),12000).size());
        assertTrue(state.current(payload(),12100).isEmpty());
        assertTrue(state.current(payload(6),12101).isEmpty());
        assertTrue(state.current(payload(7).put("demo",true),12103).isEmpty());
        assertThrows(Exception.class,()->state.current(payload(10,9),12104));
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void remoteCanReachControlsAndPermissionIsRequired() {
        ShadowSettings.setCanDrawOverlays(false);
        ActivityController<MainActivity> controller=Robolectric.buildActivity(MainActivity.class).setup();
        MainActivity activity=controller.get();
        View root=activity.getWindow().getDecorView();
        assertEquals(View.GONE,find(root,"允许显示").getVisibility());
        assertEquals(View.GONE,find(root,"申请连接").getVisibility());
        assertTrue(find(root,"测试独立看板").isEnabled());
        find(root,"悬浮窗").performClick();
        assertFalse(find(root,"测试悬浮窗").isEnabled());
        assertTrue(find(root,"允许显示").isFocusable());
        assertEquals(View.VISIBLE,find(root,"允许显示").getVisibility());
        assertEquals(View.GONE,find(root,"检查路由器").getVisibility());
        assertEquals(View.GONE,((TextView)ReflectionHelpers.getField(activity,"connectTitle")).getVisibility());
        assertThrows(IllegalStateException.class,()->OverlayService.begin(activity,null,0,0));
        ShadowSettings.setCanDrawOverlays(true);
        controller.pause().resume();
        assertTrue(find(root,"测试悬浮窗").isEnabled());
        assertFalse(find(root,"连接并显示").isEnabled());
        Button position=find(root,"位置");
        assertTrue(position.requestFocus());
        position.performClick();
        assertTrue(position.getText().toString().contains("左上"));
        assertTrue(find(root,"字号").requestFocus());
        assertTrue(find(root,"检查路由器").requestFocus());
        controller.pause().stop().destroy();
    }

    @Test @Config(qualifiers="zh-rCN-w360dp-h760dp-port")
    public void handheldStartsUnpaired(){
        ActivityController<MainActivity> controller=Robolectric.buildActivity(MainActivity.class).setup();
        View root=controller.get().getWindow().getDecorView();
        assertNotNull(find(root,"测试独立看板"));
        assertEquals(View.GONE,find(root,"允许显示").getVisibility());
        assertFalse(find(root,"连接并显示").isEnabled());
        assertFalse(find(root,"停止显示").isEnabled());
        controller.pause().stop().destroy();
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void appSwitchKeepsOnlyTheForegroundService() {
        ShadowSettings.setCanDrawOverlays(true);
        ActivityController<MainActivity> activity=Robolectric.buildActivity(MainActivity.class).setup();
        View root=activity.get().getWindow().getDecorView();
        find(root,"悬浮窗").performClick();
        find(root,"测试悬浮窗").performClick();
        assertFalse(find(root,"测试悬浮窗").isEnabled());
        assertTrue(find(root,"停止显示").isEnabled());
        Application app=RuntimeEnvironment.getApplication();
        Intent command=shadowOf(app).getNextStartedService();
        assertNull(command.getExtras());
        ServiceController<OverlayService> service=Robolectric.buildService(OverlayService.class,command)
                .create().startCommand(0,1);
        activity.pause().stop();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(12));
        LinearLayout view=ReflectionHelpers.getField(service.get(),"panel");
        assertTrue(OverlayService.running);
        assertEquals(View.VISIBLE,view.getVisibility());
        assertTrue(((TextView)view.getChildAt(0)).getText().toString().contains("本地测试"));
        ShadowSettings.setCanDrawOverlays(false);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertEquals(0,view.getChildCount());
        assertEquals(View.INVISIBLE,view.getVisibility());
        service.destroy();
        activity.destroy();
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void separateScreenNeedsNoPermissionAndClearsWhenLeaving() {
        ShadowSettings.setCanDrawOverlays(false);
        ActivityController<MainActivity> activity=Robolectric.buildActivity(MainActivity.class).setup();
        View root=activity.get().getWindow().getDecorView();
        assertTrue(find(root,"测试独立看板").isEnabled());
        assertTrue(find(root,"检查路由器").isEnabled());
        find(root,"测试独立看板").performClick();
        Board board=(Board)find(root,"断开并返回").getParent();
        assertTrue(board.getKeepScreenOn());
        assertTrue(((TextView)board.getChildAt(1)).getText().length()>0);
        assertFalse(OverlayService.active());
        activity.pause().stop();
        assertFalse(board.getKeepScreenOn());
        assertEquals(0,((TextView)board.getChildAt(1)).getText().length());
        assertNull(board.getParent());
        activity.destroy();
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void backLeavesTheBoardAndClearsText(){
        ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup();
        View root=c.get().getWindow().getDecorView();
        find(root,"测试独立看板").performClick();
        Board b=(Board)find(root,"断开并返回").getParent();
        c.get().onBackPressed();
        assertNull(b.getParent());
        assertEquals("",((TextView)b.getChildAt(1)).getText().toString());
        assertFalse(c.get().isFinishing());
        c.pause().stop().destroy();
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void changingDisplayModeResetsConsentAndCode(){
        ActivityController<MainActivity> c=Robolectric.buildActivity(MainActivity.class).setup();
        MainActivity a=c.get();
        View root=a.getWindow().getDecorView();
        Gateway g=new Gateway(new Gateway.Endpoint("192.168.88.1"),"192.168.88.8",new byte[32]);
        ReflectionHelpers.setField(a,"gateway",g);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(800));
        assertEquals(View.GONE,find(root,"检查路由器").getVisibility());
        assertEquals(View.GONE,find(root,"申请连接").getVisibility());
        find(root,"两边的 8 组字符").performClick();
        assertTrue(find(root,"申请连接").isEnabled());
        TextView pin=ReflectionHelpers.getField(a,"pin");
        pin.setText("12345678");
        find(root,"悬浮窗").performClick();
        assertEquals("",pin.getText().toString());
        assertNull(ReflectionHelpers.getField(a,"gateway"));
        assertEquals(View.GONE,find(root,"申请连接").getVisibility());
        find(root,"独立看板").performClick();
        assertFalse(find(root,"连接并显示").isEnabled());
        c.pause().stop().destroy();
    }

    @Test public void canCancelBeforeServiceCreated() {
        Application app=RuntimeEnvironment.getApplication();
        ShadowSettings.setCanDrawOverlays(true);
        OverlayService.begin(app,null,0,1);
        assertTrue(OverlayService.active());
        OverlayService.stop(app);
        assertFalse(OverlayService.active());
    }

    @Test @Config(qualifiers="zh-rCN-w960dp-h540dp-land-television")
    public void realFeedRendersInServiceAndClearsOnRevoke() throws Exception {
        String dir=System.getProperty("displayFixture");
        Assume.assumeNotNull(dir);
        String endpoint="192.168.88.1:"+new String(Files.readAllBytes(Paths.get(dir,"port"))).trim();
        Gateway.ViewSession view=Gateway.probe(endpoint).pair("36371285");
        Application app=RuntimeEnvironment.getApplication();
        ShadowSettings.setCanDrawOverlays(true);
        OverlayService.begin(app,view,2,1);
        Intent command=shadowOf(app).getNextStartedService();
        assertNull(command.getExtras());
        ServiceController<OverlayService> service=Robolectric.buildService(OverlayService.class,command)
                .create().startCommand(0,1);
        try {
            LinearLayout panel=ReflectionHelpers.getField(service.get(),"panel");
            for(int i=0; i<150 && panel.getVisibility()!=View.VISIBLE; i++) {
                Thread.sleep(20);
                shadowOf(Looper.getMainLooper()).idle();
            }
            assertEquals(OverlayService.status,View.VISIBLE,panel.getVisibility());
            assertTrue(((TextView)panel.getChildAt(0)).getText().toString().contains("演示"));
            Files.createFile(Paths.get(dir,"revoke"));
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(1650));
            for(int i=0; i<150 && panel.getChildCount()>0; i++) {
                Thread.sleep(20);
                shadowOf(Looper.getMainLooper()).idle();
            }
            assertTrue(OverlayService.status,OverlayService.status.contains("配对结束"));
            assertEquals(0,panel.getChildCount());
            assertEquals(View.INVISIBLE,panel.getVisibility());
        } finally { service.destroy(); }
    }

    private ServiceController<OverlayService> preview(){
        ShadowSettings.setCanDrawOverlays(true);
        Application app=RuntimeEnvironment.getApplication();
        OverlayService.begin(app,null,0,1);
        Intent command=shadowOf(app).getNextStartedService();
        assertNull(command.getExtras());
        ServiceController<OverlayService> service=Robolectric.buildService(OverlayService.class,command)
                .create().startCommand(0,1);
        assertTrue("Window was not attached: "+OverlayService.status, OverlayService.running);
        return service;
    }
    @Test public void testOverlayHasHardTimeLimit(){
        ServiceController<OverlayService> service=preview();
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(44));
        assertTrue(OverlayService.status.contains("正在测试"));
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertTrue(OverlayService.status,OverlayService.status.contains("测试结束"));
        service.destroy();
        assertFalse(OverlayService.running);
    }
    @Test public void revocationStopsTesting(){
        ServiceController<OverlayService> service=preview();
        ShadowSettings.setCanDrawOverlays(false);
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1));
        assertTrue(OverlayService.status,OverlayService.status.contains("权限变化"));
        service.destroy();
    }

    @Test @Config(qualifiers="en-rUS-w960dp-h540dp-land-television")
    public void englishPairingAndSamplesDoNotTranslateLiveChat() throws Exception {
        ActivityController<MainActivity> activity=Robolectric.buildActivity(MainActivity.class).setup();
        View root=activity.get().getWindow().getDecorView();
        assertTrue(find(root,"Check router").isEnabled());
        find(root,"Try full screen").performClick();
        Board board=(Board)find(root,"Disconnect and go back").getParent();
        assertEquals("The picture and sound are clear",((TextView)board.getChildAt(1)).getText().toString());
        activity.pause().stop().destroy();

        Messages messages=new Messages(RuntimeEnvironment.getApplication().getResources());
        JSONObject data=payload(1).put("demo",true);
        JSONObject row=data.getJSONArray("rows").getJSONObject(0);
        row.put("source","demo").put("sample",1);
        List<Messages.Line> sample=messages.current(data,0);
        assertEquals("Demo",sample.get(0).source);
        assertEquals("What a turn!",sample.get(0).text);
        row.put("sample",999);
        assertEquals("消息1",messages.current(data,1).get(0).text);
        row.put("source","bili").put("sample",1);
        assertTrue(messages.current(data,2).isEmpty());
        row.put("id",2);
        Messages.Line live=messages.current(data.put("demo",false),3).get(0);
        assertEquals("Bilibili Live",live.source);
        assertEquals("消息1",live.text);
    }
}
