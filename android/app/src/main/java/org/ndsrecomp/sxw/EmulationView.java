package org.ndsrecomp.sxw;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.os.Build;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;

final class EmulationView extends View {
    private static native void nativeInput(int mask, int x, int y, boolean down);
    private static final String[] LABELS = {"A","B","SELECT","START","→","←","↑","↓","R","L","X","Y"};
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Bitmap top = Bitmap.createBitmap(256,192,Bitmap.Config.ARGB_8888);
    private final Bitmap bottom = Bitmap.createBitmap(256,192,Bitmap.Config.ARGB_8888);
    private final Object frameLock = new Object();
    private final InputState input = new InputState();
    private FoldLayout.Box fold;
    private FoldLayout layout;
    private float il,it,ir,ib;
    private AudioTrack audio;

    EmulationView(Context context) {
        super(context);
        setFocusable(true);
        setFocusableInTouchMode(true);
        int rate = 33513982 / 1024;
        int size = Math.max(16384, AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT));
        try {
            audio = new AudioTrack.Builder()
                    .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_GAME).setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                    .setAudioFormat(new AudioFormat.Builder().setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                    .setBufferSizeInBytes(size).setTransferMode(AudioTrack.MODE_STREAM).build();
            audio.play();
        } catch (RuntimeException e) { audio = null; }
    }
    void closeAudio() { if (audio != null) { audio.release(); audio=null; } }
    void setInsets(int l,int t,int r,int b) {
        if (il == l && it == t && ir == r && ib == b) return;
        il=l; it=t; ir=r; ib=b; relayout();
    }
    void setFold(FoldLayout.Box value) {
        if (fold == value || (fold != null && value != null && fold.l == value.l &&
                fold.t == value.t && fold.r == value.r && fold.b == value.b)) return;
        fold=value; relayout();
    }
    @Override protected void onSizeChanged(int w,int h,int oldw,int oldh) { relayout(); }
    private void relayout() {
        if (getWidth() <= 0 || getHeight() <= 0) return;
        clearInput();
        layout=new FoldLayout(getWidth(),getHeight(),il,it,ir,ib,fold);
        invalidate();
    }
    void clearInput() {
        input.clear(); nativeInput(0xfff,0,0,false);
    }
    public void onNativeFrame(int[] a,int[] b,short[] samples,int sampleCount) {
        synchronized (frameLock) {
            top.setPixels(a,0,256,0,0,256,192);
            bottom.setPixels(b,0,256,0,0,256,192);
        }
        AudioTrack track = audio;
        if (track != null && sampleCount > 0) {
            try { track.write(samples,0,sampleCount,AudioTrack.WRITE_NON_BLOCKING); }
            catch (IllegalStateException ignored) { }
        }
        postInvalidateOnAnimation();
    }
    private static RectF rect(FoldLayout.Box b) { return new RectF(b.l,b.t,b.r,b.b); }
    @Override protected void onDraw(Canvas canvas) {
        canvas.drawColor(Color.BLACK);
        if (layout == null) return;
        synchronized (frameLock) {
            paint.setColor(Color.WHITE); paint.setFilterBitmap(false);
            canvas.drawBitmap(top,null,rect(layout.top),paint);
            canvas.drawBitmap(bottom,null,rect(layout.bottom),paint);
        }
        for (int i=0;i<layout.keys.length;i++) {
            FoldLayout.Box b=layout.keys[i];
            paint.setColor(Color.rgb(55,59,68)); canvas.drawRoundRect(rect(b),12,12,paint);
            paint.setColor(Color.WHITE); paint.setTextAlign(Paint.Align.CENTER);
            paint.setTextSize(Math.min(b.height()*0.38f,b.width()/(LABELS[i].length()*0.65f)));
            canvas.drawText(LABELS[i],(b.l+b.r)/2,(b.t+b.b)/2-(paint.ascent()+paint.descent())/2,paint);
        }
    }
    private void publish() { nativeInput(input.mask(),input.x(),input.y(),input.down()); }
    @Override public boolean onTouchEvent(MotionEvent e) {
        if (layout == null) return false;
        int action=e.getActionMasked(), index=e.getActionIndex();
        if (action == MotionEvent.ACTION_CANCEL) { clearInput(); return true; }
        if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_POINTER_DOWN) {
            input.down(layout,e.getPointerId(index),e.getX(index),e.getY(index));
        }
        if (action == MotionEvent.ACTION_MOVE) {
            for (int i=0;i<e.getPointerCount();i++) {
                input.move(layout,e.getPointerId(i),e.getX(i),e.getY(i));
            }
        }
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_POINTER_UP) {
            input.up(e.getPointerId(index));
        }
        publish();
        return true;
    }
    private int keyCode(int code) {
        switch(code) {
            case KeyEvent.KEYCODE_BUTTON_A: return 0; case KeyEvent.KEYCODE_BUTTON_B: return 1;
            case KeyEvent.KEYCODE_BUTTON_SELECT: return 2; case KeyEvent.KEYCODE_BUTTON_START: return 3;
            case KeyEvent.KEYCODE_DPAD_RIGHT: return 4; case KeyEvent.KEYCODE_DPAD_LEFT: return 5;
            case KeyEvent.KEYCODE_DPAD_UP: return 6; case KeyEvent.KEYCODE_DPAD_DOWN: return 7;
            case KeyEvent.KEYCODE_BUTTON_R1: return 8; case KeyEvent.KEYCODE_BUTTON_L1: return 9;
            case KeyEvent.KEYCODE_BUTTON_X: return 10; case KeyEvent.KEYCODE_BUTTON_Y: return 11;
            default: return -1;
        }
    }
    @Override public boolean onKeyDown(int code, KeyEvent event) {
        int k=keyCode(code); if(k<0) return super.onKeyDown(code,event);
        input.hardware(k,true); publish(); return true;
    }
    @Override public boolean onKeyUp(int code, KeyEvent event) {
        int k=keyCode(code); if(k<0) return super.onKeyUp(code,event);
        input.hardware(k,false); publish(); return true;
    }
    @Override protected void onFocusChanged(boolean gain,int direction,android.graphics.Rect previouslyFocusedRect) {
        super.onFocusChanged(gain,direction,previouslyFocusedRect); if(!gain) clearInput();
    }
}
