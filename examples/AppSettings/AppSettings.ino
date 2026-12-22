// tab5-app: weather
#include <M5Unified.h>
#include <WebServer.h>
#include <Preferences.h>

// On hardware, connect Wi-Fi before server.begin().
WebServer server(80);
Preferences prefs;

String page() {
  String html = R"html(<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>天氣看板設定</title>
<style>body{background:#edf3f5;color:#153149;font:17px system-ui;max-width:460px;margin:8vh auto;padding:20px}form{background:white;padding:24px;border-radius:18px}input,button{font:inherit;padding:12px;border:1px solid #b9cbd4;border-radius:9px;width:100%;box-sizing:border-box;margin:8px 0 20px}button{background:#086b62;color:white;cursor:pointer}small{color:#536879}</style>
<small>TAB5　/　Arduino C++</small><h1>天氣看板設定</h1>
<form method="post" action="/save" autocomplete="off">
<label>更新間隔（分鐘）<input type="number" name="mins" min="1" max="60" required value=")html";
  html += prefs.getString("mins", "10");
  html += R"html("></label><label>API key<input type="password" name="key" maxlength="128" placeholder="留空保留現有金鑰"></label><p>)html";
  html += prefs.getString("key", "").length() ? "已設定金鑰" : "尚未設定金鑰";
  html += R"html(</p><button>儲存設定</button><small>示範用途，請使用測試金鑰。本機以明文保存。</small></form></html>)html";
  return html;
}

void displayStatus() {
  M5.Display.fillScreen(0);
  M5.Display.drawString("Weather dashboard", 60, 60);
  M5.Display.drawString(prefs.getString("key", "").length() ? "API key: set" : "API key: missing", 60, 110);
  String interval = "Refresh (min): ";
  interval += prefs.getString("mins", "10");
  M5.Display.drawString(interval.c_str(), 60, 160);
}

void saveSettings() {
  String mins = server.arg("mins"), key = server.arg("key");
  int n = atoi(mins.c_str());
  if (!mins.length() || mins[0] == '0' || mins.length() > 2 || n < 1 || n > 60 || key.length() > 128) {
    server.send(400, "text/plain", "Invalid settings"); return;
  }
  for (size_t i=0; i<mins.length(); ++i) {
    if (mins[i]<'0' || mins[i]>'9') {
      server.send(400,"text/plain","Invalid interval"); return;
    }
  }
  if (!prefs.putString("mins", mins) || (key.length() && !prefs.putString("key", key))) {
    server.send(500, "text/plain", "Write failed"); return;
  }
  displayStatus();
  server.send(200, "text/html; charset=utf-8",
              "<meta charset=utf-8><p>已儲存設定</p><a href='/'>返回設定</a>");
}

void setup() {
  M5.begin();
  if (!prefs.begin("weather", false)) return;
  displayStatus();
  server.on("/", HTTP_GET, [](){server.send(200, "text/html; charset=utf-8", page());});
  server.on("/api/status", HTTP_GET, [](){
    String status = "{\"configured\":";
    status += prefs.getString("key", "").length() ? "true" : "false";
    status += ",\"mins\":";
    status += prefs.getString("mins", "10");
    status += "}";
    server.send(200, "application/json", status);
  });
  server.on("/save", HTTP_POST, saveSettings);
  server.begin();
}

void loop() {
  M5.update();
  server.handleClient();
  delay(10);
}
