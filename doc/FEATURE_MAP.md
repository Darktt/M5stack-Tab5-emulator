# M5Stack Tab5 模擬器功能關聯圖

[回到 README](../README.md) · [執行與預覽](#執行與預覽) · [虛擬硬體](#虛擬硬體) · [檔案與草稿](#檔案與草稿) · [安裝與測試](#安裝與測試)

箭頭表示操作或資料流向。圖中「螢幕」指瀏覽器內的 1280 × 720 畫布。以 **G53 控制 G54** 為例，面板送出 G53 電位，程式讀取後決定 G54 的輸出，最後由面板顯示結果。兩腳之間的關係由程式定義。

## 執行與預覽

```mermaid
flowchart TD
    Editor["程式碼編輯器"] -->|執行| Server["本機服務 server.py"]
    Server -->|POST /cpp 或 /py| Manager["RuntimeManager"]
    Manager -->|C++| Cpp["C++17 編譯器"]
    Cpp -->|編譯成功| Native["本機程式 + M5Unified.h"]
    Manager -->|Python| Runtime{"找到 MicroPython？"}
    Runtime -->|是| Micro["MicroPython"]
    Runtime -->|否| Compat["CPython 相容模式"]
    Micro --> Py["使用者程式 + M5.py、machine.py"]
    Compat --> Py
    Native --> Stream["服務串流回傳程式輸出"]
    Py --> Stream
    Stream -->|繪圖指令| Screen["模擬螢幕"]
    Stream -->|數位輸出| Pins["GPIO 面板"]
    Stream -->|一般文字| Log["輸出區"]
    Cpp -->|編譯失敗| Error["錯誤訊息"]
    Stream -->|執行失敗| Error
    Error -->|點選含行號的訊息| Editor
    Manager --> Snapshot["執行狀態與硬體快照"]
    Editor -->|管理授權及撤銷| Access["各連線的唯讀權限"]
    Snapshot --> Access
    Access -->|核對工作階段與用量| MCP["MCP 轉接器"]
    PinMap["pinmap.json"] -->|離線副本| Editor
    PinMap -->|腳位與接頭查詢| MCP
    Docs["API 文件與移植限制"] --> MCP
    MCP -->|--ai| Lab["獨立測試程式、硬體與事件"]
    Lab -->|隔離檢查通過才送出程式| Docker["一次性 Linux 容器"]
    Docker -->|GPIO、執行狀態與錯誤位置| Lab
    MCP -->|stdio| AI["AI 用戶端"]
```

- **執行與停止**：本機服務一次執行一個程式。按「停止」會送出 `POST /stop`。再次執行會取代先前的程式，單次執行上限為 120 秒。
- **錯誤定位**：編輯器依 `Tab5.ino` 或 `main.py` 的行號跳轉並標示出錯行。若原始碼已修改，請重新執行以取得相符的行號。
- **首頁示範**：水平儀、觸控板、計時器和音階由瀏覽器直接執行。切回首頁會停止目前的使用者程式。

- [唯讀 MCP](MCP.md) 由使用者選擇啟用。Attach 只分享指定服務的狀態，Launch 建立獨立空白裝置。

## 虛擬硬體

```mermaid
flowchart LR
    Touch["螢幕按下、拖曳、放開"] --> State["輸入快照"]
    IMU["加速度 XYZ、角速度 XYZ"] --> State
    Map["實機腳位圖"] -->|選擇編號與方向| Panel["虛擬 GPIO 面板"]
    Panel -->|輸入 HIGH 或 LOW| State
    State -->|啟動時 X-Pins| Data["執行目錄的 pins 檔"]
    State -->|POST /pins 檢查輸入版本| Shared["共用面板狀態"]
    Shared -->|執行中| Data
    Shared -->|SSE 快照| Panel
    Data -->|模擬 API 讀取| Program["C++ 或 Python 程式"]
    Program -->|數位輸出指令| Panel
    Program -->|繪圖指令| Display["模擬螢幕"]
```

| 功能 | Arduino C++ | MicroPython / CPython 相容模式 |
| --- | --- | --- |
| 更新觸控狀態 | `M5.update()` | `M5.update()` |
| 單點觸控 | `M5.Touch.getDetail()` | `M5.Touch.getCount()`、`getX()`、`getY()` |
| 加速度（g） | `M5.Imu.getAccel(&x, &y, &z)` | `M5.Imu.getAccel()` |
| 角速度（°/s） | `M5.Imu.getGyro(&x, &y, &z)` | `M5.Imu.getGyro()` |
| 讀取 G53 | `digitalRead(53)` | `Pin(53, Pin.IN).value()` |
| 寫入 G54 | `digitalWrite(54, v)` | `Pin(54, Pin.OUT).value(v)` |
| 繪圖 | `M5.Display` | `M5.Lcd` 或 `M5.Display` |

**試跑範例**：將面板的 G53 設為輸入、G54 設為輸出。在內建範例中把 `INPUT_PIN` 和 `OUTPUT_PIN` 分別從 `-1` 改為 `53` 和 `54`，再按「執行」。放開螢幕，切換 G53 的 LOW／HIGH，觀察 G54。保持 G53 為 LOW，再按住螢幕，觸控也會使 G54 變成 HIGH。

腳位圖涵蓋 M5-Bus、PORT.A、ExtPort1、ExtPort2、COM.X 與全部 GPIO。面板設定不會改寫原始碼。圖中的硬體占用依板圖標示，模擬器不會檢測實機接線或解除硬體占用。

## 檔案與草稿

```mermaid
flowchart TD
    Open["開啟 .ino 或 .py"] --> Picker{"瀏覽器支援直接檔案存取？"}
    Picker -->|是| Browser["瀏覽器選檔"]
    Picker -->|否，已啟動服務| Local["本機選檔視窗 /file/open"]
    Browser --> Editor["依副檔名切換編輯器"]
    Local --> Editor
    Editor -->|自動儲存| Draft["每種語言各一份草稿"]
    Draft -->|POST /draft| Compare{"草稿版本一致？"}
    Compare -->|是| Disk["個人或暫存工作階段的草稿"]
    Compare -->|否| Conflict["保留本頁修改並比較版本"]
    Disk -->|SSE 版本通知| Other["其他分頁"]
    Other -->|沒有未儲存修改時| Refresh["讀取新草稿"]
    Draft -->|直接開啟 HTML| Storage["瀏覽器 localStorage"]
    Editor -->|儲存| Current{"本次已選定檔案？"}
    Current -->|是| Write["寫回目前檔案"]
    Current -->|否| New["選擇儲存位置"]
    Editor -->|另存新檔| New
    New -->|切換儲存目標| Write
```

- 本機版可透過瀏覽器檔案介面或服務的 `/file/save` 寫入。Safari 使用本機服務時可直接寫回原檔。若原檔已被其他程式修改，覆寫前會要求確認。
- 自動儲存只更新草稿。重新整理後若要寫回原檔，需重新選定位置。直接開啟 HTML 且瀏覽器不支援直接寫入時，只能下載副本。
- `.tab5-drafts.json` 已列入 [Git 忽略規則](../.gitignore)。測試在獨立暫存目錄中執行，不讀取個人草稿。

## 應用程式網頁

```mermaid
flowchart TD
    Browser["瀏覽器表單"] -->|GET / 或 POST /save| Route["應用程式自訂路由"]
    Route --> Cpp["Arduino WebServer 回呼"]
    Route --> Py["MicroPython socket 處理函式"]
    Cpp --> Preferences["Preferences 模擬檔"]
    Py --> File["應用程式 JSON"]
    Cpp --> Screen["模擬螢幕"]
    Py --> Screen
```

[範例與介面說明](APP_WEB.md) · 網頁服務與程式一起啟停，應用資料與編輯器草稿分開保存。

## 安裝與測試

```mermaid
flowchart TD
    Install["各平台 Install 腳本"] --> Check["check_setup.py 環境檢查"]
    Start["各平台 Start 腳本"] --> Server["server.py"]
    Server --> UI["Tab5.html"]
    Push["Git push 或手動觸發"] --> CI["GitHub Actions"]
    CI --> SandboxTests["Linux Docker 隔離與 MCP 操作測試"]
    CI --> Optional["三平台選用 MCP 測試"]
    Optional --> Setup["Install-MCP 安裝器"]
    Setup --> Catalog["獨立環境與 stdio 資源驗證"]
    CI --> Three["macOS、Windows、Ubuntu：CPython"]
    CI --> Mac["macOS：MicroPython"]
    Three --> Check
    Mac --> Check
    Three --> Tests["tests/test_compatibility.py"]
    Mac --> Tests
    Tests -->|啟動獨立服務| Server
```

[相容性工作流程](../.github/workflows/compatibility.yml) 在每個環境檢查 C++17 和 Python 執行環境。[整合測試](../tests/test_compatibility.py) 透過本機 HTTP 服務執行兩種語言的程式，驗證觸控、IMU、繪圖與 GPIO。瀏覽器排版、原生選檔對話框、全新系統的完整安裝及實機接線仍需另行驗證。

### 程式碼索引

| 要調整的功能 | 對應檔案 |
| --- | --- |
| 編輯器、螢幕、腳位圖、感測器面板 | [Tab5.html](../source/Tab5.html) |
| 編譯、執行、停止、檔案與草稿 | [server.py](../source/server.py) |
| C++ 硬體介面 | [M5Unified.h](../source/M5Unified.h) |
| Python 顯示、觸控、IMU 與 GPIO | [M5.py](../source/M5.py)、[machine.py](../source/machine.py) |
| 安裝與相依套件檢查 | [README.md](../README.md)、[check_setup.py](../source/check_setup.py) |
| [AI 沙箱](MCP.md#ai-沙箱) | [操作工具](../adapters/mcp_server/actions.py)、[工作階段與容器](../emulator/sandbox)、[整合測試](../adapters/mcp_server/tests/test_ai.py) |
| 唯讀 MCP 工具、文件與安裝 | [轉接器](../adapters/mcp_server/__main__.py)、[文件](mcp)、[安裝程式](../adapters/mcp_server/install.py) |
| GPIO 與接頭配置 | [pinmap.json](../emulator/hardware/pinmap.json)、[查詢與離線同步](../emulator/hardware/pinmap.py) |

更新腳位時請修改 `emulator/hardware/pinmap.json`，再從專案目錄執行 `python3 -B -m emulator.hardware.pinmap`，Windows 使用 `py -3 -B -m emulator.hardware.pinmap`。這會更新 `Tab5.html` 的內嵌副本，保留單檔離線操作。自動測試會檢查兩者一致。
