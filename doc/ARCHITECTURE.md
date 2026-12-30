# M5Stack Tab5 Emulator 架構與 MCP 開發路線圖

> **開發中，已提供獨立 AI 沙箱、唯讀 MCP、API 文件、腳位圖、三平台選用安裝器及事件續接。** [安裝、測試與各階段進度](MCP.md) 列出目前可用的功能。下文保留完整目標設計，最初基準為 `main` 的 `b650630`。

目標是讓 AI 能協助撰寫、執行、除錯、操作虛擬硬體及驗證畫面，並為日後部署到 Tab5 實機保留介面。一般使用者仍可透過原有的啟動器和瀏覽器完成開發。

**首要驗收條件**：在乾淨環境移除整個 MCP 轉接器、不安裝 MCP SDK、不設定任何 AI 帳號或金鑰後，模擬器仍能啟動，現有功能和跨平台測試仍能通過。

## 1. 現況與目標

| 領域 | 目前實作 | 目標 |
| --- | --- | --- |
| 服務與執行 | [server.py](../source/server.py) 處理 HTTP 與事件串流。[草稿模組](../emulator/project/drafts.py) 以版本控制寫入。[RuntimeManager](../emulator/runtime/manager.py) 管理編譯、程序與應用網站，[檔案模組](../emulator/project/files.py) 負責選檔和存檔 | 將生命週期移入核心，每個工作階段獨立管理一個執行中的程式 |
| 編輯與除錯 | [Tab5.html](../source/Tab5.html) 管理編輯器、行號、錯誤定位和輸出 | 核心保存程式版本與結構化診斷，瀏覽器負責互動 |
| 虛擬硬體 | 瀏覽器產生輸入，服務以執行目錄中的 `pins` 檔傳給程式 | 核心統一管理 GPIO、IMU、觸控，由轉接器提交操作 |
| 顯示 | 程式輸出繪圖指令，瀏覽器以 Canvas 呈現 | 核心維護可截圖的畫面，瀏覽器和 AI 可取得同一幀 |
| 應用程式網頁 | C++ 透過 [app_web.py](../source/app_web.py) 轉送請求，MicroPython 範例自行監聽 socket | 保留應用程式自訂 HTML、路由和保存方式。依工作階段隔離網址與資料 |
| 自動測試 | [現有測試](../tests/test_compatibility.py) 可在沒有瀏覽器時啟動服務並驗證程式輸出 | 擴充至完整無頭操作、畫面比對、權限與多工作階段測試 |

## 2. 模組與依賴方向

```mermaid
flowchart TB
    Browser["瀏覽器"] <-->|HTTP / SSE| Web["Web 轉接器"]
    Agent["AI 客戶端"] <-->|stdio| MCP["MCP Server（選用）"]
    CI["命令列 / CI"] --> CLI["CLI 轉接器"]
    MCP <-->|授權的本機 HTTP| Control["本機控制介面"]
    Web --> Core["Emulator Core"]
    Control --> Core
    CLI --> Core
    Core --> Session["工作階段與權限"]
    Core --> State["狀態與事件"]
    Core --> Project["程式版本、草稿與診斷"]
    Core --> Runtime["Runtime Manager"]
    Runtime --> Lang["Arduino C++ / MicroPython / CPython"]
    Core --> Device["Device 介面"]
    Device --> Virtual["Virtual Tab5"]
    Device -.-> Physical["Physical Tab5（未來）"]
    Lang <--> HAL["虛擬硬體介面"]
    Virtual <--> HAL
    HAL --> Frame["繪圖與影格緩衝區"]
```

- **依賴單向流入核心**。核心不匯入 MCP SDK、瀏覽器或 CLI。轉接器處理通訊格式，核心統一驗證權限與操作條件。
- **狀態只有一個權威來源**。每個工作階段由核心保存狀態。瀏覽器可暫存尚未同步的編輯內容，不能以舊快照覆蓋新版本。
- **分離三種網頁服務**。編輯器頁面供人操作，控制介面供已授權的轉接器使用，使用者程式的網站只提供該程式定義的路由。三者不共用憑證，應用程式網站無權操作編輯器或讀取工作階段資料。

### 目標目錄

下列路徑描述最終責任分配。搬移時保留根目錄的啟動入口，逐步更新測試與文件。

```text
source/                     server.py、tab5_mcp.py、check_setup.py、網頁與模擬用標頭及模組
emulator/
  core/                     Emulator、Session、State、Event Bus、Capabilities
  runtime/                  共用執行介面、編譯器、直譯器、程序管理
  hardware/                 GPIO、IMU、觸控、顯示、音訊、RTC、電源
  devices/                  裝置介面、虛擬 Tab5、未來的實機轉接器
  project/                  程式碼版本、檔案、草稿、應用資料
  debug/                    紀錄、錯誤解析與診斷
  network/                  使用者程式網頁的生命週期
adapters/
  web/                      HTTP 路由、狀態快照、SSE 事件
  cli/                      本機命令與 CI 操作
  mcp_server/               選用套件，含連線、權限、Tools、Resources、Prompts
web/                        編輯器、模擬畫面與硬體控制面板
sdk/
  arduino/                  M5Unified、WebServer、Preferences 模擬標頭
  micropython/              M5、machine 模擬模組
examples/                   一般範例及獨立的 MCP 使用範例
tests/                      核心、硬體、執行環境、Web、CLI、MCP 測試
```

## 3. 運行模式與連線生命週期

| 模式 | 啟動與連線 | 結束時的行為 |
| --- | --- | --- |
| Standalone（預設） | 使用原有 Start 腳本，由瀏覽器操作。無須安裝或載入 MCP | 維持既有草稿、應用資料與關閉流程 |
| AI Assisted | AI 客戶端透過 stdio 啟動 MCP Server。使用者明確指定要共用的工作階段 | MCP 中斷時解除授權，保留使用者開啟的模擬器 |
| Headless | MCP 或 CLI 啟動獨立工作階段，無須瀏覽器 | 停止子程序及應用網站，清除暫存資料，僅保留指定的測試結果 |
| Hardware（未來） | 明確選定實機，透過 USB Serial 或 Wi-Fi 連線 | 斷線後停止送出命令，不自動改用其他裝置 |

**連線策略**：預設採 Launch，建立獨立測試環境。Attach 僅連接使用者選定且已授權的現有實例。Launch 可指定是否開啟瀏覽器。Headless 表示無畫面介面的運行方式，可供 CLI 和 MCP 共用。

現有服務使用動態連接埠。規劃由啟動程序提供受限於目前使用者的本機連線資訊，包含實例 ID、端點與協定版本。授權憑證獨立交付，限工作階段使用。連接時核對實例與版本，過期資訊不得自動連回其他程序。

| 連線 | 初期方案 | 擴充條件 |
| --- | --- | --- |
| AI ↔ MCP | stdio，標準輸出只傳協定訊息 | 確有多客戶端需求後再評估 Streamable HTTP |
| MCP ↔ 核心 | 只綁定本機的 HTTP 控制介面，依授權範圍驗證請求 | 與編輯器共用核心邏輯，憑證及可用操作分開 |
| 瀏覽器 ↔ 核心 | REST 操作與快照，SSE 接收狀態變更 | 高頻雙向輸入超出需求時再評估 WebSocket |
| 執行環境 ↔ 虛擬硬體 | 先封裝既有檔案與串流通訊 | 日後可替換為其他程序間通訊，不改上層工具 |

## 4. 工作階段與狀態同步

