package org.ndsrecomp.sxw;

import java.util.HashMap;
import java.util.Map;

/** UI-thread-owned DS input state. A pointer keeps its stylus role until release. */
final class InputState {
    private final Map<Integer, Integer> roles = new HashMap<>();
    private int stylus = -1, x, y, hardwareMask = 0xfff;

    void clear() { roles.clear(); stylus = -1; hardwareMask = 0xfff; }
    void hardware(int key, boolean down) {
        if (down) hardwareMask &= ~(1 << key); else hardwareMask |= 1 << key;
    }
    private static int keyAt(FoldLayout layout, float x, float y) {
        for (int i = 0; i < layout.keys.length; i++)
            if (layout.keys[i].contains(x, y)) return i;
        return -2;
    }
    private void stylusAt(FoldLayout layout, float px, float py) {
        FoldLayout.Box box = layout.bottom;
        x = Math.max(0, Math.min(255, (int)((px-box.l)*256/Math.max(1,box.width()))));
        y = Math.max(0, Math.min(191, (int)((py-box.t)*192/Math.max(1,box.height()))));
    }
    void down(FoldLayout layout, int id, float px, float py) {
        if (stylus == -1 && layout.bottom.contains(px, py)) {
            stylus = id; roles.put(id, -1); stylusAt(layout, px, py);
        } else roles.put(id, keyAt(layout, px, py));
    }
    void move(FoldLayout layout, int id, float px, float py) {
        if (id == stylus) stylusAt(layout, px, py);
        else if (roles.containsKey(id)) roles.put(id, keyAt(layout, px, py));
    }
    void up(int id) { roles.remove(id); if (id == stylus) stylus = -1; }
    int mask() {
        int result = hardwareMask;
        for (int role : roles.values()) if (role >= 0) result &= ~(1 << role);
        return result;
    }
    int x() { return x; }
    int y() { return y; }
    boolean down() { return stylus != -1; }
}
