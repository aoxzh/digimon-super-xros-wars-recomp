package org.ndsrecomp.sxw;

/** Window-local geometry, independent of Android so it can be tested on the host. */
final class FoldLayout {
    static final class Box {
        final float l, t, r, b;
        Box(float l, float t, float r, float b) { this.l=l; this.t=t; this.r=r; this.b=b; }
        float width() { return Math.max(0, r-l); }
        float height() { return Math.max(0, b-t); }
        boolean contains(float x, float y) { return x >= l && x < r && y >= t && y < b; }
    }
    final Box top, bottom;
    final Box[] keys = new Box[12];
    static final int[] LEFT = {9, 6, 2, 5, 7, 4};
    static final int[] RIGHT = {11, 10, 8, 1, 0, 3};

    private static Box fit(Box region) {
        float w = Math.min(region.width(), region.height() * 4f / 3f);
        float h = w * 3f / 4f;
        float x = region.l + (region.width()-w)/2;
        float y = region.t + (region.height()-h)/2;
        return new Box(x, y, x+w, y+h);
    }
    private void grid(Box zone, int[] ids) {
        float cw=zone.width()/3, ch=zone.height()/2;
        for (int i=0; i<6; ++i) {
            float x=zone.l+(i%3)*cw, y=zone.t+(i/3)*ch;
            float inset=Math.min(cw,ch)*0.07f;
            keys[ids[i]]=new Box(x+inset,y+inset,x+cw-inset,y+ch-inset);
        }
    }
    FoldLayout(float width, float height, float il, float it, float ir, float ib, Box fold) {
        Box safe = new Box(il, it, Math.max(il, width-ir), Math.max(it, height-ib));
        Box first=null, second=null;
        boolean vertical=false;
        if (fold != null && fold.r >= safe.l && fold.l <= safe.r && fold.b >= safe.t && fold.t <= safe.b) {
            vertical = fold.height() >= fold.width();
            if (vertical && fold.l > safe.l && fold.r < safe.r) {
                first=new Box(safe.l,safe.t,fold.l,safe.b);
                second=new Box(fold.r,safe.t,safe.r,safe.b);
            } else if (!vertical && fold.t > safe.t && fold.b < safe.b) {
                first=new Box(safe.l,safe.t,safe.r,fold.t);
                second=new Box(safe.l,fold.b,safe.r,safe.b);
            }
        }
        if (first != null && vertical) {
            float splitA=first.t+first.height()*0.67f, splitB=second.t+second.height()*0.67f;
            top=fit(new Box(first.l,first.t,first.r,splitA));
            bottom=fit(new Box(second.l,second.t,second.r,splitB));
            grid(new Box(first.l,splitA,first.r,first.b),LEFT);
            grid(new Box(second.l,splitB,second.r,second.b),RIGHT);
        } else if (first != null) {
            float split=second.t+second.height()*0.64f;
            top=fit(first);
            bottom=fit(new Box(second.l,second.t,second.r,split));
            float mid=(second.l+second.r)/2;
            grid(new Box(second.l,split,mid,second.b),LEFT);
            grid(new Box(mid,split,second.r,second.b),RIGHT);
        } else {
            float split=safe.t+safe.height()*0.68f;
            if (safe.width() > safe.height()) {
                float mid=(safe.l+safe.r)/2;
                top=fit(new Box(safe.l,safe.t,mid,split));
                bottom=fit(new Box(mid,safe.t,safe.r,split));
            } else {
                float mid=(safe.t+split)/2;
                top=fit(new Box(safe.l,safe.t,safe.r,mid));
                bottom=fit(new Box(safe.l,mid,safe.r,split));
            }
            float mid=(safe.l+safe.r)/2;
            grid(new Box(safe.l,split,mid,safe.b),LEFT);
            grid(new Box(mid,split,safe.r,safe.b),RIGHT);
        }
    }
}
