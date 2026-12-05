package org.ndsrecomp.sxw;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Rect;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.core.util.Consumer;
import androidx.window.java.layout.WindowInfoTrackerCallbackAdapter;
import androidx.window.layout.DisplayFeature;
import androidx.window.layout.FoldingFeature;
import androidx.window.layout.WindowInfoTracker;
import androidx.window.layout.WindowLayoutInfo;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.security.MessageDigest;
import java.util.Locale;

public final class MainActivity extends Activity {
    private static final int OPEN_ROM = 7;
    static { System.loadLibrary("nds_runner"); }
    private static native int nativeRun(String dataDirectory, EmulationView view);
    private static native void nativePrepare();
    private static native void nativePause(boolean paused);
    private static native void nativeStop();

    // The runner is not reentrant: its dispatch registry and other native
    // globals live for the entire process. One process must run at most once.
    private static final Object CORE_LOCK = new Object();
    private static boolean coreUsed;
    private static CoreSession activeCore;
    private static final class CoreSession {
        boolean cancelled;
        boolean resumed;
    }
    private CoreSession session;

    private WindowInfoTrackerCallbackAdapter windows;
    private WindowLayoutInfo windowInfo;
    private EmulationView display;
    private TextView status;
    private boolean resumed, destroyed;
    private Thread runner;
    private final Consumer<WindowLayoutInfo> windowListener = info -> {
        windowInfo = info;
        updateFold();
    };

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        synchronized (CORE_LOCK) {
            if (coreUsed) {
                // Hand off before the old runner can finish and kill this
                // process. The launcher waits outside :emulator for its exit.
                LauncherActivity.restartAfterExit(this, android.os.Process.myPid());
                finish();
                return;
            }
        }
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        windows = new WindowInfoTrackerCallbackAdapter(WindowInfoTracker.getOrCreate(this));
        showPicker("Select the ROM this app was built from: Super Xros Wars Red (Japan), "
                + "or that ROM with a text and graphics patch. It stays in app storage.");
        File existing = new File(getFilesDir(), "game.nds");
        if (existing.isFile()) verifyAndLaunch(existing, false);
    }

    private void showPicker(String message) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = (int)(24 * getResources().getDisplayMetrics().density);
        root.setPadding(pad, pad * 2, pad, pad);
        status = new TextView(this);
        status.setText(message);
        root.addView(status);
        Button button = new Button(this);
        button.setText("Choose ROM");
        button.setOnClickListener(v -> {
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("*/*");
            startActivityForResult(intent, OPEN_ROM);
        });
        root.addView(button);
        setContentView(root);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != OPEN_ROM || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        status.setText("Importing and verifying ROM…");
        new Thread(() -> {
            File temp = new File(getFilesDir(), "game.importing");
            try (InputStream in = getContentResolver().openInputStream(uri);
                 FileOutputStream out = new FileOutputStream(temp)) {
                if (in == null) throw new IllegalStateException("Cannot open selected document");
                byte[] buffer = new byte[65536];
                for (int n; (n = in.read(buffer)) != -1;) out.write(buffer, 0, n);
                out.getFD().sync();
                verifyAndLaunch(temp, true);
            } catch (Exception e) {
                temp.delete();
                showError("ROM import failed: " + e.getMessage());
            }
        }, "rom-import").start();
    }

    /** SHA-1 of the cartridge this APK was built from (clean dump or a data patch of it). */
    private String expectedRomSha1() throws java.io.IOException {
        byte[] buf = new byte[80];
        int n;
        try (InputStream in = getAssets().open("rom.sha1")) {
            n = in.read(buf);
        }
        if (n < 40) throw new java.io.IOException("ROM identity asset is incomplete");
        String hash = new String(buf, 0, 40, java.nio.charset.StandardCharsets.US_ASCII);
        for (int i = 0; i < 40; i++) {
            char c = hash.charAt(i);
            boolean hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
            if (!hex) throw new java.io.IOException("ROM identity asset is not a SHA-1");
        }
        return hash;
    }

    private void verifyAndLaunch(File file, boolean imported) {
        // A previously imported ROM is checked on a worker as well.
        if (!imported && Thread.currentThread() == getMainLooper().getThread()) {
            status.setText("Verifying saved ROM…");
            new Thread(() -> verifyAndLaunch(file, false), "rom-verify").start();
            return;
        }
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-1");
            try (InputStream in = new FileInputStream(file)) {
                byte[] buffer = new byte[65536];
                for (int n; (n = in.read(buffer)) != -1;) digest.update(buffer, 0, n);
            }
            StringBuilder actual = new StringBuilder();
            for (byte b : digest.digest()) actual.append(String.format(Locale.ROOT, "%02x", b & 0xff));
            if (!expectedRomSha1().contentEquals(actual)) {
                throw new IllegalArgumentException(
                        "ROM SHA-1 does not match this build. Use the same file you built the app from.");
            }
            if (imported) {
                File dest = new File(getFilesDir(), "game.nds");
                java.nio.file.Files.move(file.toPath(), dest.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING);
            }
            try (InputStream in = getAssets().open("game.toml");
                 FileOutputStream out = new FileOutputStream(new File(getFilesDir(), "game.toml"))) {
                byte[] buffer = new byte[4096];
                for (int n; (n = in.read(buffer)) != -1;) out.write(buffer, 0, n);
            }
            runOnUiThread(() -> { if (!destroyed && runner == null) launch(); });
        } catch (Exception e) {
            if (imported) file.delete();
            showError("Cannot start: " + e.getMessage());
        }
    }

    private void showError(String message) {
        runOnUiThread(() -> { if (!destroyed && status != null) status.setText(message); });
    }

    private void launch() {
        display = new EmulationView(this);
        display.setOnApplyWindowInsetsListener((v, insets) -> {
            int l = insets.getSystemWindowInsetLeft(), t = insets.getSystemWindowInsetTop();
            int r = insets.getSystemWindowInsetRight(), b = insets.getSystemWindowInsetBottom();
            if (Build.VERSION.SDK_INT >= 28 && insets.getDisplayCutout() != null) {
                l = Math.max(l, insets.getDisplayCutout().getSafeInsetLeft());
                t = Math.max(t, insets.getDisplayCutout().getSafeInsetTop());
                r = Math.max(r, insets.getDisplayCutout().getSafeInsetRight());
                b = Math.max(b, insets.getDisplayCutout().getSafeInsetBottom());
            }
            display.setInsets(l, t, r, b);
            return insets;
        });
        display.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> updateFold());
        setContentView(display);
        display.requestFocus();
        display.requestApplyInsets();
        updateFold();
        EmulationView target = display;
        CoreSession current = new CoreSession();
        synchronized (CORE_LOCK) {
            // Reserve the entire process before starting a worker. A second
            // Activity must never call nativePrepare/nativeRun in this process.
            if (coreUsed) {
                LauncherActivity.restartAfterExit(this, android.os.Process.myPid());
                finish();
                return;
            }
            coreUsed = true;
            activeCore = current;
            current.resumed = resumed;
            session = current;
        }
        runner = new Thread(() -> {
            try {
                boolean start;
                synchronized (CORE_LOCK) {
                    start = !current.cancelled;
                    if (start) {
                        nativePrepare();
                        nativePause(!current.resumed);
                    }
                }
                if (start) nativeRun(getFilesDir().getAbsolutePath(), target);
            } finally {
                target.closeAudio();
                synchronized (CORE_LOCK) {
                    if (activeCore == current) activeCore = null;
                    // nativeRun returns only after the runner's save flush.
                    // Terminate this dedicated process so its native globals
                    // cannot be registered a second time on another thread.
                    android.os.Process.killProcess(android.os.Process.myPid());
                }
            }
        }, "nds-runner");
        runner.start();
    }

    private void updateFold() {
        if (display == null) return;
        FoldLayout.Box fold = null;
        if (windowInfo != null) for (DisplayFeature feature : windowInfo.getDisplayFeatures()) {
            if (!(feature instanceof FoldingFeature)) continue;
            FoldingFeature f = (FoldingFeature) feature;
            if (!f.isSeparating() && f.getOcclusionType() != FoldingFeature.OcclusionType.FULL) continue;
            Rect bounds = f.getBounds();
            int[] origin = new int[2];
            display.getLocationInWindow(origin);
            fold = new FoldLayout.Box(bounds.left-origin[0], bounds.top-origin[1],
                    bounds.right-origin[0], bounds.bottom-origin[1]);
            break;
        }
        display.setFold(fold);
    }

    @Override protected void onStart() {
        super.onStart();
        if (windows != null) windows.addWindowLayoutInfoListener(this, getMainExecutor(), windowListener);
    }
    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        synchronized (CORE_LOCK) {
            if (session != null) {
                session.resumed = true;
                if (activeCore == session) nativePause(false);
            }
        }
    }
    @Override protected void onPause() {
        resumed = false;
        if (display != null) display.clearInput();
        synchronized (CORE_LOCK) {
            if (session != null) {
                session.resumed = false;
                if (activeCore == session) nativePause(true);
            }
        }
        super.onPause();
    }
    @Override protected void onStop() {
        if (windows != null) windows.removeWindowLayoutInfoListener(windowListener);
        super.onStop();
    }
    @Override protected void onDestroy() {
        destroyed = true;
        synchronized (CORE_LOCK) {
            if (session != null) {
                session.cancelled = true;
                if (activeCore == session) nativeStop();
                CORE_LOCK.notifyAll();
            }
        }
        super.onDestroy();
    }
}
