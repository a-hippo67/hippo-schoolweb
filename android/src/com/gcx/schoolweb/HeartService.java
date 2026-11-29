package com.gcx.schoolweb;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;

/**
 * 心跳前台服务：每 10 秒 POST /heartbeat，连续 3 次失败自动自杀，
 * 由 MainActivity 重新认证拉起。
 */
public class HeartService extends Service {

    private static final String CHANNEL = "schoolweb_heartbeat";
    private final AtomicBoolean running = new AtomicBoolean(false);
    private volatile Thread worker;

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String screen = intent != null ? intent.getStringExtra("screen") : null;
        if (screen == null || running.get()) {
            return START_NOT_STICKY;
        }
        startForegroundWith("schoolweb 已连接：" + screen);
        running.set(true);
        final String target = screen;
        worker = new Thread(new Runnable() {
            public void run() {
                int fail = 0;
                while (running.get() && fail < 3) {
                    try {
                        Thread.sleep(10000);
                        JSONObject resp = MainActivity.postJson(
                                target + "/heartbeat", new JSONObject());
                        if (resp.optBoolean("ok", false)) {
                            fail = 0;
                        } else {
                            fail++;
                        }
                    } catch (Exception e) {
                        fail++;
                    }
                }
                stopSelf();
            }
        });
        worker.start();
        return START_STICKY;
    }

    private void startForegroundWith(String text) {
        NotificationManager nm =
                (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL, "心跳保持", NotificationManager.IMPORTANCE_MIN);
            nm.createNotificationChannel(ch);
            b = new Notification.Builder(this, CHANNEL);
        } else {
            b = new Notification.Builder(this);
        }
        int icon = getApplicationInfo().icon; // 运行时取图标资源 id，不用 R
        if (icon == 0) icon = android.R.drawable.ic_menu_manage;
        b.setSmallIcon(icon).setContentTitle("schoolweb").setContentText(text)
                .setOngoing(true);
        startForeground(1, b.build());
    }

    @Override
    public void onDestroy() {
        running.set(false);
        super.onDestroy();
    }
}
