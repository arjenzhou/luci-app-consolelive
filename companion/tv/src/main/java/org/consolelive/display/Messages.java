package org.consolelive.display;

import android.content.res.Resources;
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

    private final Resources resources;
    private static final int[] SAMPLES = {
        R.string.sample_0, R.string.sample_1, R.string.sample_2, R.string.sample_3,
        R.string.sample_4, R.string.sample_5, R.string.sample_6, R.string.sample_7
    };

    Messages(Resources resources) { this.resources = resources; }

    private String name(String source) {
        switch (source) {
            case "bili": return resources.getString(R.string.bili);
            case "douyin": return resources.getString(R.string.douyin);
            case "ext": return resources.getString(R.string.management);
            case "demo": return resources.getString(R.string.demo);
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
            String key=row.getString("source");
            String source=name(key);
            if (source.isEmpty() || demo != key.equals("demo")) continue;
            String text=row.getString("text").replaceAll("[\\p{Cc}\\p{Cf}]"," ").trim();
            if (text.isEmpty() || text.length()>320) continue;
            if (demo && row.opt("sample") instanceof Integer) {
                int sample=row.getInt("sample");
                if (sample>=0 && sample<SAMPLES.length) text=resources.getString(SAMPLES[sample]);
            }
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
