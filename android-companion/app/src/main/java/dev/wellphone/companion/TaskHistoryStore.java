package dev.wellphone.companion;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

public final class TaskHistoryStore {
    private static final String PREFS_NAME = "wellphone_task_history";
    private static final String KEY_ITEMS = "items";
    private static final int MAX_ITEMS = 50;

    private TaskHistoryStore() {
    }

    public static synchronized JSONArray list(Context context) {
        return readArray(context);
    }

    public static synchronized void clear(Context context) {
        prefs(context).edit().remove(KEY_ITEMS).apply();
    }

    public static synchronized void upsert(Context context, JSONObject taskJson) {
        if (taskJson == null) {
            return;
        }
        String id = taskJson.optString("id", "");
        if (id.isEmpty()) {
            return;
        }

        JSONArray current = readArray(context);
        JSONArray next = new JSONArray();
        next.put(sanitize(taskJson));

        for (int index = 0; index < current.length() && next.length() < MAX_ITEMS; index++) {
            JSONObject item = current.optJSONObject(index);
            if (item == null || id.equals(item.optString("id", ""))) {
                continue;
            }
            next.put(item);
        }

        prefs(context).edit().putString(KEY_ITEMS, next.toString()).apply();
    }

    private static JSONObject sanitize(JSONObject taskJson) {
        JSONObject out = new JSONObject();
        try {
            out.put("id", taskJson.optString("id", ""));
            out.put("task", taskJson.optString("task", ""));
            out.put("mode", taskJson.optString("mode", ""));
            out.put("status", taskJson.optString("status", ""));
            out.put("result", taskJson.optString("result", ""));
            out.put("error", taskJson.optString("error", ""));
            out.put("created_at", taskJson.optDouble("created_at", 0));
            out.put("updated_at", taskJson.optDouble("updated_at", 0));
            out.put("saved_at_ms", System.currentTimeMillis());
        } catch (Exception ignored) {
        }
        return out;
    }

    private static JSONArray readArray(Context context) {
        String raw = prefs(context).getString(KEY_ITEMS, "[]");
        try {
            return new JSONArray(raw);
        } catch (Exception ignored) {
            return new JSONArray();
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE);
    }
}
