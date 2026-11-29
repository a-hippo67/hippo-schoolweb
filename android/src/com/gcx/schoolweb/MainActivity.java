package com.gcx.schoolweb;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * schoolweb v1.0 安卓客户端。
 * - 输入大屏列表(ip:port)与密码 → 拉 /count 选最少的一台 → /auth → 前台服务 10s 心跳
 * - 编程式 UI（无 R 资源引用），构建链：javac + D8 + apktool
 */
public class MainActivity extends Activity {

    private EditText pwEdit;
    private EditText screensEdit;
    private TextView status;
    private Button btn;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("schoolweb 客户端 v1.0");
        title.setTextSize(22);
        root.addView(title);

        root.addView(label("大屏地址（ip:port，逗号或换行分隔）："));
        screensEdit = new EditText(this);
        screensEdit.setMinLines(3);
        screensEdit.setText(loadPrefs().getString("screens", "192.168.1.100:8059"));
        root.addView(screensEdit);

        Button findBtn = new Button(this);
        findBtn.setText("搜索大屏（mDNS）");
        findBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                onDiscover(findBtn);
            }
        });
        root.addView(findBtn);

        root.addView(label("密码："));
        pwEdit = new EditText(this);
        pwEdit.setInputType(0x00000081); // textPassword
        root.addView(pwEdit);

        btn = new Button(this);
        btn.setText("连接");
        btn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                onConnect();
            }
        });
        root.addView(btn);

        status = new TextView(this);
        status.setTextSize(14);
        root.addView(status);

        setContentView(root);
    }

    private TextView label(String s) {
        TextView tv = new TextView(this);
        tv.setText(s);
        tv.setPadding(0, dp(10), 0, dp(2));
        return tv;
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private SharedPreferences loadPrefs() {
        return getSharedPreferences("schoolweb", MODE_PRIVATE);
    }

    private void log(final String s) {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                status.setText(s);
            }
        });
    }

    private void onConnect() {
        final String password = pwEdit.getText().toString();
        List<String> screens = splitScreens(screensEdit.getText().toString());
        if (screens.isEmpty()) {
            toast("请先填写大屏地址");
            return;
        }
        savePrefs(screensEdit.getText().toString());
        btn.setEnabled(false);
        log("连接中…");
        final List<String> list = screens;
        new Thread(new Runnable() {
            public void run() {
                String target = pickLeastLoaded(list);
                if (target == null) {
                    toast("所有大屏都不可达");
                    btnOn();
                    return;
                }
                try {
                    JSONObject resp = postJson(target + "/auth",
                            new JSONObject().put("password", password));
                    boolean ok = resp.optBoolean("ok", false);
                    if (ok) {
                        log(target + " 已连接，心跳保持中（每10秒）");
                        Intent it = new Intent(MainActivity.this, HeartService.class);
                        it.putExtra("screen", target);
                        startService(it);
                    } else {
                        log("认证失败：" + resp.optString("error", ""));
                    }
                } catch (Exception e) {
                    log("连接出错：" + e);
                }
                btnOn();
            }
        }).start();
    }

    private void btnOn() {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                btn.setEnabled(true);
            }
        });
    }

    // -------------------------------------------------- mDNS/NSD 自动搜索
    private void onDiscover(final Button findBtn) {
        findBtn.setEnabled(false);
        log("mDNS 搜索中…");
        NsdManager nsd = (NsdManager) getSystemService(Context.NSD_SERVICE);
        NsdManager.DiscoveryListener dl = new NsdManager.DiscoveryListener() {
            public void onDiscoveryStarted(String t) { }
            public void onDiscoveryStopped(String t) { }
            public void onStartDiscoveryFailed(String t, int c) {
                fail("搜索启动失败(" + c + ")，请手动输入 ip:port");
            }
            public void onStopDiscoveryFailed(String t, int c) { }
            public void onServiceFound(NsdServiceInfo info) {
                if (!"_schoolweb._tcp".equals(info.getServiceType())) return;
                nsd.resolveService(info, new NsdManager.ResolveListener() {
                    public void onResolveFailed(NsdServiceInfo i, int c) { }
                    public void onServiceResolved(NsdServiceInfo i) {
                        String addr = i.getHost().getHostAddress() + ":" + i.getPort();
                        mergeFound(addr);
                        log("发现大屏 " + i.getServiceName() + " -> " + addr);
                    }
                });
            }
            public void onServiceLost(NsdServiceInfo info) { }
            private void fail(final String msg) {
                log(msg);
                reenable(findBtn);
            }
        };
        nsd.discoverServices("_schoolweb._tcp", NsdManager.PROTOCOL_DNS_SD, dl);
        // 5 秒后自动停止搜索并恢复按钮
        new Handler(Looper.getMainLooper()).postDelayed(new Runnable() {
            public void run() {
                try { nsd.stopServiceDiscovery(dl); } catch (Exception ignored) { }
                reenable(findBtn);
                log("搜索结束（若未发现大屏：请与大屏在同一网络，或手动输入 ip:port）");
            }
        }, 5000);
    }

    private void reenable(final Button b) {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                b.setEnabled(true);
            }
        });
    }

    /** 把发现的地址合并进地址框（去重）。必须在主线程调用。 */
    private void mergeFound(String addr) {
        String cur = screensEdit.getText().toString().trim();
        if (cur.isEmpty()) {
            screensEdit.setText(addr);
            return;
        }
        List<String> have = splitScreens(cur);
        String url = "http://" + addr;
        if (have.contains(url)) return;
        screensEdit.setText(cur + "\n" + addr);
    }

    private void toast(final String s) {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                Toast.makeText(MainActivity.this, s, Toast.LENGTH_SHORT).show();
            }
        });
    }

    private void savePrefs(String screens) {
        loadPrefs().edit().putString("screens", screens).commit();
    }

    static List<String> splitScreens(String text) {
        List<String> out = new ArrayList<String>();
        for (String chunk : text.replace(',', '\n').replace(';', '\n').split("\n")) {
            String s = chunk.trim();
            if (s.length() == 0) continue;
            if (!s.startsWith("http")) s = "http://" + s;
            if (!out.contains(s)) out.add(s);
        }
        return out;
    }

    /** 拉各台 /count，选在线设备最少的一台。 */
    static String pickLeastLoaded(List<String> screens) {
        String best = null;
        int bestCount = Integer.MAX_VALUE;
        for (String s : screens) {
            try {
                JSONObject resp = getJson(s + "/count");
                int c = resp.optInt("count", Integer.MAX_VALUE);
                if (c < bestCount) {
                    bestCount = c;
                    best = s;
                }
            } catch (Exception ignored) {
                // 不可达的大屏跳过
            }
        }
        return best;
    }

    // -------------------------------------------------- HTTP 小工具
    static HttpURLConnection open(String url, String method, byte[] body)
            throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(5000);
        c.setReadTimeout(5000);
        if (body != null) {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            OutputStream os = c.getOutputStream();
            os.write(body);
            os.close();
        }
        return c;
    }

    static String readAll(InputStream in) throws Exception {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] b = new byte[4096];
        int n;
        while ((n = in.read(b)) > 0) buf.write(b, 0, n);
        return new String(buf.toByteArray(), "UTF-8");
    }

    static JSONObject getJson(String url) throws Exception {
        HttpURLConnection c = open(url, "GET", null);
        int code = c.getResponseCode();
        String text = readAll(code < 400 ? c.getInputStream() : c.getErrorStream());
        return new JSONObject(text).put("_code", code);
    }

    static JSONObject postJson(String url, JSONObject body) throws Exception {
        HttpURLConnection c = open(url, "POST", body.toString().getBytes("UTF-8"));
        int code = c.getResponseCode();
        String text = readAll(code < 400 ? c.getInputStream() : c.getErrorStream());
        return new JSONObject(text).put("_code", code);
    }
}
