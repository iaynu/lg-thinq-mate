package com.lgmate.travel.shell;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * window.mateBridge 의 안드로이드 쪽. contracts/bridge.d.ts 의 함수 5개를 받아 기기 기능에 잇고,
 * 이벤트를 window 의 "mate:bridge" CustomEvent(detail = BridgeEvent)로 보낸다.
 *
 * 연결 구조:
 *   JS  window.mateBridge.xxx()  →  (assets/mate-shim.js)  →  MateNative.xxx()  [이 클래스, JS 스레드]
 *       → 메인 스레드로 넘겨 STT/TTS/선택기 실행
 *   기기 이벤트 → BridgeEvents 로 JSON 생성 → emit() → evaluateJavascript 로 dispatchEvent
 */
final class MateBridge implements EventSink, SttController.SpeechStartListener, ServerSttController.StartListener {
    static final String JS_NAME = "MateNative";
    static final int REQ_PICK_VIDEO = 4101;
    private static final String TAG = "MateBridge";

    private final Activity activity;
    private final WebView webView;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final SttController stt;
    private final ServerSttController serverStt;
    private final TtsController tts;

    private volatile boolean trusted;
    private String pendingPickId;
    private boolean listenAfterPermission;
    private String sttUrlAfterPermission;  // 권한을 받은 뒤 서버 STT로 녹음할 주소(없으면 단말 STT)

    MateBridge(Activity activity, WebView webView) {
        this.activity = activity;
        this.webView = webView;
        this.stt = new SttController(activity, this, this);
        this.serverStt = new ServerSttController(this, this);
        this.tts = new TtsController(activity, this);
    }

    /** 지금 열린 페이지가 설정한 주소와 같은 출처일 때만 브리지 호출을 받는다. */
    void setTrusted(boolean trusted) {
        this.trusted = trusted;
    }

    // ---- 이벤트 보내기 -------------------------------------------------------------

    @Override
    public void emit(JSONObject event) {
        final String script = "window.dispatchEvent(new CustomEvent('mate:bridge',{detail:" + event + "}));";
        main.post(() -> webView.evaluateJavascript(script, null));
    }

    /** K-03: 발화 시작을 감지하면(서버 STT는 녹음을 시작하면) 서버를 기다리지 않고 TTS 를 먼저 멈춘 뒤(tts_stopped)
     *  speech_start 를 보낸다. */
    @Override
    public void onSpeechStart(long tSpeechStart) {
        tts.cancel();
        emit(BridgeEvents.speechStart(tSpeechStart));
    }

    // ---- JS 에서 부르는 함수 (JS 스레드에서 들어온다) ------------------------------------

    @JavascriptInterface
    public void startListening() {
        if (!trusted) return;
        main.post(() -> listen(null));
    }

    /** startListening({stt_url})(계약 1.5.2). 주소가 허용되지 않으면 녹음하지 않고 error STT_FAILED. */
    @JavascriptInterface
    public void startListeningWith(String sttUrl) {
        if (!trusted) return;
        main.post(() -> {
            if (sttUrl == null || sttUrl.isEmpty()) {
                listen(null);
            } else if (!allowedServerUrl(sttUrl)) {
                Log.w(TAG, "stt_url refused (origin)");
                emit(BridgeEvents.error("STT_FAILED", null));
            } else {
                listen(sttUrl);
            }
        });
    }

