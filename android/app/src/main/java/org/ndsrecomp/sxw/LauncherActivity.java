package org.ndsrecomp.sxw;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.TextView;

/** Runs outside :emulator, so it can wait for an old core process to exit. */
public final class LauncherActivity extends Activity {
    private static final String WAIT_FOR_PID = "org.ndsrecomp.sxw.WAIT_FOR_PID";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private int oldPid;

    static void restartAfterExit(Activity activity, int pid) {
        Intent intent = new Intent(activity, LauncherActivity.class);
        intent.putExtra(WAIT_FOR_PID, pid);
        activity.startActivity(intent);
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        oldPid = getIntent().getIntExtra(WAIT_FOR_PID, 0);
        if (oldPid == 0) {
            openEmulator();
        } else {
            TextView text = new TextView(this);
            text.setText("Finishing the previous session…");
            int pad = (int) (24 * getResources().getDisplayMetrics().density);
            text.setPadding(pad, pad, pad, pad);
            setContentView(text);
            waitForExit();
        }
    }

    private void waitForExit() {
        ActivityManager manager = (ActivityManager) getSystemService(Context.ACTIVITY_SERVICE);
        java.util.List<ActivityManager.RunningAppProcessInfo> processes = manager.getRunningAppProcesses();
        if (processes == null) {
            // Treat an unavailable process list as unknown; never race a save flush.
            handler.postDelayed(this::waitForExit, 100);
            return;
        }
        for (ActivityManager.RunningAppProcessInfo process : processes) {
            if (process.pid == oldPid && process.processName.equals(getPackageName() + ":emulator")) {
                handler.postDelayed(this::waitForExit, 100);
                return;
            }
        }
        openEmulator();
    }

    private void openEmulator() {
        Intent intent = new Intent(this, MainActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        startActivity(intent);
        finish();
    }

    @Override protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
    }
}
