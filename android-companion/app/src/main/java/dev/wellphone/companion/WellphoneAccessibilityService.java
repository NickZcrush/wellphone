package dev.wellphone.companion;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.graphics.Rect;
import android.os.Bundle;
import android.util.SparseArray;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

public class WellphoneAccessibilityService extends AccessibilityService {
    private static volatile WellphoneAccessibilityService instance;

    static WellphoneAccessibilityService getInstance() {
        return instance;
    }

    static boolean isConnected() {
        return instance != null;
    }

    @Override
    protected void onServiceConnected() {
        AccessibilityServiceInfo info = getServiceInfo();
        if (info != null) {
            info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
            info.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
            info.flags |= AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS;
            setServiceInfo(info);
        }
        instance = this;
    }

    @Override
    public void onDestroy() {
        if (instance == this) {
            instance = null;
        }
        super.onDestroy();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
    }

    @Override
    public void onInterrupt() {
    }

    Result setText(int displayId, int x, int y, String text) {
        if (displayId < 0) {
            return new Result(false, "missing display_id");
        }

        AccessibilityNodeInfo target = findEditableNode(displayId, x, y);
        if (target == null) {
            return new Result(false, "no editable node found on display " + displayId + "\n" + describeWindows());
        }

        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        boolean ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
        target.recycle();
        return new Result(ok, ok ? "ok" : "ACTION_SET_TEXT failed");
    }

    Result probeEditable(int displayId, int x, int y) {
        if (displayId < 0) {
            return new Result(false, "missing display_id");
        }
        AccessibilityNodeInfo target = findEditableNode(displayId, x, y);
        if (target == null) {
            return new Result(false, "no editable node at " + x + "," + y + " on display " + displayId);
        }
        String message = "editable at " + x + "," + y + " on display " + displayId + ": " + shortNode(target);
        target.recycle();
        return new Result(true, message);
    }

    private AccessibilityNodeInfo findEditableNode(int displayId, int x, int y) {
        List<AccessibilityNodeInfo> candidates = new ArrayList<>();
        List<AccessibilityNodeInfo> focused = new ArrayList<>();
        List<AccessibilityNodeInfo> allEditables = new ArrayList<>();
        for (AccessibilityWindowInfo window : allWindows()) {
            if (window.getDisplayId() != displayId) {
                continue;
            }
            AccessibilityNodeInfo root = window.getRoot();
            if (root == null) {
                continue;
            }
            collectEditable(root, x, y, candidates, focused, allEditables);
            root.recycle();
        }
        if (candidates.isEmpty() && !focused.isEmpty()) {
            candidates.addAll(focused);
        }
        if (candidates.isEmpty() && !allEditables.isEmpty()) {
            candidates.addAll(allEditables);
        }
        if (candidates.isEmpty()) {
            return null;
        }
        candidates.sort(Comparator.comparingInt(WellphoneAccessibilityService::area));
        AccessibilityNodeInfo best = candidates.get(0);
        best.performAction(AccessibilityNodeInfo.ACTION_FOCUS);
        return best;
    }

    String describeWindows() {
        StringBuilder out = new StringBuilder("windows:");
        for (AccessibilityWindowInfo window : allWindows()) {
            out.append("\n- display=").append(window.getDisplayId())
                    .append(" type=").append(window.getType())
                    .append(" active=").append(window.isActive())
                    .append(" focused=").append(window.isFocused());
            AccessibilityNodeInfo root = window.getRoot();
            if (root == null) {
                out.append(" root=null");
                continue;
            }
            out.append(" root=").append(shortNode(root))
                    .append(" editables=").append(countEditable(root));
            root.recycle();
        }
        return out.toString();
    }

    private List<AccessibilityWindowInfo> allWindows() {
        List<AccessibilityWindowInfo> windows = new ArrayList<>();
        SparseArray<List<AccessibilityWindowInfo>> byDisplay = getWindowsOnAllDisplays();
        if (byDisplay != null && byDisplay.size() > 0) {
            for (int i = 0; i < byDisplay.size(); i++) {
                List<AccessibilityWindowInfo> displayWindows = byDisplay.valueAt(i);
                if (displayWindows != null) {
                    windows.addAll(displayWindows);
                }
            }
        }
        if (windows.isEmpty()) {
            windows.addAll(getWindows());
        }
        return windows;
    }

    private void collectEditable(
            AccessibilityNodeInfo node,
            int x,
            int y,
            List<AccessibilityNodeInfo> coordinateMatches,
            List<AccessibilityNodeInfo> focusedMatches,
            List<AccessibilityNodeInfo> allEditables
    ) {
        if (isUsableEditable(node)) {
            AccessibilityNodeInfo copy = AccessibilityNodeInfo.obtain(node);
            allEditables.add(AccessibilityNodeInfo.obtain(node));
            if (contains(node, x, y)) {
                coordinateMatches.add(copy);
            } else if (node.isFocused() || node.isAccessibilityFocused()) {
                focusedMatches.add(copy);
            } else {
                copy.recycle();
            }
        }
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child == null) {
                continue;
            }
            collectEditable(child, x, y, coordinateMatches, focusedMatches, allEditables);
            child.recycle();
        }
    }

    private static boolean isUsableEditable(AccessibilityNodeInfo node) {
        if (!node.isEnabled()) {
            return false;
        }
        if (node.isEditable()) {
            return true;
        }
        if ((node.getActions() & AccessibilityNodeInfo.ACTION_SET_TEXT) != 0) {
            return true;
        }
        CharSequence className = node.getClassName();
        if (className != null) {
            String lower = className.toString().toLowerCase();
            return lower.contains("edittext") || lower.contains("search") || lower.contains("textfield");
        }
        return false;
    }

    private static int countEditable(AccessibilityNodeInfo node) {
        int count = isUsableEditable(node) ? 1 : 0;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child == null) {
                continue;
            }
            count += countEditable(child);
            child.recycle();
        }
        return count;
    }

    private static String shortNode(AccessibilityNodeInfo node) {
        CharSequence packageName = node.getPackageName();
        CharSequence className = node.getClassName();
        return String.valueOf(packageName) + "/" + String.valueOf(className);
    }

    private static boolean contains(AccessibilityNodeInfo node, int x, int y) {
        if (x < 0 || y < 0) {
            return true;
        }
        Rect rect = new Rect();
        node.getBoundsInScreen(rect);
        return rect.contains(x, y);
    }

    private static int area(AccessibilityNodeInfo node) {
        Rect rect = new Rect();
        node.getBoundsInScreen(rect);
        return Math.max(1, rect.width()) * Math.max(1, rect.height());
    }

    static class Result {
        final boolean ok;
        final String message;

        Result(boolean ok, String message) {
            this.ok = ok;
            this.message = message;
        }
    }
}
