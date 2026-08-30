package dev.wellphone.companion;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class HistoryActivity extends Activity {
    private LinearLayout listContainer;
    private final SimpleDateFormat dateFormat = new SimpleDateFormat("MM-dd HH:mm", Locale.CHINA);

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int padding = dp(18);
        root.setPadding(padding, padding, padding, padding);
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("历史任务");
        title.setTextSize(24);
        root.addView(title);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        root.addView(actions);

        Button back = new Button(this);
        back.setText("返回");
        back.setOnClickListener(view -> finish());
        actions.addView(back, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));

        Button clear = new Button(this);
        clear.setText("清空");
        clear.setOnClickListener(view -> {
            TaskHistoryStore.clear(this);
            renderHistory();
        });
        actions.addView(clear, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));

        listContainer = new LinearLayout(this);
        listContainer.setOrientation(LinearLayout.VERTICAL);
        root.addView(listContainer);

        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        renderHistory();
    }

    private void renderHistory() {
        listContainer.removeAllViews();
        JSONArray items = TaskHistoryStore.list(this);
        if (items.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("暂无历史任务");
            empty.setTextSize(16);
            empty.setPadding(0, dp(18), 0, 0);
            listContainer.addView(empty);
            return;
        }

        for (int index = 0; index < items.length(); index++) {
            JSONObject item = items.optJSONObject(index);
            if (item == null) {
                continue;
            }
            listContainer.addView(createHistoryItem(item));
        }
    }

    private LinearLayout createHistoryItem(JSONObject item) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(0, dp(14), 0, dp(14));

        TextView meta = new TextView(this);
        meta.setText("#" + item.optString("id", "-")
                + " · " + statusLabel(item.optString("status", ""))
                + " · " + modeLabel(item.optString("mode", ""))
                + " · " + timeLabel(item));
        meta.setTextSize(14);
        box.addView(meta);

        TextView task = new TextView(this);
        task.setText(item.optString("task", ""));
        task.setTextSize(17);
        task.setTextIsSelectable(true);
        task.setPadding(0, dp(4), 0, 0);
        box.addView(task);

        String result = item.optString("result", "");
        String error = item.optString("error", "");
        String detail = result.isEmpty() ? error : result;
        if (!detail.isEmpty()) {
            TextView detailView = new TextView(this);
            detailView.setText(detail);
            detailView.setTextSize(15);
            detailView.setTextIsSelectable(true);
            detailView.setPadding(0, dp(6), 0, 0);
            box.addView(detailView);
        }

        TextView divider = new TextView(this);
        divider.setText("--------------------");
        divider.setTextSize(12);
        divider.setPadding(0, dp(8), 0, 0);
        box.addView(divider);

        return box;
    }

    private String statusLabel(String status) {
        if ("queued".equals(status)) {
            return "排队中";
        }
        if ("running".equals(status)) {
            return "运行中";
        }
        if ("done".equals(status)) {
            return "已完成";
        }
        if ("error".equals(status)) {
            return "失败";
        }
        return status.isEmpty() ? "未知" : status;
    }

    private String modeLabel(String mode) {
        return "phone".equals(mode) ? "真机虚拟屏幕" : "模拟器执行";
    }

    private String timeLabel(JSONObject item) {
        double updatedAt = item.optDouble("updated_at", 0);
        long millis = updatedAt > 0 ? (long) (updatedAt * 1000) : item.optLong("saved_at_ms", 0);
        if (millis <= 0) {
            return "";
        }
        return dateFormat.format(new Date(millis));
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
