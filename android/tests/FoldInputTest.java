package org.ndsrecomp.sxw;

/** Host-side regression checks; run without Android SDK or a device. */
public final class FoldInputTest {
    private static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
    private static boolean overlap(FoldLayout.Box a, FoldLayout.Box b) {
        return a.l < b.r && a.r > b.l && a.t < b.b && a.b > b.t;
    }
    private static void within(FoldLayout.Box inner, FoldLayout.Box outer, String name) {
        check(inner.l >= outer.l && inner.t >= outer.t && inner.r <= outer.r && inner.b <= outer.b,
                name + " outside safe bounds");
        check(inner.width() > 0 && inner.height() > 0, name + " empty");
    }
    private static void testLayout(float width, float height, float l, float t, float r, float b,
                                   FoldLayout.Box fold, boolean separates) {
        FoldLayout layout = new FoldLayout(width, height, l, t, r, b, fold);
        FoldLayout.Box safe = new FoldLayout.Box(l, t, width-r, height-b);
        within(layout.top, safe, "top");
        within(layout.bottom, safe, "bottom");
        check(Math.abs(layout.top.width()/layout.top.height() - 4f/3f) < 0.001f, "top ratio");
        check(Math.abs(layout.bottom.width()/layout.bottom.height() - 4f/3f) < 0.001f, "bottom ratio");
        check(!overlap(layout.top, layout.bottom), "screens overlap");
        for (FoldLayout.Box key : layout.keys) {
            within(key, safe, "key");
            check(!overlap(key, layout.top) && !overlap(key, layout.bottom), "key overlaps screen");
            if (separates) check(!overlap(key, fold), "key overlaps hinge");
        }
        if (separates) {
            check(!overlap(layout.top, fold), "top overlaps hinge");
            check(!overlap(layout.bottom, fold), "bottom overlaps hinge");
        }
        InputState input = new InputState();
        FoldLayout.Box screen = layout.bottom;
        input.down(layout, 13, screen.l, screen.t);
        check(input.down() && input.x() == 0 && input.y() == 0, "top-left stylus mapping");
        input.move(layout, 13, screen.r - 0.001f, screen.b - 0.001f);
        check(input.x() == 255 && input.y() == 191, "bottom-right stylus mapping");
        input.move(layout, 13, screen.r + 50, screen.t - 50);
        check(input.x() == 255 && input.y() == 0, "stylus movement clamps");
        FoldLayout.Box a = layout.keys[0];
        input.down(layout, 22, (a.l+a.r)/2, (a.t+a.b)/2);
        check(input.down() && (input.mask() & 1) == 0, "simultaneous stylus and A");
        input.up(13);
        check(!input.down() && (input.mask() & 1) == 0, "stylus release preserves A");
        input.hardware(1, true);
        input.up(22);
        check(input.mask() == (0xfff & ~(1 << 1)), "button release preserves hardware B");
        input.hardware(1, false);
        check(input.mask() == 0xfff, "hardware key release");
        input.down(layout, 9, (screen.l+screen.r)/2, (screen.t+screen.b)/2);
        input.down(layout, 10, (a.l+a.r)/2, (a.t+a.b)/2);
        input.clear();
        check(!input.down() && input.mask() == 0xfff, "cancel or relayout releases all");
    }
    public static void main(String[] args) {
        testLayout(1080, 2400, 20, 70, 30, 80, null, false);
        testLayout(2400, 1080, 30, 20, 70, 40, null, false);
        testLayout(2208, 1840, 15, 50, 25, 55, new FoldLayout.Box(1080, 0, 1128, 1840), true);
        testLayout(2208, 1840, 15, 50, 25, 55, new FoldLayout.Box(1104, 0, 1104, 1840), true);
        testLayout(1840, 2208, 15, 50, 25, 55, new FoldLayout.Box(0, 1090, 1840, 1118), true);
        testLayout(1840, 2208, 15, 50, 25, 55, new FoldLayout.Box(0, 1104, 1840, 1104), true);
        testLayout(700, 1000, 10, 20, 10, 20, new FoldLayout.Box(0, 0, 0, 1000), false);
        System.out.println("FoldInputTest: 7 layouts and input transitions passed");
    }
}
