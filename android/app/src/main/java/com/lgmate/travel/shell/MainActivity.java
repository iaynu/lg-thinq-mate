package com.lgmate.travel.shell;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import android.widget.Button;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;


import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * 화면(WebView) 하나를 띄우고 window.mateBridge 를 붙인다.
 *
 * 화면 주소: 디버그 빌드는 실행 인텐트의 url 추가값(저장됨) > 저장된 설정 > 빌드 기본값(BuildConfig.DEFAULT_URL).
 * 릴리스 빌드는 인텐트·저장값을 모두 무시하고 빌드 기본값만 쓴다. 이 액티비티는 런처 때문에 exported라서
 * 다른 앱이 보낸 url로 임의 페이지에 브리지(마이크)를 열어 주면 안 된다.
 * 디버그 빌드에는 아래쪽에 확인용 버튼 줄이 있고, 인텐트 sample 추가값으로도 샘플 이벤트를 낼 수 있다.
 * 버튼 줄은 인텐트의 hide_debug_bar=true 추가값(시연용, 저장하지 않음)으로 숨긴다.
 */
public class MainActivity extends Activity {
    static final int REQ_MIC = 4001;
    private static final String TAG = "MateShell";
    private static final String PREFS = "mate_shell";
    private static final String PREF_URL = "url";

