# 讓應用程式提供自己的設定網頁

選擇 Arduino C++ 或 MicroPython，按「載入網頁範例」→「執行」→「開啟應用網頁」。若目前有修改，先另存程式。更新間隔可填 1 到 60 分鐘，API key 可填虛構的測試字串。送出後，模擬螢幕會顯示更新間隔及金鑰狀態。留空會保留原金鑰。範例沒有呼叫外部天氣服務。

**範例使用本機 HTTP 和明文檔案，沒有登入或加密。請只使用測試金鑰。** 不要把真實金鑰寫進程式、草稿、網址或輸出。服務僅供本機測試，應用資料夾隔離名稱，不提供作業系統層級的存取隔離。只執行可信任的程式。

## 修改應用程式

| 功能 | [Arduino C++](../examples/AppSettings/AppSettings.ino) | [MicroPython](../examples/AppSettings/main.py) |
| --- | --- | --- |
| HTML、CSS、表單 | `page()` | `page()` |
| 路由 | `server.on()` 和 `handleClient()` | `socket`、`request()` 和 `route()` |
| 驗證與儲存 | `saveSettings()`、`Preferences` | `route()`、JSON 檔 |
| 顯示設定結果 | `displayStatus()` | `display_status()` |

範例定義了三條路由，可自行增加或改名。模擬器不會根據欄位自動生成表單。

- `GET /` 回傳應用程式撰寫的 HTML。
- `POST /save` 接收表單欄位 `mins` 與 `key`。驗證失敗回傳 400。
- `GET /api/status` 回傳例如 `{"configured":true,"mins":17}`，不包含金鑰原文。

程式使用獨立的本機連接埠。停止、切換程式或到達 120 秒執行上限時網頁服務結束。重跑後，請使用新的「開啟應用網頁」連結。

## 資料保存

首行用 `// tab5-app: weather` 或 `# tab5-app: weather` 指定 ID。限英數字、底線及連字號，長度 1–48。每個應用請使用不同 ID；另存程式不會自動改 ID。同語言同 ID 會沿用設定。沒有 ID 時，C++ Preferences 或使用 TAB5_APP_DIR 的程式以原始碼雜湊區分，修改程式後可能找不到前一版資料。

- Arduino 範例使用 `.tab5-apps/cpp/app-weather/ns-weather/`，每個 Preferences 鍵一個檔案。
- MicroPython 範例透過 `TAB5_APP_DIR` 取得目錄，儲存在 `.tab5-apps/py/app-weather/weather.json`。一般相對路徑位於執行暫存區。
- `.tab5-apps/` 已加入 Git 忽略規則。清除某個應用的設定時，先停止程式，再移走對應的 app 目錄。

## 移植注意事項

C++ 模擬層只支援部分 WebServer 和 Preferences API。呼叫 `begin()` 後，主迴圈須定期呼叫 `handleClient()`，本機轉接器等候約 5 秒。支援 GET、POST 和單行表單欄位，POST 最多 8192 位元組。String 使用 std::string，並非完整 Arduino String。實機請使用 Arduino-ESP32 提供的標頭及 NVS，不要複製模擬器的同名標頭。

MicroPython 範例從 `TAB5_WEB_PORT` 取得模擬用連接埠，監聽成功後以 `print("@web")` 通知模擬器。範例採阻塞式 accept，若要同時處理觸控，需改為非阻塞輪詢或非同步伺服器。自訂程式須自行限制監聽位址。

實機需先初始化網路，設定監聽位址、儲存位置與存取授權。MicroPython 範例預設只綁定 127.0.0.1。使用真實憑證前，請另行設計安全傳輸、驗證身分及金鑰保護。尚未在 Tab5 實機驗證。

## Docker 沙箱設定網頁測試

在專案根目錄使用 Linux Docker 和已安裝測試相依套件的 Python 環境。以下為 macOS 或 Linux 指令。

```sh
python3 -B -m emulator.sandbox.docker
TAB5_TEST_SANDBOX=1 python3 -B -m unittest discover -s tests -p test_settings_scenario.py -v
```

測試在容器內執行兩份 AppSettings 範例。Arduino C++ 使用 WebServer 模擬層的請求與回應檔。MicroPython 只透過容器內的 127.0.0.1 通訊，首次啟動用 18080，重啟用 18081。測試只接受上列三條路由，表單限 `mins` 與 `key`，各欄限單行 128 位元組。回應上限為 16 KiB，Arduino 計入狀態與格式欄位，MicroPython 計算 HTTP 本文。測試不開放主機連接埠，也不提供瀏覽器、CLI 或 MCP 代理。

| 階段 | 驗證內容 |
| --- | --- |
| initial | 預設 10 分鐘，尚未設定金鑰 |
| save | 保存 17 分鐘與容器內隨機產生的假金鑰，核對網頁、狀態 API 與實際儲存內容 |
| invalid | 61 分鐘應回傳 400，原設定不變 |
| retain | 改為 23 分鐘，金鑰欄留空時保留原值 |
| restart | 在同一容器內重新啟動應用程序，確認 23 分鐘與原金鑰仍有效 |

每種語言用相同應用 ID 在兩個新容器中各跑一次，另以故意遺失設定的變體確認失敗階段為 `restart`。成功與失敗都檢查容器移除。設定只保存在該案例的 `/work/settings` 暫存檔案系統，不讀寫主機的 `.tab5-apps`。測試只回報階段及結果，請勿使用真實金鑰。