目前由 [Events](../emulator/core/events.py) 在同一把鎖下產生連續的事件序號與快照。網頁接收 SSE，MCP 透過 `tab5_get_events` 依序號查詢。除了 `code_revision` 和 `state_revision`，另用 `input_revision` 避免 GPIO 輸出更新干擾面板輸入。詳見 [同步與重連](MCP.md#事件同步與重連)。

### 執行與資料邊界

| 資料 | 個人工作階段 | AI／CI 測試工作階段 |
| --- | --- | --- |
| 程式碼 | 使用者正在編輯的版本 | 空白、範例或明確授權的副本 |
| 草稿與檔案 | 保留既有自動儲存和選檔機制 | 獨立暫存目錄，預設不寫回原檔 |
| 應用資料 | 使用者的應用 ID 及持久設定 | 每次測試獨立資料根目錄，使用假金鑰 |
| GPIO、IMU、觸控、畫面 | 由使用者操作，明確 Attach 後可共用 | 每個工作階段獨立重置 |
| 日誌與診斷 | 限定保存量和可見範圍 | 依執行 ID 區分，輸出測試報告前遮蔽敏感資訊 |

每個請求必須能識別 `session_id` 和 `device_id`。每次執行另有 `run_id`，編輯內容使用 `code_revision`，硬體狀態使用 `state_revision`。高頻 IMU 變動不應使程式碼更新誤判為衝突。

- **編輯衝突**：提交變更需帶基準版本。若使用者已修改同一份程式，回傳衝突及新版本，讓使用者查看差異後決定是否套用。
- **執行生命週期**：Runtime 提供 prepare、compile、run、stop、status、logs 等操作。依能力決定是否需要編譯。編譯失敗、執行失敗、逾時及使用者停止需分別回報。
- **停止與重置**：停止指定執行及其網頁服務，釋放按住的觸控。重置虛擬裝置不刪除草稿或應用設定。清除持久資料須獨立授權。
- **診斷定位**：錯誤包含語言、階段、檔名、行列、訊息與程式版本。只有版本一致時才能對應到編輯器的錯誤行。

### 事件與可重現測試

事件包含工作階段、單調遞增序號、時間、來源、事件類型及必要資料。執行相關事件另帶執行 ID。重新連線可從上次序號續接；若紀錄已淘汰，先重新取得狀態快照。

| 類別 | 預計事件 |
| --- | --- |
| 裝置與編輯器 | `device.started`、`device.reset`、`editor.changed` |
| 程式執行 | `runtime.started`、`runtime.stopped`、`runtime.error`、`compiler.error` |
| 硬體與畫面 | `gpio.changed`、`imu.changed`、`touch.changed`、`display.updated` |
| 應用程式網站 | `app_web.started`、`app_web.stopped` |

以下以 G53 控制 G54 的程式為例。設定輸入成功只表示核心已接受操作，仍需驗證程式是否產生預期輸出。

```mermaid
sequenceDiagram
    participant A as AI
    participant M as MCP
    participant C as 核心
    participant P as 使用者程式
    participant B as 瀏覽器
    A->>M: 設定 G53 為 HIGH
    M->>C: 驗證工作階段、權限與輸入方向
    C-->>M: 回傳操作序號
    C-->>B: G53 已變更
    C->>P: 提供更新後的輸入
    P->>C: 寫入 G54 HIGH
    C-->>B: G54 已變更
    A->>M: 等待指定執行的 G54 HIGH
    M->>C: 檢查狀態及操作序號之後的事件
    C-->>M: 回傳符合條件的事件或逾時
    M-->>A: 測試結果與診斷
```

等待操作需設置逾時，並先檢查已發生的事件，避免漏掉快速回應。若測試要求驗證電位跳變，需先建立已知的初始電位。

## 5. MCP 介面規劃

以下為候選介面。依用戶端支援、裝置能力及授權範圍公布可用功能；核心仍須逐次檢查請求。初版先提供唯讀查詢。

### Tools

| 類別 | 預計工具 |
| --- | --- |
| 裝置查詢 | `tab5_list_devices`、`tab5_get_status`、`tab5_get_capabilities` |
| 生命週期 | `tab5_create_session`、`tab5_close_session`、`tab5_reset` |
| 編輯與執行 | `tab5_get_code`、`tab5_set_code`、`tab5_compile`、`tab5_run`、`tab5_stop` |
| 除錯 | `tab5_get_logs`、`tab5_get_errors` |
| GPIO | `tab5_get_pin_map`、`tab5_list_gpio`、`tab5_configure_gpio`、`tab5_set_gpio`、`tab5_get_gpio` |
| IMU | `tab5_set_acceleration`、`tab5_set_gyroscope`、`tab5_set_orientation` |
| 觸控 | `tab5_tap`、`tab5_press`、`tab5_release`、`tab5_swipe` |
| 畫面與應用網站 | `tab5_capture_screen`、`tab5_get_display_info`、`tab5_get_app_url` |
| 測試 | `tab5_wait_for_event`、`tab5_wait_for_gpio`、`tab5_run_test` |

`tab5_set_gpio` 只模擬輸入電位；輸出必須由受測程式驅動。`tab5_run_test` 僅接受已註冊測試案例。`tab5_get_app_url` 只回傳目前工作階段的有效應用網址，停止程式後失效。

### Resources

| 資源 | 用途 |
| --- | --- |
| `tab5://device/info`、`tab5://device/capabilities` | 目前裝置、語言環境和可用操作 |
| `tab5://hardware/pinmap`、`tab5://hardware/gpio`、`tab5://hardware/imu` | 腳位用途與授權範圍內的狀態 |
| `tab5://display/info` | 解析度、方向與畫面版本 |
| `tab5://runtime/status`、`tab5://runtime/errors` | 執行狀態與已過濾的診斷 |
| `tab5://docs/arduino`、`tab5://docs/micropython`、`tab5://docs/limitations` | 支援的 API、相容模式及實機差異 |

[已實作的 7 個工具和 11 個資源](MCP.md#可查詢的資料) 包含文件、腳位圖與單點觸控。結構化錯誤資源仍在規劃中。資源 URI 預設相對於目前授權的工作階段。沒有指定目標或存在多個候選裝置時，要求明確選擇。

### Prompts

- 建立應用程式：`create_arduino_app`、`create_micropython_app`。
- 分析與移植：`debug_program`、`check_portability`。
- 自動測試：`test_gpio`、`test_touch_ui`、`test_imu`、`test_app_settings`。

任務範本只能組合已授權的工具，不能擴大權限。

## 6. 畫面與實機抽象

### 無頭繪圖

階段 6 已在 AI 測試工作階段接入無頭影格。容器以受限的輸出通道送出繪圖指令，MCP 與獨立 CLI 都以 Pillow 重建畫面並提供 PNG。原有瀏覽器預覽仍由 Canvas 處理既有指令。操作與限制見 [擷取 AI 測試畫面](MCP.md#擷取-ai-測試畫面)。

無頭繪圖和 Canvas 沿用相同的指令格式，Canvas 作為比對基準。無頭繪圖使用 Python 和 Pillow 維護 1280 × 720 RGB888 影格，依語言轉換 Arduino RGB565 或讀取 MicroPython RGB888。兩者皆以左上角為原點，使用固定橫向畫面。

```mermaid
flowchart LR
    Runtime["程式繪圖指令"] --> Renderer["共用 Renderer"]
    Renderer --> Frame["影格緩衝區與 frame_id"]
    Frame --> Browser["瀏覽器預覽"]
    Frame --> PNG["按需輸出 PNG"]
    PNG --> AI["MCP 視覺驗證"]
    PNG --> CI["畫面回歸測試"]
```

截圖需附上 `run_id`、`frame_id`、寬高與方向，避免把上一輪的畫面誤當成目前結果。高頻更新可以合併，觸控按下與放開不可丟失。首階段只保證受測程式的顯示區，瀏覽器工具列和首頁示範另行評估。

### 階段 8 第 1 段 · 離線裝置選擇

[DeviceSession](../emulator/devices/__init__.py) 只向呼叫者提供的裝置清單查詢。這一段沒有 USB 或 Wi-Fi 探索器，也沒有新增 MCP 工具。既有瀏覽器、CLI 和 AI 模式仍使用原本的虛擬裝置。可用現有的 `RuntimeManager.snapshot` 或 `Lab.snapshot` 建立唯讀轉接器。

```python
from emulator.devices import DeviceSession, VirtualTab5

virtual = VirtualTab5(runtime.snapshot)
session = DeviceSession(lambda: [virtual])
devices = session.discover()
session.select("tab5-0")
if "imu" in session.capabilities():
    imu = session.read("imu")  # 需已有輸入資料
session.disconnect()
```

- `discover()` 只列出已連線裝置的識別碼、型號和虛擬標記，即使只有一台也需明確選擇。`status()` 回報連線狀態與目前選定的識別碼。未知識別碼回報 `not_found`，空白或重複識別碼回報 `invalid_device_id`。選擇失敗會清除舊目標。
- `capabilities()` 列出此介面支援的唯讀資料。虛擬裝置可讀 GPIO、IMU 與單點觸控。未選定、功能不支援、連線中斷與一般讀取失敗分別由 `DeviceError.reason` 回報 `not_selected`、`unsupported`、`disconnected`、`failed`。
- 同一連線必須持續提供同一個轉接器物件。同步呼叫時重新核對清單，讀取完成後也會再核對。若裝置消失、換成同名的新物件，或讀取時發生 `ConnectionError`，便作廢舊選擇，不回傳過期資料。需重新選定才可繼續，不自動切換裝置。沒有背景監聽或並行操作支援。
- [離線測試](../tests/test_devices.py) 使用記憶體內的假裝置與虛擬硬體快照。執行 `python3 -B -m unittest discover -s tests -p test_devices.py -v` 即可，不需要 Docker 或實機。

### 階段 8 第 2 段 · 模擬 USB Serial

[SerialDiscovery](../emulator/devices/usb_serial.py) 接受由呼叫者提供的記憶體模擬埠清單。每個 `SimulatedPort` 代表一次插入，重插需建立新物件。探索只查看模擬的產品名稱與序號，略過離線、非 Tab5 或序號格式不符的裝置。序號限 1–64 個英數字、底線或連字號。重複識別碼沿用 `DeviceSession` 的拒絕規則。清單中的裝置在首次查詢前仍是待核對的候選裝置。

1. 明確選擇後，首次呼叫 `capabilities()` 或 `read()` 才送出 `identify`。回應的 `data` 是能力名稱陣列。只保留 `imu`、`gpio`、`touch` 中實際支援的項目，快取限同一個連線物件。
2. `read` 請求附上 `channel`，回應的 `data` 必須是 JSON 物件。每次收到回應都核對 `version`、`seq`、`op`、`model` 與 `serial`。型號或序號不符視為斷線，清除選擇。識別與讀取之間若換機，也不會向替代裝置發送讀取命令。
3. 此模擬協定採 UTF-8 JSON，每行一筆，以 LF 結尾，版本為 1。每次請求對應一筆回應，可分段傳回，含換行最多 4096 位元組。格式、版本、操作或序列號不符回報 `invalid_response`。未收到換行就遇到空片段或資料結束，模擬逾時並回報 `failed`。連線消失時回報 `disconnected`。

[離線測試](../tests/test_usb_serial.py) 以位元組模擬請求和回應。執行 `python3 -B -m unittest discover -s tests -p test_usb_serial.py -v` 即可。不使用主機序列埠、USB 掃描或 pySerial。協定僅供測試，尚未驗證韌體、真實傳輸時限或裝置身分認證。

### 階段 8 第 3 段 · 模擬 Wi-Fi

[WifiDiscovery](../emulator/devices/wifi.py) 只讀取呼叫者提供的記憶體公告。每個 `SimulatedEndpoint` 代表一次連線，包含型號、序號、IPv4 位址與連接埠、到期時間及模擬回應函式。可更新同一物件的 `expires_at` 續期，重新連線必須換新物件。測試用手動時鐘推進時間，不開啟 socket 或掃描區域網路。

- 探索和選擇不發送封包。略過離線、過期、型號不符或序號與位址格式無效的公告。重複序號回報 `invalid_device_id`，多份公告共用同一位址與連接埠時回報 `ambiguous_endpoint`。
- 選定後首次查詢才進行 `identify`。Wi-Fi 與 USB Serial 共用[唯讀協定](../emulator/devices/_protocol.py)，支援 `imu`、`gpio`、`touch` 的交集。Wi-Fi 每次以一個 UTF-8 JSON 資料包模擬請求，回應最多 4096 位元組。另核對來源位址、連接埠和連線識別碼 `session`，避免重連時誤收舊回應。
- 遺失單一封包（回應為 `None`）回報 `failed`，不自動重試。來源或請求資訊不符回報 `invalid_response`。離線、公告到期、位址變更、端點替換或裝置身分不符會中止操作並清除選擇。重新選擇後才能繼續。
- [離線測試](../tests/test_wifi.py) 可用 `python3 -B -m unittest discover -s tests -p test_wifi.py -v` 重跑。此模型沒有實際 Wi-Fi 配對、網路探索、加密或身分認證。`session` 只用來比對回應。未驗證真實網路時序或 Tab5 韌體。

### 階段 8 第 4 段 · 離線部署模擬

[simulate_deployment](../emulator/devices/deployment.py) 只接受已選定的模擬 USB Serial 或 Wi-Fi 裝置。測試端點在記憶體內保存位元組，不執行程式。原有 `DeviceSession.read()` 仍只提供唯讀資料，沒有新增 MCP、CLI 或瀏覽器部署入口。

| 操作 | 輸入 | 模擬目標 |
| --- | --- | --- |
| `arduino_flash` | 模擬已編譯的 Arduino C++ 韌體映像 | `firmware.bin` |
| `micropython_upload` | 不含 NUL 的 UTF-8 程式碼 | `main.py` |

1. 輸入限非空的不可變 `bytes`，上限 1 MiB。先用 `identify` 核對型號、序號和本次操作能力，不沿用唯讀查詢快取。
2. 由可信任的呼叫端以 `approve(plan)` 模擬逐次授權。計畫包含裝置、操作、目標、大小及 SHA-256。只接受明確的 `True` 回傳值，沒有預設授權。再次部署或改換操作必須重新授權。授權後再次識別，重新選擇同一台也會使本次授權失效。
3. `begin` 指定目標與內容摘要，`chunk` 每次傳送最多 1024 位元組並核對傳輸識別碼及下一筆位移。測試端點收到 `finish` 後核對長度與摘要，通過後才替換模擬內容。呼叫端再核對回執中的目標與摘要。
4. `DeploymentError` 提供 `stage`、`reason` 與 `outcome_unknown`。未授權、能力不足、換機、拒絕寫入、傳輸逾時、摘要不符與斷線可分別判斷。若已送出 `finish` 卻未取得可信的結果，標記結果未確定，不自動重試。斷線後須重新選擇及授權。

執行 `python3 -B -m unittest discover -s tests -p test_deployment.py -v` 重跑[部署測試](../tests/test_deployment.py)。這些案例沒有編譯 Arduino、驗證實機韌體格式、執行 MicroPython、重置裝置或存取實體儲存媒體。模擬授權與摘要核對不能取代實機身分認證或韌體簽章驗證。

### 階段 8 第 5 段 · 離線 Serial Monitor

[SerialMonitor 與 SerialLog](../emulator/devices/serial_monitor.py) 在模擬 USB Serial 或 Wi-Fi 通道上使用 `identify`、`serial_status` 和 `serial_logs`。先明確選擇裝置，確認支援 `serial_monitor`，再由可信任呼叫端以 `approve(stream)` 核准讀取該裝置、語言與執行輪次的日誌。回傳值必須為 `True`。唯讀硬體查詢不會取得日誌權限。

1. 每次執行建立獨立的 `SerialLog(run_id, language)`，使用新的執行識別碼與 `cpp` 或 `py`。只將序列輸出位元組交給 `feed()`，不要混入模擬器繪圖、GPIO 或錯誤通道。支援分段 UTF-8、LF、CRLF、空白行。`finish()` 會送出最後尚未換行的內容，`finish(failed=True)` 可模擬執行失敗。
2. 裝置端只在記憶體保留最近 128 行，每行最多 256 位元組。每個監視器獨立追蹤游標，`read()` 每次最多讀取兩行。`dropped` 表示已被覆蓋而無法讀取的行數。空頁且 `eof=False` 表示尚無新行。末頁的 `failure` 可回報 `runtime_failed`，讀完末頁後自動關閉，也可手動 `close()`。
3. 逾時回報 `timeout`，保留游標供手動重讀。超長行、無效編碼、錯誤回應、重跑、重新選擇或斷線會使監視器失效。換機時丟棄延遲回應，不自動切換到其他裝置。重新開啟需再次授權。

[離線測試](../tests/test_serial_monitor.py) 執行[固定雙語範例](../examples/SerialMonitor/)。C++17 測試用 `TAB5_MONITOR_TEST` 啟用範例內的 Serial 輸出轉接器，MicroPython 由原生直譯器執行。缺少對應工具時會略過該語言的輸出測試。以 `python3 -B -m unittest discover -s tests -p test_serial_monitor.py -v` 重跑。

本段採同步輪詢，不開啟實體串列埠，沒有新增瀏覽器、CLI 或 MCP 日誌入口。一般模擬器與 Docker 的繪圖協定維持原狀。讀取結果包含原始文字，未自動遮蔽敏感資料，請勿在範例中輸出憑證或真實金鑰。

### 階段 8 第 6 段 · 離線硬體狀態比對

[硬體比對模組](../emulator/devices/comparison.py) 使用已選定的 `DeviceSession`。呼叫 `read_hardware(session)` 先確認三個通道都可用，再依序讀取 GPIO、IMU 與觸控。呼叫 `compare_hardware(session, snapshot)` 可用同一情境下的模擬器快照作為預期值，例如 `RuntimeManager.snapshot()` 或 `Lab.snapshot()` 的結果。兩者只讀取資料，不設定實體輸出。

| 項目 | 比對方式 |
| --- | --- |
| GPIO | 分別比對 G0–G54 的輸入、輸出及 0／1 電位。缺少或多出的腳位也列為差異，缺值以 `None` 表示 |
| IMU | 逐軸核對加速度和角速度。預設精確比對，可分別設定絕對容差 `accel_tol`（g）及 `gyro_tol`（度／秒）。讀值沿用核心輸入格式的數值上限，絕對值不超過 2000 |
| 觸控 | 核對按下狀態，雙方均按下時比對 1280 × 720 畫面內的整數座標。放開時忽略保留的舊座標 |

- 成功讀取後，`reading` 保存裝置資訊與讀值。`matched` 表示是否一致，`differences` 逐項列出欄位、預期值、實際值與容差。比對不符不會中斷連線。
- 讀取失敗會拋出 `HardwareError`，可查詢 `channel` 和 `reason`。缺少能力、資料格式錯誤、逾時、重新選擇、掉線或換機都不回傳部分比對結果。逾時不自動重試，斷線後須重新選擇。
- 三個通道可在各自的回應中附上相同的非負整數 `state_revision`。版本不同或只有部分通道提供版本會回報 `state_changed`。全部省略時只能確認讀取來自同一連線，無法保證同一時刻取樣。裝置版本與模擬器版本各自獨立。

執行 `python3 -B -m unittest discover -s tests -p test_hardware_comparison.py -v` 重跑[離線測試](../tests/test_hardware_comparison.py)。案例使用模擬 USB Serial 與 Wi-Fi，重播 [GPIO 與 IMU 情境](../examples/HardwareScenario/scenario.json) 並測試觸控及故障。測試替身依雙語範例的門檻計算輸出，未執行實機韌體，也未驗證電氣、時序或感測器校準。

### 階段 8 第 7 段 · 模擬 USB Serial 離線整合重播

在專案根目錄執行 `python3 -B -m unittest discover -s tests -p test_usb_replay.py -v`。第 7 段的 [MicroPython 案例](../tests/test_usb_replay.py)使用[共用部署測試端點](../tests/deployment_peer.py)與一份[固定 MicroPython 範例](../examples/UsbReplay/main.py)，不列舉主機序列埠，不需要 Docker 或網路。

1. 在兩台模擬裝置中依序號選定目標，檢查讀取能力、上傳權限及身分。確認部署回執、檔案及摘要後，測試端點才建立新 `run_id`。若最後回執遺失，部署狀態為 `unknown`，不自動重送或啟動。
2. 主機在暫存目錄內執行專案內受信任的固定範例，使用 `source/M5.py` 和 `source/machine.py`。優先使用 `MICROPYTHON` 或 PATH 中的 `micropython`，找不到時採 CPython 相容模式。模擬上傳的內容只供核對，不執行裝置傳回的程式。
3. G53 為高電位、觸控按在 (640, 360)、X 軸加速度為 0.75 g 時，預期 G54 為高電位。測試把 GPIO 輸出指令和序列文字分流，另行授權監視該輪日誌，讀到結束後再比對三個硬體通道。日誌和輸入樣本來自同一份範例輸出，基準由固定輸入與預期 G54 電位建立。
4. `compare_hardware(..., run_id=...)` 要求基準快照與三個通道都屬於指定輪次。這組重播也要求三個通道提供一致的 `state_revision`。舊基準、舊日誌、舊讀值或不同版本不得產生成功結果。未指定 `run_id` 的原有比對流程保持相容。
5. 報告分開記錄部署、執行與比對結果，失敗時保留步驟、原因及必要的欄位差異，不附原始日誌或程式。固定案例最多讀取三頁，不自動重試。結束時關閉監視器並解除選擇。重播包含兩輪正常執行、拒絕授權、執行失敗、換機、斷線及數值不符。

### 階段 8 第 8 段 · Arduino C++ 與 MicroPython 共用 USB 重播

[Arduino 固定範例](../examples/UsbReplay/UsbReplay.ino)與 [MicroPython 範例](../examples/UsbReplay/main.py)共用輸入、序列輸出格式、硬體基準及 16 項驗收案例。每種語言都在兩台模擬裝置中選定同一指定目標，連續完成兩輪部署，逐輪確認操作、裝置、目標、內容摘要與獨立的日誌讀取授權。

- C++ 測試以 C++17 編譯器、`source/M5Unified.h` 和 `TAB5_USB_REPLAY` 測試用 Serial 轉接器，在暫存目錄編譯一次。使用本機執行檔的位元組模擬 `arduino_flash` 寫入 `firmware.bin`。核對部署回執與模擬儲存內容後，只啟動原本由本機編譯的檔案。這份映像僅供離線測試，不能燒錄至 Tab5。
- 監視器只接受同裝置、同輪次且語言為 `cpp` 的日誌。測試從輸出分離 G54 電位，核對 G53、六軸 IMU 與單點觸控。每輪結束均關閉監視器並解除選擇。
- Arduino 另有 4 項驗收，涵蓋僅支援上傳的裝置拒絕燒錄、分段燒錄中斷後保留舊映像、映像損壞時停止啟動，以及拒讀誤標為 MicroPython 的日誌。最後回執遺失仍視為結果未確定，不自動重試。

在專案根目錄執行 `python3 -B -m unittest discover -s tests -p test_usb_replay.py -v` 可重跑兩種語言，附加 `-k ArduinoReplayTests` 可單跑 Arduino。缺少 C++17 編譯器時會略過 Arduino 測試。這些案例未開啟實體串列埠，未驗證 ESP32-P4 工具鏈或實機開機。

### 階段 8 第 9 段 · 模擬 Wi-Fi 雙語整合重播

[Wi-Fi 測試](../tests/test_wifi_replay.py)與 [USB Serial 測試](../tests/test_usb_replay.py)使用[共用重播流程](../tests/device_replay.py)。兩種通道沿用相同的 [Arduino C++](../examples/UsbReplay/UsbReplay.ino) 和 [MicroPython](../examples/UsbReplay/main.py) 固定範例。Wi-Fi 測試只注入記憶體端點、模擬資料包及手動時鐘，不開啟 socket、不探索主機網路。

- 每輪從兩台不同位址的候選裝置依序號選定目標，確認未選定的裝置沒有收到命令。分別授權部署及讀取日誌，核對部署回執、執行輪次、序列輸出、GPIO、六軸 IMU 與觸控讀值。成功與失敗都解除選擇，不自動切換裝置。
- Wi-Fi 每種語言另測 9 個案例。公告過期或位址衝突時停止選擇。讀日誌期間可續期，部署中變更位址或最後一筆硬體回應抵達時公告過期則中止。分段回執遺失時停止傳輸，最後回執遺失時回報部署結果未確定，不重送或執行。
- 來源位址錯誤的日誌封包與舊連線的硬體回應都會被拒絕。重連測試刻意重用相同的序號、位址、執行編號與請求序號，確認僅連線識別碼不同時仍能排除舊回應。這項檢查不提供身分認證或傳輸加密。

在專案根目錄執行 `python3 -B -m unittest discover -s tests -p test_wifi_replay.py -v` 可單跑 Wi-Fi。改用 `-p 'test_*_replay.py'` 可同時重跑兩種通道。編譯器與 MicroPython 相容模式沿用前兩段的設定。此處只驗證離線協定和流程，未測試實際 Wi-Fi 配對、路由、延遲、掉包率或韌體。

### 階段 8 第 10 段 · 四種離線重播結果比對

[跨組合測試](../tests/test_replay_matrix.py)沿用[共用重播流程](../tests/device_replay.py)，使用相同的固定輸入，分別執行 Arduino C++ 和 MicroPython 的模擬 USB Serial、Wi-Fi 案例。每組獨立選擇裝置、核對授權與同輪資料，結束後解除選擇。測試刻意讓各組使用不同的執行編號，跨組合時不比較執行編號、連線識別碼、版本號或映像摘要。

- `compare_runs()` 要求 `cpp/usb`、`cpp/wifi`、`py/usb`、`py/wifi` 四組齊全。`stages` 分列部署、執行及硬體比對狀態。四組都通過各自的固定基準，且 GPIO、六軸 IMU 和觸控的有效欄位一致時，`passed` 才為真。本案例使用精確比對。
- `differences` 按組合列出與基準不同的欄位、預期值、實際值及數值差（實際值減預期值）。`divergent` 列出完成讀取的組合間有哪些欄位不一致。即使四組都偏移同樣的值，仍會由基準檢查識別。
- `failures` 按組合保留未能完成比對的步驟與原因。最後部署回執遺失時，該組為 `unknown`，不啟動、不重試。未取得完整樣本的組合不參與欄位比對，缺值不補零。摘要排除原始程式碼、日誌及封包。

在專案根目錄執行 `python3 -B -m unittest discover -s tests -p test_replay_matrix.py -v`。此檔名不符合原本的 `test_*_replay.py`，只跑該模式會漏掉跨組合測試。需有 C++17 編譯器，否則整組略過。MicroPython 沿用既有相容模式。測試只使用本機固定範例和記憶體端點，未驗證實機時序或感測器誤差。

### 階段 8 第 11 段 · 多組固定輸入與邊界值

[四組比對測試](../tests/test_replay_matrix.py)的 `BOUNDARIES` 依序定義 14 組輸入與獨立的 G54 預期值。每組都透過[共用重播流程](../tests/device_replay.py)執行雙語與兩種模擬通訊的四種組合，共 56 次正常重播。固定範例只在 G53 為高、觸控按下且 X 軸加速度大於 0.5 g 時將 G54 設為高。

- X 軸依序輸入 0.499、0.5、0.501 g，G54 預期為低、低、高。維持 0.501 g 切換 G53 至低再回高，G54 應跟隨切換。另測 X 軸 ±2 g 與三軸角速度各 ±360 °/s。
- 觸控涵蓋 (0, 0) 與 (1279, 719)。在右下角放開再按下，G54 應先降至低再回高。放開時硬體比對忽略座標，序列樣本仍依輸入核對。
- 每種組合沿用自己的模擬端點，逐輪重新選擇、授權及部署。最後將 G53 設低、放開觸控並令 X 軸落在門檻，再恢復初始輸入，確認讀值與第一輪一致。

比對拒絕混用不同案例的報告。故障測試涵蓋過期日誌、過期硬體樣本、沿用新執行編號的舊日誌內容、殘留的 G54 電位及授權失敗後的恢復。這些檢查採用固定值精確比對，未涵蓋連續執行中的按鍵彈跳、感測器雜訊或實機延遲。

### 階段 8 第 12 段 · 四種組合的 IMU 容差

[共用重播流程](../tests/device_replay.py)沿用第 6 段的逐軸絕對容差。加速度用 `accel_tol`（g），角速度用 `gyro_tol`（°/s），預設皆為零。[四組比對](../tests/test_replay_matrix.py)要求完整樣本使用相同容差。每一軸均須通過兩項檢查，等於容差時通過。

- **各組與基準。** 讀值與固定基準的絕對差不得超過容差。即使四組同向偏移相同幅度，超限仍會失敗。`differences` 依組合與軸列出預期值、實際值、有正負號的差值及容差。
- **各組彼此。** 同一軸的最大值減最小值不得超過同一容差。以基準 0.75 g、容差 0.125 g 為例，0.6875 g 與 0.875 g 各自合格，但相差 0.1875 g，整體失敗。`divergent` 列出該軸各組讀值，`imu_spans` 記錄超限的差距與容差。斷線等未完成案例仍計為失敗，不補值。

測試在固定範例產生序列日誌後才加入模擬讀值偏差。序列樣本、GPIO、觸控按下狀態與按下時的座標仍精確核對。G54 的 X 軸判斷維持嚴格大於 0.5 g。邊界測試採可精確表示的二進位分數，測試容差不代表實機精度或校準結果。

### 階段 8 第 13 段 · 模擬操作確認與授權失效

[部署](../emulator/devices/deployment.py)與 [Serial Monitor](../emulator/devices/serial_monitor.py) 的 `approve` 參數可傳入 [ConfirmOnce](../emulator/devices/confirmation.py)。呼叫端先選定裝置，以 `ConfirmOnce(session, expected, decide)` 綁定本次選擇、預期的 `Deployment` 或 `Stream` 及可信任的決策回呼。部署核對裝置、操作、目標、大小與 SHA-256，日誌核對裝置、語言與執行編號。只有實際請求符合預期才呼叫回呼，且只接受明確的 `True`。

| 情況 | 結果 |
| --- | --- |
| 拒絕、取消、回傳數字 1 | `denied` |
| 重用已進入確認步驟的物件，包含上次拒絕或內容不符 | `confirmation_used` |
| 更換選擇、同序號重連後重新選擇、跨通道使用 | `selection_changed` |
| 部署與日誌確認互用 | `operation_changed` |
| 同大小不同內容或待確認的日誌輪次已變更 | `confirmation_changed` |

[四組重播測試](../tests/test_replay_matrix.py)涵蓋 Arduino C++ 與 MicroPython 的模擬 USB Serial、Wi-Fi。確認失敗時允許識別及狀態查詢，但不傳送部署寫入或讀取日誌內容的請求。已開啟的監視器在重連後無法繼續讀取，遇到程式重跑時以舊編號讀取會收到 `run_changed` 並關閉。每個案例最後重新選擇及確認，驗證固定範例部署與兩頁日誌讀取恢復。變更過的測試位元組只在模擬端核對，不執行。

確認物件僅適用同步、單程序的離線流程。仍支援既有逐次決策回呼，單次使用限制只適用於 `ConfirmOnce`。尚無使用者確認視窗、實機身分認證或跨程序授權。執行 `python3 -B -m unittest tests.test_replay_matrix.ConfirmationTests -v` 可單獨驗證。

### 階段 8 第 14 段 · 模擬操作摘要與確認提示

[OperationPrompt](../emulator/devices/operation_prompt.py) 沿用 `ConfirmOnce`，將本次選擇與預期的 `Deployment` 或 `Stream` 綁定。呼叫端可預覽 `prompt.summary`。實際請求通過核對後，才將同一份繁體中文純文字交給 `ask`，只接受明確的 `True`。如需在本機終端機確認，可明確選用以下回呼。

```python
from emulator.devices.operation_prompt import OperationPrompt, terminal_confirm

# session 已選定模擬裝置，plan 為待核對的 Deployment
prompt = OperationPrompt(session, plan, terminal_confirm)
receipt = simulate_deployment(session, plan.operation, payload, approve=prompt)
# 取得本輪 Stream 後，另建日誌提示
monitor = SerialMonitor(session, approve=OperationPrompt(session, stream, terminal_confirm))
```

- 提示標明模擬通道、型號及序號。燒錄或上傳另列操作、目標檔名、位元組數與 SHA-256。日誌提示列出讀取操作、語言及執行編號。僅組合指定欄位，不顯示程式原文、日誌內容、封包或連線識別碼。無效欄位回報 `invalid_summary`。
- 終端機輸入「確認」才繼續。空白、其他文字、EOF 或 Ctrl+C 均拒絕操作。已進入確認的提示不能重用。換機、重連、改檔或重跑後需重新建立提示。使用單次確認時，Serial Monitor 在核准後再次查詢輪次與語言，若核對期間程式重跑，回報 `run_changed` 並停止，不讀取日誌內容。
- 執行 `python3 -B -m unittest tests.test_replay_matrix.PromptTests -v` 重跑[四組離線測試](../tests/test_replay_matrix.py)。測試以假金鑰及模擬輸入驗證提示，並逐案確認能重新部署和讀取兩頁日誌。終端機回呼僅供本機同步呼叫，不會自動啟用，也未新增瀏覽器、MCP 或實機入口。

### 階段 8 第 15 段 · 瀏覽器模擬裝置確認對話框

在專案根目錄執行 `python3 -B -m tests.browser_review`，以瀏覽器開啟終端機印出的本機網址。按 Ctrl+C 停止。這是獨立的[離線測試服務](../tests/browser_review.py)，只綁定 `127.0.0.1` 的隨機連接埠，不改動一般模擬器、CLI 或 MCP。需要 C++17 編譯器。MicroPython 沿用既有的本機直譯器及 CPython 相容模式。主機僅執行專案內受信任的 UsbReplay 固定範例，不接收使用者程式、路徑或部署檔。

1. 在[測試頁](../source/DeviceReview.html)選語言與模擬通道，按模擬燒錄或上傳。核對 `OperationPrompt` 的純文字摘要，包含完整 SHA-256。預設焦點為取消。按取消、Esc 或關閉按鈕皆不部署。
2. 確認部署後，另行核對日誌提示的語言與輪次。頁面僅顯示讀取行數與執行編號。取消日誌後仍可重新要求確認。
3. 每次載入取得獨立的頁面識別與記憶體裝置。伺服器核對 Host、Origin 及分頁識別。每頁最多一個待確認提示，60 秒到期。分頁內以鎖保護核對及消耗提示的流程，只有布林值 true 能核准。瀏覽器不決定目標檔案或摘要。部署與讀取前再由單次確認流程核對實際操作。
4. 分頁離開時嘗試撤銷，重載須重新確認。伺服器最多保留 32 個分頁，超額淘汰最早建立者。逾時或錯誤不會自動重送。此機制防止分頁誤用，無法抵禦已取得該頁權限的腳本或替代實機認證。

執行 `python3 -B -m unittest tests.test_browser_replay -v` 重跑[本機 HTTP 測試](../tests/test_browser_replay.py)，需要允許回環監聽。四種組合各驗證摘要、拒絕、並行重送、跨頁隔離、到期、重選或改檔、換輪及關閉後恢復。另在瀏覽器驗證 320 像素寬度下的摘要換行、焦點、Esc、關閉、連按確認及兩個分頁的狀態。HTTP 測試不會啟動瀏覽器。

### 階段 8 第 16 段 · 瀏覽器端對端自動化測試

[Python 測試入口](../tests/test_device_review_e2e.py)沿用第 15 段的固定範例與回環服務。每組使用一個新的瀏覽器工作階段，讓 [Playwright 測試程式](../tests/device_review_e2e.mjs)操作兩個一般分頁與一個短時效分頁。測試結束後關閉分頁、瀏覽器與兩個服務，清理本輪 C++ 編譯目錄。測試不會連接實機或使用個人瀏覽器設定檔。

從專案根目錄執行。需要 Node.js、npm、Python、C++17 編譯器與回環監聽權限。以下示例將選用套件和瀏覽器安裝在使用者快取目錄，首次安裝需要網路。保留環境變數後可離線重跑最後一行。

```sh
E2E_HOME="${XDG_CACHE_HOME:-$HOME/.cache}/tab5-e2e"
export NODE_PATH="$E2E_HOME/node_modules"
export PLAYWRIGHT_BROWSERS_PATH="$E2E_HOME/browsers"
npm install --prefix "$E2E_HOME" --ignore-scripts --no-audit --no-fund playwright@1.66.1
node "$NODE_PATH/playwright/cli.js" install chromium --only-shell
TAB5_TEST_BROWSER=chromium python3 -B -m unittest tests.test_device_review_e2e -v
```

- **測試範圍**　Arduino C++ 和 MicroPython 各用模擬 USB Serial 與 Wi-Fi 執行一次，共 4 項。逐組核對 320 × 640 視窗中的完整摘要、檔案長度及獨立計算的 SHA-256，驗證預設取消焦點、Esc、取消按鈕、關閉、Tab 與 Enter，並獨立確認讀取 3 行日誌。
- **狀態隔離**　同一工作階段的兩個分頁都部署至 `run-1`。A 取消時 B 的提示須保持開啟，A 連按確認後只前進到 `run-2`，B 仍讀取 `run-1`。提示開啟時重載須回到未部署狀態。另一服務將 60 秒時效縮短為 4 秒，等待實際逾時提示後，重新確認可讀取同輪日誌。伺服器拒絕跨頁回覆及並行重送的細節仍由第 15 段 HTTP 測試覆蓋。
- **結果判讀**　未指定 `TAB5_TEST_BROWSER` 時略過選用測試。缺少 Node.js、Playwright 套件或編譯器時查看略過原因。已指定引擎但無法啟動時回報失敗，與操作驗證失敗分開定位。可另選 `firefox` 或 `webkit`，需先安裝對應引擎。每個引擎的 4 項結果與既有 208 項離線回歸分列。失敗訊息限測試步驟及固定原因，不輸出原始頁面、分頁識別、提示編號或日誌內容。

### 階段 8 第 17 段 · Docker 內的獨立 Playwright 驗證

在限制 Mach 通訊埠註冊的 macOS 執行環境，Chromium 可能在載入測試頁之前就退出。若看到 `macOS Mach port denied`，可使用本機 Linux Docker 引擎執行同一套測試。這條路徑不變更 macOS 權限，也不需要開啟主機瀏覽器或手動啟動測試頁。

從專案根目錄執行以下指令。首次建置需要網路，之後可離線重跑。若有調整瀏覽器或套件的相依版本，重新加上 `--build`。

```sh
# 建置獨立映像，先驗證 Arduino C++ 與模擬 USB Serial
python3 -B tests/run_browser_e2e.py --build --smoke --verbose

# 重跑完整四組，包含上述單組
python3 -B tests/run_browser_e2e.py --verbose
```

- [執行入口](../tests/run_browser_e2e.py)只接受本機 Docker 通訊端。建置時只傳送[相依套件定義](../tests/browser-e2e.Dockerfile)，使用獨立映像 `tab5-browser-e2e:1`，不替換 `tab5-sandbox:1`。測試時經標準輸入傳送列明的原始碼、固定範例及測試檔案。只改原始碼時不用重建映像。
- 容器使用非 root 帳號、唯讀根檔案系統及暫存工作目錄，無對外網路、主機目錄掛載或實體裝置映射。瀏覽器與兩個 HTTP 服務在同一容器內透過回環通訊。測試結束或中斷時清除該次容器，保留相依映像供重跑。只用於受信任的固定測試。
- [Python 入口](../tests/test_device_review_e2e.py)沿用前段四個 unittest 案例。容器使用原生 MicroPython、主機模擬用 C++ 編譯產物和 [Node.js Playwright](../tests/device_review_e2e.mjs)。`TAB5_CHROMIUM_PATH` 在映像內指定 Linux 套件提供的 Chromium。未設定時仍採 Playwright 原有選擇。不同引擎及套件版本的結果應分列。
- `--verbose` 列出語言、通道及操作步驟。啟動失敗、載入失敗和操作斷言失敗分開定位，不顯示頁面原文、日誌或識別憑證。容器入口遇到失敗、零項或略過時回傳非零狀態。未指定引擎的一般 unittest 探索仍會略過選用測試。四組必須各自完成且沒有略過，另列於原有 208 項之外。

本次在 Docker Desktop 的 Linux ARM64 環境，以 Alpine 3.22.8、Python 3.12.16、原生 MicroPython 1.24.1、Node.js 22.24.0、Playwright 1.66.1 和 Chromium 142.0.7444.59 執行。Arduino C++ 與 MicroPython 經模擬 USB Serial、Wi-Fi 四組皆通過，無略過。此結果限上述 Linux 環境，macOS 執行沙箱的 Mach 通訊埠限制仍在。Alpine 套件可能隨重建更新，請以測試輸出的引擎版本為準。

### 階段 8 第 18 段 · CI 的四組瀏覽器驗收

[相容性工作流程](../.github/workflows/compatibility.yml)在推送或手動觸發時，另以 `browser-e2e` 工作在 Ubuntu 執行。先跑[判定與清理測試](../tests/test_browser_ci.py)，再以第 17 段的獨立映像執行四組 Chromium 驗收。一般安裝器與 MCP 不需要安裝瀏覽器。主機的 208 項離線回歸與 Docker 的 4 項端對端測試分開計數，CI 判定測試另列。

| 必須執行的方法 | 語言 | 模擬通道 |
| --- | --- | --- |
| `test_cpp_usb` | Arduino C++ | USB Serial |
| `test_cpp_wifi` | Arduino C++ | Wi-Fi |
| `test_py_usb` | MicroPython | USB Serial |
| `test_py_wifi` | MicroPython | Wi-Fi |

[容器內的測試入口](../tests/test_device_review_e2e.py)先核對方法清單，再逐項檢查 Playwright 成功完成的語言與通道。每個方法必須剛好完成指定流程一次。漏跑、多出方法、重複執行、通道錯配、略過、啟動失敗或操作斷言失敗都會使工作失敗。`--smoke` 僅供單組試跑，CI 執行完整四組。檢查日誌時可依容器架構、版本、語言、通道與操作步驟定位問題。

[執行程式](../tests/run_browser_e2e.py)在正常結束、失敗或用戶端逾時後清理本次容器，按完整名稱核對是否仍存在。逾時回傳 124，查詢失敗或有殘留也會失敗。CI 另用 `always()` 檢查執行中及已停止的測試容器，不批次刪除其他容器。

從專案根目錄重現 CI 的兩個測試步驟。若 Docker Desktop 未啟動，先暫停並通知使用者，待使用者確認開啟後再以 `docker info` 確認 Linux 引擎可用。

```sh
python3 -B -m unittest tests.test_browser_ci -v
python3 -B tests/run_browser_e2e.py --build --verbose
```

### 階段 8 第 19 段 · 本機 Docker 故障重播與恢復

[故障重播測試](../tests/test_browser_faults.py)只在明確執行下列命令時啟用。一般 unittest 探索會略過這六項，第 18 段的 CI 工作仍沿用正常驗收。從專案根目錄執行前，先確認 Docker Desktop 的 Linux 引擎可用。若尚未啟動，依前段規則暫停並等待使用者確認。

```sh
# 初次使用時，依第 17 段先建置 tab5-browser-e2e:1
python3 -B -m tests.test_browser_faults
```

測試使用本機既有映像，不會下載或重建映像。每次故障注入只複製[容器入口](../tests/run_browser_e2e.py)列明的檔案到獨立暫存目錄，在副本中替換唯一一處測試程式碼。若來源已變更而無法唯一定位，該案例會失敗。一般執行入口沒有新增故障選項。

| 重播順序 | 操作與通過條件 |
| --- | --- |
| 1. 缺少組合 | 讓完整測試找不到 `test_py_wifi`，核對方法清單不符、其餘三項名稱及結束碼 `1` |
| 2. 啟動失敗 | 指定不存在的 Chromium 執行檔，核對 `launch`、`missing browser executable` 與結束碼 `1` |
| 3. 摘要不符 | 將預期檔案大小增加 1 位元組，核對窄螢幕摘要步驟的 `summary mismatch` 與結束碼 `1` |
| 4. 執行逾時 | Chromium 載入本機頁面後刻意等待 60 秒。須先收到已載入的標記，再由 Docker 用戶端於 15 秒期限回傳 `124`。若啟動過慢而未到達注入點，該案例會失敗 |
| 5. 已停止容器 | 刻意保留一個已結束的測試容器，確認殘留檢查會拒絕，再依建立時取得的容器 ID 移除並複查 |
| 6. 四組恢復 | 由原始專案執行正常入口，核對四個方法、`Browser matrix passed (4/4)` 及成功結束碼 |

第 2–4 項使用 Arduino C++ 與模擬 USB Serial 單組試跑。每次只查驗及清理自己的容器，故障檢查不印出完整頁面或程序輸出。恢復驗收涵蓋雙語與雙通道，內層四組計入原有 222 項基準一次。外層六項重播結果另列。

### 階段 8 第 20 段 · 可手動啟用的 CI 故障重播

[Tab5 compatibility 工作流程](../.github/workflows/compatibility.yml)新增獨立的 `browser-faults` 工作。在手動執行工作流程時勾選 `browser_faults` 才會啟用，預設關閉。推送時不跑故障重播。既有工作仍照常執行，包括正常四組驗收的 `browser-e2e`。兩個工作分別建置映像，不共用容器或執行結果。

1. **判定測試。** 在 Ubuntu 以 Python 3.13 執行[七項單元測試](../tests/test_browser_fault_ci.py)，模擬漏跑、替換案例、略過、非預期錯誤、清理失敗和恢復結果不完整等情境。即使最後四組恢復成功，先前的失敗仍會使整次重播失敗。
2. **映像與重播。** 沿用[本機 Docker 檢查與建置程序](../tests/run_browser_e2e.py)建立 `tab5-browser-e2e:1`，再用 `python -B -m tests.test_browser_faults` 明確執行前段六項。工作時限 30 分鐘，重播步驟時限 20 分鐘。首次建置需連網，測試容器只使用內部回環通訊。
3. **驗收。** [重播入口](../tests/test_browser_faults.py)核對六個方法及順序，要求全部成功且沒有略過。最後的恢復流程須回傳成功，四個語言與通道方法各出現一次，並有完整的成功訊息。日誌可核對 `Browser recovery passed (4/4)` 和 `Browser fault replay passed (6/6)`。診斷不附上完整的瀏覽器輸出。
4. **清理。** 測試只清理自身建立的容器。工作最後的 `always()` 步驟另以 `docker ps -aq` 檢查執行中及已停止的 `tab5-review-` 測試容器。查詢失敗或有殘留均使工作失敗，不批次刪除其他容器。

本機可用 `python3 -B -m unittest tests.test_browser_fault_ci -v` 單獨核對判定邏輯，無須 Docker。實際重播依第 19 段執行。原有 228 項已包含六項重播和四組恢復，新增七項判定測試另計。遠端工作結果須以 GitHub Actions 的實際執行紀錄為準。

### 階段 8 第 21 段 · Linux Chromium 啟動重試與恢復

[啟動重試重播測試](../tests/test_browser_retry.py)須從專案根目錄明確執行。先用 `docker info` 確認本機 Linux 引擎可用。若 Docker Desktop 未啟動，先暫停並提醒使用者，等使用者確認開啟後再繼續。首次使用時依第 17 段建置 `tab5-browser-e2e:1`。這七項測試獨立於既有六項故障重播，第 22 段另提供手動 CI 入口。

```sh
python3 -B -m tests.test_browser_retry
```

前六項使用 Arduino C++ 與模擬 USB Serial。每項只修改獨立暫存副本，記錄 Playwright 啟動呼叫、頁面步驟與模擬部署次數。[原有啟動流程](../tests/device_review_e2e.mjs)在 Linux 指定 Chromium 路徑時，若程序提前退出，會等 500 毫秒再試一次。測試核對重試順序與次數，不以實際耗時判定。

| 案例 | 啟動次數 | 通過條件 |
| --- | --- | --- |
| 首次退出後恢復 | 2 | 容器內的啟動腳本第一次以 `42` 退出，第二次執行真正的 Chromium。九個頁面步驟依序各執行一次，只有情境預期的五次模擬部署，結束碼為 `0` |
| 連續兩次退出 | 2 | 只重試一次，最終回報 `browser exited during launch`，未進入頁面 |
| 缺少執行檔、無執行權限（各一項） | 各 1 | 分別回報 `missing browser executable` 與 `browser launch permission denied`，未進入頁面 |
| 頁面載入失敗 | 1 | 連到容器回環位址的受限連接埠，在 `load` 停止 |
| 摘要不符 | 1 | 將預期大小增加 1 位元組，在窄螢幕摘要步驟回報 `summary mismatch` |
| 移除注入後恢復 | 四組各跑一次 | 使用原始檔案，Arduino C++、MicroPython 分別搭配模擬 USB Serial、Wi-Fi，四個方法各成功一次，須有 `Browser matrix passed (4/4)` 且無注入標記 |

五項預期失敗的案例都要求容器結束碼為 `1`、沒有模擬部署，並核對最終錯誤分類。每項按完整名稱檢查執行中及已停止的容器，注入案例另確認暫存目錄已移除。失敗診斷只顯示固定標籤與計數。七項全數通過且無略過才會印出 `Chromium retry replay passed (7/7), clean recovery passed (4/4)`。四組恢復不重複計入原有 237 項。受控退出可驗證重試行為，原始遠端啟動失敗的原因仍未確定。

### 階段 8 第 22 段 · 手動執行 Chromium 啟動重播 CI

在 [Tab5 compatibility](../.github/workflows/compatibility.yml) 手動選擇含第 22 段變更的分支，勾選 `browser_retry` 即可執行獨立的 `browser-retry` 工作。兩個選項預設關閉，互不依賴。正常的 `browser-e2e` 仍執行四種組合。

| 觸發方式 | `browser-faults`（六項） | `browser-retry`（七項） |
| --- | --- | --- |
| 推送或手動執行時都未勾選 | 略過 | 略過 |
| 只勾選 `browser_faults` | 執行 | 略過 |
| 只勾選 `browser_retry` | 略過 | 執行 |
| 同時勾選 | 執行 | 執行 |

1. **判定測試**　Ubuntu 工作使用 Python 3.13，先執行[九項離線判定測試](../tests/test_browser_retry_ci.py)。以模擬容器輸出驗證案例順序與完整性、略過、錯誤分類、重試次數、重複部署、清理失敗與恢復不完整。前段失敗即使最後四組成功也會使工作失敗。
2. **容器重播**　獨立建置 `tab5-browser-e2e:1`，再執行第 21 段的[完整七項重播](../tests/test_browser_retry.py)。工作時限 45 分鐘，重播步驟時限 35 分鐘。七項依序通過且四組恢復完整時，入口以 `0` 結束並印出 `Chromium retry replay passed (7/7), clean recovery passed (4/4)`。任何漏跑、略過、預期失敗標記或未通過的案例都不會印出此訊息。
3. **清理**　每次重播按完整名稱清理自己的容器。最後以 `always()` 執行 `docker ps -aq`，包含已停止的測試容器。查詢失敗或仍有符合命名規則的容器都使工作失敗，不批次刪除其他容器。

本機可用 `python3 -B -m unittest tests.test_browser_retry_ci -v` 單獨驗證判定邏輯，無須啟動 Docker。實際重播依第 21 段執行。原有 244 項已包含七項啟動重播和四組端對端驗收，新增九項判定測試另計。遠端結果須以對應提交的 GitHub Actions 執行紀錄為準。

### 實機預留

虛擬裝置與實機共用最小操作介面，透過 `capabilities` 回報差異。實體感測器可能只能讀取；需要韌體配合的截圖、事件或輸入注入，在實機未提供時回報不支援。部署、燒錄、重置及實體 GPIO 輸出均需獨立授權。模擬測試通過不代表電氣接線或實機時序已驗證。

## 7. 權限與資料保護

MCP 預設停用。目前 [Workspace](../emulator/core/workspace.py) 管理個人、暫存和自動化資料目錄，[Access](../emulator/core/access.py) 管理每條唯讀連線的權限與到期時間，[Limits](../emulator/runtime/limits.py) 管理編譯及執行預算。使用者可在網頁逐條停用事件存取或撤銷連線。詳見 [目前的限制與操作](MCP.md#資料與權限)。

下表為最終權限規劃。目前提供唯讀和獨立 AI 測試兩種模式。[AI 工具](../adapters/mcp_server/actions.py) 只在 [Lab](../emulator/sandbox/lab.py) 成功建立後註冊。Lab 重用 HardwareState 和 Events，與瀏覽器的 RuntimeManager 分開。[Docker 後端](../emulator/sandbox/docker.py) 逐次建立容器，[容器內的工作程式](../emulator/sandbox/worker.py) 驗證隔離後才接收測試程式。每個 stdio 程序只有一份記憶體中的測試副本，無法升級 Attach 權限。

| 操作 | 唯讀 | 硬體測試 | 開發 | 完整存取 |
| --- | --- | --- | --- | --- |
| 查看硬體資訊與狀態 | 允許 | 允許 | 允許 | 允許 |
| 截圖、日誌與程式碼內容 | 另授權 | 另授權 | 限測試副本 | 限授權範圍 |
| 模擬輸入、操作觸控 | 禁止 | 允許 | 允許 | 允許 |
| 修改測試副本 | 禁止 | 禁止 | 允許 | 允許 |
| 編譯與執行 | 禁止 | 禁止 | 受限環境 | 依執行政策 |
| 套用至個人編輯器或寫回原檔 | 禁止 | 禁止 | 禁止 | 分別確認 |
| 直接讀取私人金鑰 | 禁止 | 禁止 | 禁止 | 預設禁止 |

- 工作階段目錄只能防止意外混用。C++ 與 Python 可執行任意主機程式碼，須另以作業系統機制限制檔案、網路、程序、時間、記憶體及輸出量。沒有合適的隔離環境時，停用無人監督的編譯與執行。
- 不提供通用 Shell 或任意路徑讀寫工具。測試環境不繼承個人憑證、私人草稿或應用設定。不得將 `.tab5-drafts.json`、`.tab5-apps/` 直接公開成 MCP Resources。
- 截圖和輸出可能含有機密。預設限制存取，記錄操作類型與結果，避免保存原始金鑰、完整程式碼或表單內容。
- 斷線時取消等待中的操作，清理所屬子程序和臨時檔。共用工作階段保留使用者資料，停止操作需核對目標。

## 8. 安裝與回歸測試

| 平台 | 現有安裝／啟動入口 | 選用 MCP 安裝器 |
| --- | --- | --- |
| macOS | `Install.command`、`Start.command` | `Install-MCP.command` |
| Windows | `Install.bat`、`Start.bat` | `Install-MCP.bat` |
| Linux | `Install.sh`、`Start.sh` | `Install-MCP.sh` |

MCP 的 Python 套件獨立列在 `adapters/mcp_server/requirements.txt`，安裝於 `.venv-mcp/`。一般安裝器不建立該環境。[MCP.md](MCP.md) 記錄客戶端設定、連線、權限、工具、疑難排解及移除方式。

[GitHub Actions](../.github/workflows/compatibility.yml) 分開執行獨立模式、選用 MCP、AI 沙箱與 Playwright 瀏覽器測試。每個平台以自己的安裝入口建立環境，再驗證 stdio、資源內容、文件範例與權限。

| 測試工作 | 驗收重點 |
| --- | --- |
| Standalone / `test_without_mcp` | 乾淨環境且移除 MCP 轉接器，驗證啟動、C++、MicroPython、CPython 相容模式、GPIO、IMU、觸控、檔案與應用網頁 |
| MCP | stdio 連線、協定版本、能力查詢、工具參數、授權拒絕、撤銷及斷線清理 |
| 多工作階段 | 兩個工作階段同時執行，輸入、日誌、埠號、草稿和同名應用設定互不影響 |
| Headless | 無瀏覽器時可編譯、執行、注入輸入、等待事件並取得對應畫面 |
| Playwright / `browser-e2e` | 在隔離容器驗證雙語、雙通道四組操作確認流程，檢查失敗狀態與容器清理 |
| Playwright / `browser-faults` | 手動勾選後獨立執行故障重播、四組恢復與容器殘留檢查 |
| 手動驗證 | 原生檔案對話框、實機接線、韌體部署及無法由 CI 重現的操作 |

沿用 macOS、Windows、Ubuntu 的 CPython 測試以及 macOS 的 MicroPython 測試。測試報告須分別標示執行環境，不能將相容模式結果計為原生 MicroPython 通過。

## 9. 開發 Roadmap

每階段以可獨立驗收的變更交付。既有獨立模式的回歸測試必須持續通過。以下為建議順序，未代表已完成的功能。

| 階段 | 工作範圍 | 完成條件 |
| --- | --- | --- |
| 0 · 現況基準 | 建立架構文件、盤點現有 API 與補足回歸案例 | 記錄現有測試結果與未覆蓋項目，可在乾淨環境重現 |
| 1 · 抽離核心 | 拆出 Runtime、程序管理、檔案與應用網站生命週期 | 原有啟動器及瀏覽器操作維持可用；測試可直接呼叫核心 |
| 2 · 狀態與事件 | 集中硬體狀態、程式版本、事件序號與診斷 | 兩個客戶端能同步 GPIO 和編輯狀態，舊版本寫入被拒絕，斷線可恢復 |
| 3 · 工作階段與隔離 | 建立資料邊界、權限、資源限制及清理流程 | 同名應用資料不互通；越權操作被拒絕；缺少隔離時禁止自動執行 |
| 4 · 唯讀 MCP | 獨立安裝、stdio、Attach／Launch、能力查詢與文件資源 | AI 可列出裝置及取得授權狀態，不能修改資料；移除 MCP 後獨立模式正常 |
| 5 · AI 操作 | 編輯測試副本、編譯、執行、除錯、GPIO、IMU 和觸控工具 | AI 可在受限工作階段驗證 G53 → G54、取得結構化錯誤並停止程式 |
| 6 · Headless | 共用 Renderer、虛擬影格緩衝區、截圖與 CLI | 無瀏覽器完成輸入和截圖；與瀏覽器比對座標、顏色和畫面版本 |
| 7 · 自動化測試 | 情境測試、畫面比對、應用設定網頁及報告 | 用假金鑰跑完設定、重新啟動與驗證，輸出可重現且不含敏感資訊的報告 |
| 8 · 實機 | 裝置探索、USB／Wi-Fi、實機韌體與部署流程 | 明確選定實機後執行授權操作；能區分不支援、斷線與測試失敗 |

### 第一個里程碑

完成階段 0–4 後，使用者可以選擇安裝唯讀 MCP，讓 AI 查詢裝置能力、API 支援範圍與硬體狀態。這個里程碑的重點是驗證模組邊界、權限和獨立運作能力。階段 5 另以 [AI 沙箱](MCP.md#ai-沙箱) 開放測試副本與虛擬輸入。階段 6 已提供 AI 測試畫面擷取，並驗證雙語程式在 Canvas 與無頭影格中的觸控前後變化。[獨立 CLI](../README.md#無頭命令列) 可在 Docker 沙箱執行程式、注入單次點按並輸出 PNG。