    private WebView webView;
    private MateBridge bridge;
    private View debugBar; // 디버그 빌드에만 있다
    private String shim;
    private String configuredOrigin;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        shim = readAsset("mate-shim.js");

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);

        webView = new WebView(this);
        root.addView(webView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        setupWebView();
        bridge = new MateBridge(this, webView);
        webView.addJavascriptInterface(bridge, MateBridge.JS_NAME);
        // 페이지의 첫 스크립트보다 먼저 window.mateBridge 를 만든다. 호출은 MateBridge 가 출처를 따로 확인하므로
        // 여기서는 모든 출처에 넣어도 안전하다. 지원하지 않으면 onPageStarted 주입(아래 WebViewClient)만 쓴다.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, shim, java.util.Collections.singleton("*"));
        } else {
            Log.w(TAG, "DOCUMENT_START_SCRIPT not supported: falling back to onPageStarted injection");
        }

        if (BuildConfig.DEBUG) root.addView(debugBar = buildDebugBar());
        setContentView(root);

        if (!BuildConfig.DEBUG) {
            // 디버그 빌드에서 저장됐거나 이전 버전이 남긴 값이 릴리스에서 쓰이지 않게 지운다.
            getSharedPreferences(PREFS, MODE_PRIVATE).edit().remove(PREF_URL).apply();
        }
        handleIntent(getIntent());
        loadConfiguredUrl();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (handleIntent(intent)) loadConfiguredUrl();
    }

    /** 디버그 빌드만: url 추가값이 있으면 저장한다(true), sample·hide_debug_bar 추가값도 처리한다. 릴리스는 모두 무시. */
    private boolean handleIntent(Intent intent) {
        if (!BuildConfig.DEBUG) return false;
        boolean urlChanged = false;
        // 값이 없는 인텐트(아이콘으로 다시 열기)는 지금 상태를 바꾸지 않는다.
        if (intent.hasExtra("hide_debug_bar")) {
            debugBar.setVisibility(intent.getBooleanExtra("hide_debug_bar", false) ? View.GONE : View.VISIBLE);
        }
        String url = intent.getStringExtra("url");
        if (url != null) {
            saveUrl(url);
            urlChanged = true;
        }
        String sample = intent.getStringExtra("sample");
        if (BuildConfig.DEBUG && sample != null) {
            webView.postDelayed(() -> runSample(sample), 1500); // 페이지가 뜬 뒤
        }
        return urlChanged;
    }

    // ---- 화면 주소 설정 --------------------------------------------------------------

    private String currentUrl() {
        if (!BuildConfig.DEBUG) return BuildConfig.DEFAULT_URL; // 릴리스는 고정 주소만
        String saved = getSharedPreferences(PREFS, MODE_PRIVATE).getString(PREF_URL, null);
        return saved != null && !saved.isEmpty() ? saved : BuildConfig.DEFAULT_URL;
    }

    /** 빈 문자열이나 "default"면 저장값을 지워 빌드 기본값으로 돌아간다. */
    private void saveUrl(String url) {
        if (!BuildConfig.DEBUG) return;
        SharedPreferences.Editor e = getSharedPreferences(PREFS, MODE_PRIVATE).edit();
        if (url.trim().isEmpty() || url.trim().equals("default")) e.remove(PREF_URL);
        else e.putString(PREF_URL, url.trim());
        e.apply();
    }

    private void loadConfiguredUrl() {
        String url = currentUrl();
        configuredOrigin = originOf(url);
        bridge.setTrusted(false);
        webView.loadUrl(url);
    }

    /** scheme://host:port. file:///android_asset/ 은 같은 앱 안의 파일이라 하나의 출처로 본다. */
    private static String originOf(String url) {
        Uri u = Uri.parse(url);
        if ("file".equals(u.getScheme())) return "file://";
        return u.getScheme() + "://" + u.getAuthority();
    }

    // ---- WebView ---------------------------------------------------------------------

    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(true);            // file:///android_asset 용
        s.setAllowFileAccessFromFileURLs(false);
        s.setAllowUniversalAccessFromFileURLs(false);
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG); // chrome://inspect

        webView.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, Bitmap favicon) {
                // 설정한 주소와 같은 출처일 때만 브리지를 연다. 다른 출처로 이동하면 닫힌다.
                boolean ok = url != null && originOf(url).equals(configuredOrigin);
                bridge.setTrusted(ok);
                if (ok) view.evaluateJavascript(shim, null);
            }

            @Override public void onPageFinished(WebView view, String url) {
                // 일찍 못 넣은 경우를 위해 한 번 더(이미 있으면 아무 일 없다).
                if (url != null && originOf(url).equals(configuredOrigin)) view.evaluateJavascript(shim, null);
            }

            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String target = request.getUrl().toString();
                if (originOf(target).equals(configuredOrigin)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl())); // 다른 출처는 기본 브라우저로
                } catch (RuntimeException ignored) {
                    // 열 앱이 없으면 그냥 막는다.
                }
                return true;
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onConsoleMessage(ConsoleMessage m) {
                // 화면 콘솔에는 발화·응답 글이 실릴 수 있어 릴리스 빌드에서는 남기지 않는다.
                if (BuildConfig.DEBUG) Log.d(TAG, "console: " + m.message() + " (" + m.sourceId() + ":" + m.lineNumber() + ")");
                return true;
            }
        });
    }

    private String readAsset(String name) {
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return out.toString(StandardCharsets.UTF_8.name());
        } catch (IOException e) {
            throw new IllegalStateException("asset " + name, e);
        }
    }

    // ---- 결과 전달 -------------------------------------------------------------------

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode == REQ_MIC) {
            bridge.onMicPermissionResult(grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == MateBridge.REQ_PICK_VIDEO) {
            bridge.onPickResult(resultCode == RESULT_OK && data != null ? data.getData() : null);
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK && webView.canGoBack()) {
            webView.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    /** 뒤로 갈 페이지가 없으면 화면을 없애지 않고 홈처럼 물러난다. 없애면 sessionStorage(진행 중 여행)가 사라진다. */
    @Override
    public void onBackPressed() {
        moveTaskToBack(true);
    }

    @Override
    protected void onDestroy() {
        bridge.destroy();
        webView.destroy();
        super.onDestroy();
    }

    // ---- 디버그: 샘플 이벤트 ----------------------------------------------------------

    private void runSample(String name) {
        switch (name) {
            case "wake": bridge.emit(BridgeEvents.wake()); break;
            case "utterance": bridge.sampleUtterance("아니 카페 말고 전시로"); break;
            case "tts": bridge.sampleTts("이 문장은 재생 시간이 몇 초 정도 걸리는 긴 안내 문장입니다. 중간에 끼어들어 보세요."); break;
            case "tts_done": bridge.emit(BridgeEvents.ttsDone("sample-turn")); break;
            case "tts_stopped": bridge.emit(BridgeEvents.ttsStopped("sample-turn", BridgeEvents.now())); break;
            case "error": bridge.emit(BridgeEvents.error("SAMPLE_ERROR", "sample-turn")); break;
            case "all":
                bridge.emit(BridgeEvents.wake());
                bridge.emit(BridgeEvents.speechStart(BridgeEvents.now()));
                bridge.emit(BridgeEvents.sttPartial("아니 카페"));
                bridge.emit(BridgeEvents.sttFinal("아니 카페 말고 전시로", BridgeEvents.now()));
                bridge.emit(BridgeEvents.ttsDone("sample-turn"));
                bridge.emit(BridgeEvents.ttsStopped("sample-turn", BridgeEvents.now()));
                bridge.emit(BridgeEvents.error("SAMPLE_ERROR", null));
                break;
            default: Log.w(TAG, "unknown sample: " + name);
        }
    }

    private View buildDebugBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        addButton(bar, "URL", v -> showUrlDialog());
        addButton(bar, "새로고침", v -> loadConfiguredUrl());
        addButton(bar, "wake", v -> runSample("wake"));
        addButton(bar, "발화", v -> runSample("utterance"));
        addButton(bar, "TTS", v -> runSample("tts"));
        addButton(bar, "tts_done", v -> runSample("tts_done"));
        addButton(bar, "tts_stopped", v -> runSample("tts_stopped"));
        addButton(bar, "error", v -> runSample("error"));
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.addView(bar);
        return scroll;
    }

    private void addButton(LinearLayout bar, String label, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        bar.addView(b);
    }

    private void showUrlDialog() {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setText(currentUrl());
        new AlertDialog.Builder(this)
                .setTitle("화면 주소 (비우면 기본값)")
                .setView(input)
                .setPositiveButton("저장", (d, w) -> {
                    saveUrl(input.getText().toString());
                    loadConfiguredUrl();
                })
                .setNegativeButton("취소", null)
                .show();
    }
}
