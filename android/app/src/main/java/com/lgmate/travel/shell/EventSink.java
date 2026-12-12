package com.lgmate.travel.shell;

import org.json.JSONObject;

/** 브리지 이벤트를 받는 쪽. 어느 스레드에서 불러도 된다. */
interface EventSink {
    void emit(JSONObject event);
}
