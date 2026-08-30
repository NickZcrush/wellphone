package dev.wellphone.companion;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.Toast;

import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

public class CommandActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        handle(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handle(intent);
    }

    private void handle(Intent intent) {
        String action = intent.getAction();
        boolean ok;
        String message;
        if ("dev.wellphone.companion.PING".equals(action)) {
            ok = WellphoneAccessibilityService.isConnected();
            message = ok ? "ok" : "accessibility service not connected";
        } else if ("dev.wellphone.companion.DUMP_WINDOWS".equals(action)) {
            WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
            ok = service != null;
            message = ok ? service.describeWindows() : "accessibility service not connected";
        } else if ("dev.wellphone.companion.PROBE_EDITABLE".equals(action)) {
            WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
            if (service == null) {
                ok = false;
                message = "accessibility service not connected";
            } else {
                int displayId = intent.getIntExtra("display_id", -1);
                int x = intent.getIntExtra("x", -1);
                int y = intent.getIntExtra("y", -1);
                WellphoneAccessibilityService.Result result = service.probeEditable(displayId, x, y);
                ok = result.ok;
                message = result.message;
            }
        } else if ("dev.wellphone.companion.SET_TEXT".equals(action)) {
            WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
            if (service == null) {
                ok = false;
                message = "accessibility service not connected";
            } else {
                int displayId = intent.getIntExtra("display_id", -1);
                int x = intent.getIntExtra("x", -1);
                int y = intent.getIntExtra("y", -1);
                String text = intent.getStringExtra("text");
                WellphoneAccessibilityService.Result result = service.setText(displayId, x, y, text != null ? text : "");
                ok = result.ok;
                message = result.message;
            }
        } else {
            ok = false;
            message = "unknown action";
        }

        writeLastResult(ok, message);
        setResult(ok ? RESULT_OK : RESULT_CANCELED);
        if (!ok) {
            Toast.makeText(this, "Wellphone: " + message, Toast.LENGTH_SHORT).show();
        }
        finish();
    }

    private void writeLastResult(boolean ok, String message) {
        String payload = "ok=" + ok + "\n" + "message=" + message + "\n";
        try (FileOutputStream out = openFileOutput("last_result.txt", MODE_PRIVATE)) {
            out.write(payload.getBytes(StandardCharsets.UTF_8));
        } catch (Exception ignored) {
        }
    }
}
