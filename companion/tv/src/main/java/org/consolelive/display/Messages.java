package org.consolelive.display;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Window contents are rebuilt from the current feed. A removed row disappears on the next poll. */
final class Messages {
    static final long LIFETIME = 11000;
    private final Map<Long,Long> deadlines = new HashMap<>();
    private long latest = -1;
    static final class Line {
        final String source;
        final String text;
        Line(String source,String text) { this.source=source; this.text=text; }
    }

    static String name(String source) {
        switch (source) {
            case "bili": return "B 站";
            case "douyin": return "抖音";
            case "ext": return "直播管理";
            case "demo": return "演示";
            default: return "";
        }
    }

    List<Line> current(JSONObject data, long now) throws JSONException {
        JSONArray rows = data.getJSONArray("rows");
        if (rows.length() > 30 || data.getInt("remain") < 0) throw new JSONException("Invalid feed");
        boolean demo = data.getBoolean("demo");
        ArrayList<Line> show = new ArrayList<>();
        Map<Long,Long> active = new HashMap<>();
        long previous = -1;
        for (int i=0;i<rows.length();i++) {
            JSONObject row=rows.getJSONObject(i);
            long id=row.getLong("id");
            if (id <= previous) throw new JSONException("Invalid row order");
            previous=id;
            String source=name(row.getString("source"));
            if (source.isEmpty() || demo != source.equals("演示")) continue;
            String text=row.getString("text").replaceAll("[\\p{Cc}\\p{Cf}]"," ").trim();
            if (text.isEmpty() || text.length()>320) continue;
            Long expires=deadlines.get(id);
            if (id>latest) expires=now+LIFETIME;
            if (expires==null || expires<=now) continue;
            active.put(id,expires);
            if (show.size()==3) show.remove(0);
            show.add(new Line(source,text));
        }
        latest=Math.max(previous,latest);
        deadlines.clear();
        deadlines.putAll(active);
        return show;
    }
}