    private void listen(String sttUrl) {
        if (activity.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            begin(sttUrl);
        } else {
            listenAfterPermission = true;
            sttUrlAfterPermission = sttUrl;
            activity.requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, MainActivity.REQ_MIC);
        }
    }

    /** 서버 STT 녹음과 단말 STT는 마이크를 함께 쓰지 않는다. 하나를 켜면 다른 하나는 끈다. */
    private void begin(String sttUrl) {
        if (sttUrl == null) {
            serverStt.cancel();
            stt.start();
        } else {
            stt.stop();
            serverStt.start(sttUrl);
        }
    }

    @JavascriptInterface
    public void stopListening() {
        if (!trusted) return;
        main.post(() -> {
            listenAfterPermission = false;
            sttUrlAfterPermission = null;
            stt.stop();
            serverStt.stop(); // 녹음 중이면 끝내고 올린다
        });
    }

    @JavascriptInterface
    public void speak(String text, String turnId) {
        if (!trusted) return;
        main.post(() -> tts.speak(text, turnId));
    }

    /** speak(text, turn_id, {speech_url})(계약 1.5.2). 허용되지 않는 주소면 내장 TTS로 읽는다. */
    @JavascriptInterface
    public void speakWith(String text, String turnId, String speechUrl) {
        if (!trusted) return;
        final String url = speechUrl != null && !speechUrl.isEmpty() && allowedServerUrl(speechUrl) ? speechUrl : null;
        main.post(() -> tts.speak(text, turnId, url));
    }

    /**
     * stt_url·speech_url로 받을 수 있는 주소인가. http(s)만 받는다. 릴리스 빌드는 빌드에 정한 서버 주소
     * (BuildConfig.API_URL, -PmateApi)와 출처가 같을 때만 받는다(정하지 않았으면 모두 거절).
     */
    static boolean allowedServerUrl(String url) {
        Uri u = Uri.parse(url);
        String scheme = u.getScheme();
        if (!("http".equals(scheme) || "https".equals(scheme)) || u.getHost() == null || u.getHost().isEmpty()) {
            return false;
        }
        if (BuildConfig.DEBUG) return true;
        return !BuildConfig.API_URL.isEmpty() && originOf(url).equals(originOf(BuildConfig.API_URL));
    }

    static String originOf(String url) {
        Uri u = Uri.parse(url);
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(java.util.Locale.ROOT);
        String host = u.getHost() == null ? "" : u.getHost().toLowerCase(java.util.Locale.ROOT);
        int port = u.getPort() != -1 ? u.getPort() : "https".equals(scheme) ? 443 : "http".equals(scheme) ? 80 : -1;
        return scheme + "://" + host + ":" + port;
    }

    @JavascriptInterface
    public void cancelSpeech() {
        if (!trusted) return;
        main.post(tts::cancel);
    }

    /** id 는 shim 이 만든 Promise 번호. 결과는 window.__mateResolvePick(id, json|null) 로 돌려준다. */
    @JavascriptInterface
    public void pickVideo(String id) {
        if (!trusted) return;
        main.post(() -> {
            if (pendingPickId != null) resolvePick(pendingPickId, null); // 앞의 선택은 취소로 친다
            pendingPickId = id;
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("video/*");
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
            try {
                activity.startActivityForResult(i, REQ_PICK_VIDEO);
            } catch (RuntimeException e) {
                pendingPickId = null;
                resolvePick(id, null);
                emit(BridgeEvents.error("PICK_FAILED", null));
            }
        });
    }

    // ---- 액티비티가 넘겨 주는 결과 -----------------------------------------------------

    void onMicPermissionResult(boolean granted) {
        if (!listenAfterPermission) return;
        listenAfterPermission = false;
        String sttUrl = sttUrlAfterPermission;
        sttUrlAfterPermission = null;
        if (granted) begin(sttUrl);
        else emit(BridgeEvents.error("MIC_DENIED", null));
    }

    void onPickResult(Uri uri) {
        String id = pendingPickId;
        pendingPickId = null;
        if (id == null) return;
        if (uri == null) {
            resolvePick(id, null);
            return;
        }
        try {
            activity.getContentResolver().takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (RuntimeException ignored) {
            // 이번 실행 동안은 읽을 수 있다.
        }
        try {
            JSONObject picked = new JSONObject();
            picked.put("file_ref", uri.toString()); // [확인 필요] 업로드 방식이 정해지면 바꾼다
            String title = displayName(uri);
            if (title != null) picked.put("title", title);
            resolvePick(id, picked.toString());
        } catch (JSONException e) {
            resolvePick(id, null);
            emit(BridgeEvents.error("PICK_FAILED", null));
        }
    }

    private void resolvePick(String id, String json) {
        String arg = json == null ? "null" : JSONObject.quote(json);
        webView.evaluateJavascript("window.__mateResolvePick&&window.__mateResolvePick('" + id + "'," + arg + ");", null);
    }

    private String displayName(Uri uri) {
        try (Cursor c = activity.getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) return c.getString(0);
        } catch (RuntimeException ignored) {
            // 이름 없이 간다.
        }
        return null;
    }

    // ---- 개발 확인용 샘플 이벤트 (디버그 빌드에서만 MainActivity 가 부른다) -----------------

    /** 사용자가 말한 것처럼 speech_start → stt_partial → stt_final 을 낸다. 읽는 중이면 먼저 tts_stopped. */
    void sampleUtterance(String text) {
        onSpeechStart(BridgeEvents.now());
        main.postDelayed(() -> emit(BridgeEvents.sttPartial(text)), 200);
        main.postDelayed(() -> emit(BridgeEvents.sttFinal(text, BridgeEvents.now())), 500);
    }

    void sampleTts(String text) {
        tts.speak(text, "sample-turn");
    }

    void destroy() {
        main.removeCallbacksAndMessages(null);
        stt.stop();
        serverStt.shutdown();
        tts.shutdown();
    }
}
