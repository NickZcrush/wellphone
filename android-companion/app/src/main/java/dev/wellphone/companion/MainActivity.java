package dev.wellphone.companion;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.view.inputmethod.InputMethodManager;
import android.content.Context;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private static final String DEFAULT_SERVER_URL = "http://127.0.0.1:8766";
    private static final String DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4";
    private static final String DEFAULT_MODEL = "autoglm-phone";

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService executor = Executors.newSingleThreadExecutor();

    private EditText serverUrlInput;
    private EditText baseUrlInput;
    private EditText modelInput;
    private EditText apiKeyInput;
    private EditText taskInput;
    private RadioGroup modeGroup;
    private RadioButton emulatorModeButton;
    private RadioButton phoneModeButton;
    private Button sendButton;
    private TextView statusView;
    private TextView resultView;
    private String currentTaskId;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        SharedPreferences prefs = getSharedPreferences("wellphone", MODE_PRIVATE);

        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int padding = dp(18);
        root.setPadding(padding, padding, padding, padding);
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("Wellphone");
        title.setTextSize(24);
        root.addView(title);

        serverUrlInput = new EditText(this);
        serverUrlInput.setSingleLine(true);
        serverUrlInput.setText(prefs.getString("server_url", DEFAULT_SERVER_URL));
        serverUrlInput.setHint("Server URL");
        root.addView(serverUrlInput);

        baseUrlInput = new EditText(this);
        baseUrlInput.setSingleLine(true);
        baseUrlInput.setText(prefs.getString("base_url", DEFAULT_BASE_URL));
        baseUrlInput.setHint("兼容接口地址");
        root.addView(baseUrlInput);

        modelInput = new EditText(this);
        modelInput.setSingleLine(true);
        modelInput.setText(prefs.getString("model", DEFAULT_MODEL));
        modelInput.setHint("模型名");
        root.addView(modelInput);

        apiKeyInput = new EditText(this);
        apiKeyInput.setSingleLine(true);
        apiKeyInput.setText(prefs.getString("api_key", ""));
        apiKeyInput.setHint("API Key");
        apiKeyInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        root.addView(apiKeyInput);

        taskInput = new EditText(this);
        taskInput.setMinLines(4);
        taskInput.setGravity(android.view.Gravity.TOP);
        taskInput.setHint("输入任务");
        root.addView(taskInput);

        modeGroup = new RadioGroup(this);
        modeGroup.setOrientation(RadioGroup.VERTICAL);
        emulatorModeButton = new RadioButton(this);
        emulatorModeButton.setText("模拟器执行");
        emulatorModeButton.setId(1001);
        phoneModeButton = new RadioButton(this);
        phoneModeButton.setText("真机虚拟屏幕");
        phoneModeButton.setId(1002);
        modeGroup.addView(emulatorModeButton);
        modeGroup.addView(phoneModeButton);
        String savedMode = prefs.getString("mode", "emulator");
        modeGroup.check("phone".equals(savedMode) ? phoneModeButton.getId() : emulatorModeButton.getId());
        root.addView(modeGroup);

        sendButton = new Button(this);
        sendButton.setText("发送任务");
        sendButton.setOnClickListener(view -> submitTask());
        root.addView(sendButton);

        Button settings = new Button(this);
        settings.setText("打开无障碍设置");
        settings.setOnClickListener(view -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        root.addView(settings);

        Button refresh = new Button(this);
        refresh.setText("刷新最近结果");
        refresh.setOnClickListener(view -> refreshLatest());
        root.addView(refresh);

        Button history = new Button(this);
        history.setText("历史任务");
        history.setOnClickListener(view -> startActivity(new Intent(this, HistoryActivity.class)));
        root.addView(history);

        statusView = new TextView(this);
        statusView.setText("就绪");
        statusView.setTextSize(16);
        root.addView(statusView);

        resultView = new TextView(this);
        resultView.setTextSize(15);
        resultView.setTextIsSelectable(true);
        root.addView(resultView);

        setContentView(scroll);
    }

    @Override
    protected void onDestroy() {
        executor.shutdownNow();
        super.onDestroy();
    }

    private void submitTask() {
        String serverUrl = normalizedServerUrl();
        String baseUrl = normalizedBaseUrl();
        String rawModel = modelInput.getText().toString().trim();
        String model = rawModel.isEmpty() ? DEFAULT_MODEL : rawModel;
        String apiKey = apiKeyInput.getText().toString().trim();
        String task = taskInput.getText().toString().trim();
        if (task.isEmpty()) {
            statusView.setText("请输入任务");
            return;
        }
        if (apiKey.isEmpty()) {
            statusView.setText("请输入 API Key");
            return;
        }
        String mode = selectedMode();
        String modeLabel = modeLabel(mode);
        getSharedPreferences("wellphone", MODE_PRIVATE)
                .edit()
                .putString("server_url", serverUrl)
                .putString("base_url", baseUrl)
                .putString("model", model)
                .putString("api_key", apiKey)
                .putString("mode", mode)
                .apply();
        hideKeyboard();
        sendButton.setEnabled(false);
        statusView.setText("发送中：" + modeLabel);
        resultView.setText("");

        executor.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("task", task);
                payload.put("mode", mode);
                payload.put("base_url", baseUrl);
                payload.put("model", model);
                payload.put("api_key", apiKey);
                JSONObject response = requestJson("POST", serverUrl + "/tasks", payload.toString());
                if (!response.optBoolean("ok")) {
                    throw new RuntimeException(response.optString("error", "发送失败"));
                }
                JSONObject taskJson = response.getJSONObject("task");
                TaskHistoryStore.upsert(this, taskJson);
                currentTaskId = taskJson.getString("id");
                runOnUiThread(() -> statusView.setText("任务已提交 #" + currentTaskId + " · " + modeLabel(taskJson.optString("mode"))));
                pollTask(serverUrl, currentTaskId);
            } catch (Exception exc) {
                runOnUiThread(() -> {
                    sendButton.setEnabled(true);
                    statusView.setText("发送失败：" + exc.getMessage());
                });
            }
        });
    }

    private void refreshLatest() {
        String serverUrl = normalizedServerUrl();
        getSharedPreferences("wellphone", MODE_PRIVATE).edit().putString("server_url", serverUrl).apply();
        statusView.setText("刷新中...");
        executor.execute(() -> {
            try {
                JSONObject response = requestJson("GET", serverUrl + "/tasks/latest", null);
                JSONObject taskJson = response.optJSONObject("task");
                runOnUiThread(() -> renderTask(taskJson));
            } catch (Exception exc) {
                runOnUiThread(() -> statusView.setText("刷新失败：" + exc.getMessage()));
            }
        });
    }

    private void pollTask(String serverUrl, String taskId) {
        mainHandler.postDelayed(() -> executor.execute(() -> {
            try {
                JSONObject response = requestJson("GET", serverUrl + "/tasks/" + taskId, null);
                JSONObject taskJson = response.getJSONObject("task");
                runOnUiThread(() -> renderTask(taskJson));
                String status = taskJson.optString("status");
                if ("queued".equals(status) || "running".equals(status)) {
                    pollTask(serverUrl, taskId);
                }
            } catch (Exception exc) {
                runOnUiThread(() -> {
                    sendButton.setEnabled(true);
                    statusView.setText("轮询失败：" + exc.getMessage());
                });
            }
        }), 2000);
    }

    private void renderTask(JSONObject taskJson) {
        if (taskJson == null) {
            statusView.setText("暂无任务");
            resultView.setText("");
            sendButton.setEnabled(true);
            return;
        }
        String status = taskJson.optString("status");
        String id = taskJson.optString("id");
        String mode = modeLabel(taskJson.optString("mode"));
        TaskHistoryStore.upsert(this, taskJson);
        if ("queued".equals(status)) {
            statusView.setText("排队中 #" + id + " · " + mode);
            sendButton.setEnabled(false);
            return;
        }
        if ("running".equals(status)) {
            statusView.setText("运行中 #" + id + " · " + mode);
            sendButton.setEnabled(false);
            return;
        }
        if ("done".equals(status)) {
            statusView.setText("已完成 #" + id + " · " + mode);
            resultView.setText(taskJson.optString("result"));
            sendButton.setEnabled(true);
            return;
        }
        if ("error".equals(status)) {
            statusView.setText("失败 #" + id + " · " + mode);
            resultView.setText(taskJson.optString("error"));
            sendButton.setEnabled(true);
            return;
        }
        statusView.setText(status + " #" + id + " · " + mode);
        sendButton.setEnabled(true);
    }

    private String selectedMode() {
        return modeGroup.getCheckedRadioButtonId() == phoneModeButton.getId() ? "phone" : "emulator";
    }

    private String modeLabel(String mode) {
        return "phone".equals(mode) ? "真机虚拟屏幕" : "模拟器执行";
    }

    private JSONObject requestJson(String method, String url, String body) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setRequestMethod(method);
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(10000);
        connection.setRequestProperty("Accept", "application/json");
        if (body != null) {
            byte[] data = body.getBytes(StandardCharsets.UTF_8);
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            connection.setRequestProperty("Content-Length", String.valueOf(data.length));
            try (OutputStream output = connection.getOutputStream()) {
                output.write(data);
            }
        }
        int code = connection.getResponseCode();
        InputStream stream = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
        String text = readAll(stream);
        if (code >= 400) {
            String message = text;
            try {
                message = new JSONObject(text).optString("error", text);
            } catch (Exception ignored) {
            }
            throw new RuntimeException(message);
        }
        return new JSONObject(text);
    }

    private String readAll(InputStream stream) throws Exception {
        if (stream == null) {
            return "";
        }
        StringBuilder out = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                out.append(line);
            }
        }
        return out.toString();
    }

    private String normalizedServerUrl() {
        String value = serverUrlInput.getText().toString().trim();
        if (value.endsWith("/")) {
            return value.substring(0, value.length() - 1);
        }
        return value.isEmpty() ? DEFAULT_SERVER_URL : value;
    }

    private String normalizedBaseUrl() {
        String value = baseUrlInput.getText().toString().trim();
        if (value.endsWith("/")) {
            return value.substring(0, value.length() - 1);
        }
        return value.isEmpty() ? DEFAULT_BASE_URL : value;
    }

    private void hideKeyboard() {
        InputMethodManager manager = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
        if (manager != null && taskInput.getWindowToken() != null) {
            manager.hideSoftInputFromWindow(taskInput.getWindowToken(), 0);
        }
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
