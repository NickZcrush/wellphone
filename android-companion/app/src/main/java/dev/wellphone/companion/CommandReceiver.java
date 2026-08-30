package dev.wellphone.companion;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;

public class CommandReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent.getAction();
        if ("dev.wellphone.companion.PING".equals(action)) {
            finish(WellphoneAccessibilityService.isConnected(), "ok");
            return;
        }
        if ("dev.wellphone.companion.DUMP_WINDOWS".equals(action)) {
            WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
            finish(service != null, service != null ? service.describeWindows() : "accessibility service not connected");
            return;
        }
        if ("dev.wellphone.companion.PROBE_EDITABLE".equals(action)) {
            Bundle extras = intent.getExtras();
            int displayId = extras != null ? extras.getInt("display_id", -1) : -1;
            int x = extras != null ? extras.getInt("x", -1) : -1;
            int y = extras != null ? extras.getInt("y", -1) : -1;
            WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
            if (service == null) {
                finish(false, "accessibility service not connected");
                return;
            }
            WellphoneAccessibilityService.Result result = service.probeEditable(displayId, x, y);
            finish(result.ok, result.message);
            return;
        }
        if (!"dev.wellphone.companion.SET_TEXT".equals(action)) {
            finish(false, "unknown action");
            return;
        }

        Bundle extras = intent.getExtras();
        int displayId = extras != null ? extras.getInt("display_id", -1) : -1;
        int x = extras != null ? extras.getInt("x", -1) : -1;
        int y = extras != null ? extras.getInt("y", -1) : -1;
        String text = extras != null ? extras.getString("text", "") : "";

        WellphoneAccessibilityService service = WellphoneAccessibilityService.getInstance();
        if (service == null) {
            finish(false, "accessibility service not connected");
            return;
        }
        WellphoneAccessibilityService.Result result = service.setText(displayId, x, y, text);
        finish(result.ok, result.message);
    }

    private void finish(boolean ok, String message) {
        setResultCode(ok ? 1 : 2);
        setResultData(message);
    }
}
